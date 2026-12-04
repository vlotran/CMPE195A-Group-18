// ESP32 dosing board: 4 peristaltic pumps (Base B, Base A, pH Down, pH Up)
//
// The Pi decides when and how much to dose and sends commands over Wi-Fi +
// MQTT. This board runs the pumps and enforces its own safety limits, so a
// bug or bad command on the Pi can't over-dose the reservoir:
//   - one pump at a time, every run timed here and capped at 30 s
//   - per-dose and rolling 24 h limits per pump (kept in flash across reboots)
//   - a minimum gap between doses
//   - a latched shutoff ("enable" off) that survives reboots
//   - prime, config and reset_daily only over USB serial, never over MQTT
// The same JSON commands work from the Serial Monitor (115200 baud, Newline)
// for bench testing without the Pi.
//
// Libraries (Arduino Library Manager): PubSubClient (Nick O'Leary),
// ArduinoJson v7 (Benoit Blanchon). Board: "ESP32 Dev Module".
// Copy secrets.example.h to secrets.h and fill it in. See README.md.

#include <WiFi.h>
#include <WiFiMulti.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include "driver/gpio.h"
#include "secrets.h"

#define FW_VERSION "2.0"
#define N_PUMPS 4

// ---------- Hardware ----------
// MOSFET board IN1..IN4. Its inputs are active-HIGH: HIGH = pump on.
const int PUMP_PINS[N_PUMPS] = {25, 26, 32, 33};
// IN3 (GPIO32) is the pH Up pump, IN4 (GPIO33) is the pH Down pump
const char *PUMP_NAMES[N_PUMPS] = {"nutrient_b", "nutrient_a", "ph_up", "ph_down"};
// Measured in place on 2026-12-03 (20 s runs, two runs each)
const float DEFAULT_FLOW[N_PUMPS] = {0.70, 0.70, 0.85, 0.70};
// Largest single dose and rolling 24 h total, per pump (mL).
// pH Up/Down are diluted 1:10, nutrients are concentrate.
const float DEFAULT_MAX_DOSE[N_PUMPS] = {10.0, 10.0, 5.0, 5.0};
const float DEFAULT_DAILY_MAX[N_PUMPS] = {60.0, 60.0, 30.0, 30.0};

// ---------- Fixed limits (not changeable over MQTT) ----------
const float HARD_MAX_RUN_S = 30.0;
const float HARD_MAX_DOSE_ML = 20.0;
const float HARD_MAX_DAILY_ML = 200.0;
const unsigned long DAY_MS = 24UL * 60 * 60 * 1000;

// ---------- MQTT topics ----------
const char *T_CMD = "hydro/dose/cmd";        // Pi -> ESP32 commands
const char *T_EVENT = "hydro/dose/event";    // ESP32 -> Pi dose results
const char *T_STATUS = "hydro/dose/status";  // ESP32 -> Pi state (retained)
const char *T_ONLINE = "hydro/dose/online";  // "online"/"offline" (retained, LWT)

// ---------- Settings (saved in flash) ----------
struct Config {
  float flow[N_PUMPS];      // mL per second
  float maxDose[N_PUMPS];   // largest single dose
  float dailyMax[N_PUMPS];  // rolling 24 h limit
  uint32_t minGapS;         // minimum seconds between the end of one dose and the next
} cfg;

bool enabled = true;        // latched shutoff when false (saved in flash)
String disabledReason;

Preferences prefs;
WiFiMulti wifiMulti;
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

// ---------- Runtime state ----------
int activePump = -1;               // -1 = none
bool activeIsPrime = false;        // priming run: not counted, never into the reservoir
unsigned long pumpStartMs = 0, pumpRunMs = 0;
float pumpMl = 0;
String pumpId;                     // id from the Pi, echoed in events

bool dosedYet = false;
unsigned long lastDoseEndMs = 0;

float dailyMl[N_PUMPS] = {0, 0, 0, 0};
unsigned long dayWindowStartMs = 0;

unsigned long lastStatusMs = 0, lastMqttTryMs = 0, lastWifiTryMs = 0;
String connectedSsid;

// ================= Pumps =================
void pumpWrite(int pump, bool on) { digitalWrite(PUMP_PINS[pump], on ? HIGH : LOW); }

void allPumpsOff() {
  for (int i = 0; i < N_PUMPS; i++) pumpWrite(i, false);
}

int pumpFromName(const char *name) {
  if (!name) return -1;
  for (int i = 0; i < N_PUMPS; i++)
    if (!strcmp(name, PUMP_NAMES[i])) return i;
  return -1;
}

// ================= Flash =================
void key(char *buf, const char *prefix, int i) { snprintf(buf, 12, "%s%d", prefix, i); }

void loadConfig() {
  char k[12];
  prefs.begin("dosing", true);
  for (int i = 0; i < N_PUMPS; i++) {
    key(k, "flow", i);  cfg.flow[i] = prefs.getFloat(k, DEFAULT_FLOW[i]);
    key(k, "max", i);   cfg.maxDose[i] = prefs.getFloat(k, DEFAULT_MAX_DOSE[i]);
    key(k, "day", i);   cfg.dailyMax[i] = prefs.getFloat(k, DEFAULT_DAILY_MAX[i]);
    key(k, "used", i);  dailyMl[i] = prefs.getFloat(k, 0);
  }
  cfg.minGapS = prefs.getUInt("minGap", 30);
  enabled = prefs.getBool("enabled", true);
  disabledReason = prefs.getString("why", "");
  prefs.end();
  // No clock survives a reboot, so the 24 h window restarts now but keeps the
  // totals already used. That can only make the limit stricter, never looser.
  dayWindowStartMs = millis();
}

void saveConfig() {
  char k[12];
  prefs.begin("dosing", false);
  for (int i = 0; i < N_PUMPS; i++) {
    key(k, "flow", i); prefs.putFloat(k, cfg.flow[i]);
    key(k, "max", i);  prefs.putFloat(k, cfg.maxDose[i]);
    key(k, "day", i);  prefs.putFloat(k, cfg.dailyMax[i]);
  }
  prefs.putUInt("minGap", cfg.minGapS);
  prefs.end();
}

void saveDaily() {
  char k[12];
  prefs.begin("dosing", false);
  for (int i = 0; i < N_PUMPS; i++) { key(k, "used", i); prefs.putFloat(k, dailyMl[i]); }
  prefs.end();
}

void saveEnabled() {
  prefs.begin("dosing", false);
  prefs.putBool("enabled", enabled);
  prefs.putString("why", disabledReason);
  prefs.end();
}

// ================= Output =================
void publish(const char *topic, JsonDocument &doc, bool retained) {
  char buf[1024];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  Serial.print(topic); Serial.print(" "); Serial.println(buf);
  if (mqtt.connected()) mqtt.publish(topic, (const uint8_t *)buf, n, retained);
}

void event(const char *type, int pump, float ml, const String &id, const String &reason) {
  JsonDocument doc;
  doc["event"] = type;
  if (id.length()) doc["id"] = id;
  if (pump >= 0) doc["pump"] = PUMP_NAMES[pump];
  if (ml > 0) doc["ml"] = serialized(String(ml, 2));
  if (reason.length()) doc["reason"] = reason;
  publish(T_EVENT, doc, false);
}

void publishStatus() {
  JsonDocument doc;
  doc["fw"] = FW_VERSION;
  doc["enabled"] = enabled;
  if (!enabled) doc["disabled_reason"] = disabledReason;
  doc["pumping"] = activePump >= 0 ? PUMP_NAMES[activePump] : "none";
  if (activePump >= 0 && pumpId.length()) doc["dose_id"] = pumpId;
  if (dosedYet) doc["since_last_dose_s"] = (millis() - lastDoseEndMs) / 1000;
  doc["min_gap_s"] = cfg.minGapS;
  JsonObject pumps = doc["pumps"].to<JsonObject>();
  for (int i = 0; i < N_PUMPS; i++) {
    JsonObject p = pumps[PUMP_NAMES[i]].to<JsonObject>();
    p["flow_ml_s"] = cfg.flow[i];
    p["max_dose_ml"] = cfg.maxDose[i];
    p["daily_max_ml"] = cfg.dailyMax[i];
    p["daily_ml"] = serialized(String(dailyMl[i], 2));
  }
  doc["uptime_s"] = millis() / 1000;
  if (WiFi.status() == WL_CONNECTED) doc["rssi"] = WiFi.RSSI();
  publish(T_STATUS, doc, true);
  lastStatusMs = millis();
}

// ================= Dosing =================
void rollDailyWindow() {
  if (millis() - dayWindowStartMs >= DAY_MS) {
    for (int i = 0; i < N_PUMPS; i++) dailyMl[i] = 0;
    dayWindowStartMs = millis();
    saveDaily();
  }
}

// Returns true if the pump started; otherwise publishes a "rejected" event
bool startDose(int pump, float ml, const String &id) {
  rollDailyWindow();
  String why;
  if (!enabled) why = "dosing is shut off: " + disabledReason;
  else if (activePump >= 0) why = "another pump is running";
  else if (!(ml > 0)) why = "ml must be > 0";
  else if (ml > cfg.maxDose[pump]) why = "over max dose (" + String(cfg.maxDose[pump], 1) + " mL)";
  else if (dailyMl[pump] + ml > cfg.dailyMax[pump]) why = "over 24 h limit (" + String(cfg.dailyMax[pump], 1) + " mL)";
  else if (dosedYet && millis() - lastDoseEndMs < cfg.minGapS * 1000UL) why = "too soon after the last dose";
  else if (ml / cfg.flow[pump] > HARD_MAX_RUN_S) why = "run time over 30 s";

  if (why.length()) {
    event("rejected", pump, ml, id, why);
    return false;
  }

  activePump = pump;
  activeIsPrime = false;
  pumpMl = ml;
  pumpId = id;
  pumpRunMs = (unsigned long)(ml / cfg.flow[pump] * 1000.0);
  pumpStartMs = millis();
  pumpWrite(pump, true);
  event("started", pump, ml, id, "");
  publishStatus();
  return true;
}

// Run a pump for a set time to fill its tubing or measure flow into a cup.
// USB serial only (see handleCommand). Not counted toward the daily limit,
// so never prime into the reservoir.
bool startPrime(int pump, float seconds, const String &id) {
  String why;
  if (!enabled) why = "dosing is shut off";
  else if (activePump >= 0) why = "another pump is running";
  else if (!(seconds > 0) || seconds > HARD_MAX_RUN_S) why = "seconds must be 0-30";
  if (why.length()) { event("rejected", pump, 0, id, "prime: " + why); return false; }

  activePump = pump;
  activeIsPrime = true;
  pumpMl = 0;
  pumpId = id;
  pumpRunMs = (unsigned long)(seconds * 1000.0);
  pumpStartMs = millis();
  pumpWrite(pump, true);
  event("started", pump, 0, id, "prime " + String(seconds, 1) + " s");
  publishStatus();
  return true;
}

void finishPump(bool early) {
  if (activePump < 0) return;
  int pump = activePump;
  pumpWrite(pump, false);
  activePump = -1;

  unsigned long ranMs = millis() - pumpStartMs;
  if (activeIsPrime) {
    event(early ? "stopped" : "primed", pump, 0, pumpId, "ran " + String(ranMs / 1000.0, 1) + " s");
  } else {
    float delivered = early ? cfg.flow[pump] * ranMs / 1000.0 : pumpMl;
    if (delivered > pumpMl) delivered = pumpMl;
    dailyMl[pump] += delivered;
    saveDaily();
    dosedYet = true;
    lastDoseEndMs = millis();
    event(early ? "stopped" : "dosed", pump, delivered, pumpId, "");
  }
  pumpId = "";
  publishStatus();
}

void setEnabled(bool on, const String &reason) {
  if (!on && activePump >= 0) finishPump(true);
  allPumpsOff();
  enabled = on;
  disabledReason = on ? "" : (reason.length() ? reason : "shut off by command");
  saveEnabled();
  event(on ? "enabled" : "disabled", -1, 0, "", disabledReason);
  publishStatus();
}

// ================= Commands =================
// Accepts e.g. {"flow":{"ph_up":0.85},"max_dose_ml":{"ph_up":4},"min_gap_s":30}
void applyConfig(JsonDocument &doc) {
  Config next = cfg;
  const char *fields[3] = {"flow", "max_dose_ml", "daily_max_ml"};
  float *targets[3] = {next.flow, next.maxDose, next.dailyMax};
  for (int f = 0; f < 3; f++) {
    JsonObject obj = doc[fields[f]].as<JsonObject>();
    if (obj.isNull()) continue;
    for (JsonPair kv : obj) {
      int p = pumpFromName(kv.key().c_str());
      if (p < 0 || !kv.value().is<float>()) { event("rejected", -1, 0, "", String("config: bad ") + fields[f]); return; }
      targets[f][p] = kv.value().as<float>();
    }
  }
  if (doc["min_gap_s"].is<unsigned int>()) next.minGapS = doc["min_gap_s"];

  for (int i = 0; i < N_PUMPS; i++) {
    String why;
    if (!(next.flow[i] > 0.05 && next.flow[i] < 10)) why = "flow must be 0.05-10 mL/s";
    else if (!(next.maxDose[i] > 0 && next.maxDose[i] <= HARD_MAX_DOSE_ML)) why = "max dose must be 0-20 mL";
    else if (!(next.dailyMax[i] >= next.maxDose[i] && next.dailyMax[i] <= HARD_MAX_DAILY_ML)) why = "24 h limit must be max dose-200 mL";
    if (why.length()) { event("rejected", i, 0, "", "config: " + why); return; }
  }
  if (next.minGapS < 10 || next.minGapS > 3600) { event("rejected", -1, 0, "", "config: min_gap_s must be 10-3600"); return; }

  cfg = next;
  saveConfig();
  event("config_saved", -1, 0, "", "");
  publishStatus();
}

// fromSerial: true only for the USB Serial Monitor. Commands that could get
// around the limits (prime, config, reset_daily) are refused over MQTT, so
// someone with the broker login can't use them to over-dose.
void handleCommand(JsonDocument &doc, bool fromSerial) {
  const char *cmd = doc["cmd"] | "";
  String id = doc["id"] | "";
  const char *pumpName = doc["pump"] | (const char *)nullptr;
  int pump = pumpFromName(pumpName);

  if (!fromSerial && (!strcmp(cmd, "prime") || !strcmp(cmd, "config") || !strcmp(cmd, "reset_daily"))) {
    event("rejected", -1, 0, id, String(cmd) + " is only accepted over USB serial");
    return;
  }

  if (!strcmp(cmd, "dose")) {
    if (pump < 0) event("rejected", -1, 0, id, "dose: unknown pump");
    else startDose(pump, doc["ml"] | 0.0f, id);
  } else if (!strcmp(cmd, "prime")) {
    if (pump < 0) event("rejected", -1, 0, id, "prime: unknown pump");
    else startPrime(pump, doc["seconds"] | 0.0f, id);
  } else if (!strcmp(cmd, "stop")) {
    if (activePump >= 0) finishPump(true);
    allPumpsOff();
    publishStatus();
  } else if (!strcmp(cmd, "enable")) {
    setEnabled(doc["on"] | false, doc["reason"] | "");
  } else if (!strcmp(cmd, "reset_daily")) {
    for (int i = 0; i < N_PUMPS; i++) dailyMl[i] = 0;
    dayWindowStartMs = millis();
    saveDaily();
    publishStatus();
  } else if (!strcmp(cmd, "config")) {
    applyConfig(doc);
  } else if (!strcmp(cmd, "status")) {
    publishStatus();
  } else {
    event("rejected", -1, 0, id, String("unknown cmd: ") + cmd);
  }
}

void onMqtt(char *topic, byte *payload, unsigned int len) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, len)) { event("rejected", -1, 0, "", "bad JSON"); return; }
  handleCommand(doc, false);
}

void readSerial() {
  static String line;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      line.trim();
      if (line.length()) {
        JsonDocument doc;
        if (deserializeJson(doc, line)) Serial.println(F("Bad JSON. Example: {\"cmd\":\"status\"}"));
        else handleCommand(doc, true);
      }
      line = "";
    } else if (line.length() < 400) line += c;
  }
}

// ================= Networking =================
// Joins whichever saved network is in range (secrets.h: WIFI_SSID, and
// optionally WIFI_SSID2). Each network can point at a different broker address.
void keepWifiConnected() {
  if (WiFi.status() == WL_CONNECTED) {
    if (WiFi.SSID() != connectedSsid) {
      connectedSsid = WiFi.SSID();
      const char *host = MQTT_HOST;
#ifdef WIFI_SSID2
      if (connectedSsid == WIFI_SSID2) host = MQTT_HOST2;
#endif
      mqtt.setServer(host, MQTT_PORT);
      Serial.print(F("Wi-Fi: ")); Serial.print(connectedSsid);
      Serial.print(F(", broker ")); Serial.println(host);
    }
    return;
  }
  connectedSsid = "";
  if (activePump >= 0) return;                    // scanning blocks; never while pumping
  if (millis() - lastWifiTryMs < 10000) return;
  lastWifiTryMs = millis();
  wifiMulti.run(5000);
}

void keepMqttConnected() {
  if (mqtt.connected()) return;
  if (activePump >= 0) return;                    // connecting blocks; never while pumping
  if (WiFi.status() != WL_CONNECTED) return;
  if (millis() - lastMqttTryMs < 5000) return;
  lastMqttTryMs = millis();

  String clientId = "hydro-dosing-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASS, T_ONLINE, 1, true, "offline")) {
    mqtt.publish(T_ONLINE, "online", true);
    mqtt.subscribe(T_CMD, 1);
    Serial.println(F("MQTT connected"));
    publishStatus();
  } else {
    Serial.print(F("MQTT connect failed, state ")); Serial.println(mqtt.state());
  }
}

// ================= Main =================
void setup() {
  // Pumps OFF before anything else: set the level, then make the pin an output
  for (int i = 0; i < N_PUMPS; i++) {
    gpio_set_level((gpio_num_t)PUMP_PINS[i], 0);
    pinMode(PUMP_PINS[i], OUTPUT);
    pumpWrite(i, false);
  }
  Serial.begin(115200);
  delay(200);
  Serial.println(F("\nESP32 dosing board " FW_VERSION));

  loadConfig();
  if (!enabled) { Serial.print(F("Dosing is SHUT OFF: ")); Serial.println(disabledReason); }

  WiFi.mode(WIFI_STA);
  // Wi-Fi power saving makes the radio nap between beacons, which drops MQTT
  // connections every few minutes. The board is mains powered, so keep it awake.
  WiFi.setSleep(false);
  wifiMulti.addAP(WIFI_SSID, WIFI_PASS);
#ifdef WIFI_SSID2
  wifiMulti.addAP(WIFI_SSID2, WIFI_PASS2);
#endif

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqtt);
  mqtt.setBufferSize(1024);
  mqtt.setSocketTimeout(3);
  mqtt.setKeepAlive(30);
}

void loop() {
  // Pump timing first, so nothing else can delay switching a pump off
  if (activePump >= 0) {
    unsigned long elapsed = millis() - pumpStartMs;
    if (elapsed >= pumpRunMs) finishPump(false);
    else if (elapsed >= (unsigned long)(HARD_MAX_RUN_S * 1000)) finishPump(true);
  }

  keepWifiConnected();
  keepMqttConnected();
  mqtt.loop();
  readSerial();
  rollDailyWindow();

  if (millis() - lastStatusMs > 30000) publishStatus();
}
