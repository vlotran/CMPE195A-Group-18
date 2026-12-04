# ESP32 dosing board

Runs the four peristaltic pumps. The Pi backend decides when and how much to dose (automatic pH and nutrient control, manual doses from the dashboard) and sends commands over Wi-Fi + MQTT. This board runs each pump for exactly the right time and enforces its own safety limits, so a bad command from the Pi can't over-dose the reservoir.

## Hardware

| ESP32 pin | MOSFET board | Pump | Bottle |
|---|---|---|---|
| GPIO25 | IN1 | 1 | Base B (1-4-2), concentrate |
| GPIO26 | IN2 | 2 | Base A (4-0-1), concentrate |
| GPIO32 | IN3 | 3 | pH Down (acid), diluted 1:10 |
| GPIO33 | IN4 | 4 | pH Up (base), diluted 1:10 |
| GND | GND (signal side) | | |

- The MOSFET inputs are active-HIGH (HIGH = pump on). The sketch sets every pin LOW before anything else at boot.
- Each pump has a 1N5819 flyback diode across its terminals, stripe on the + terminal (OUT+).
- Measured flow, in place: 0.70 / 0.70 / 0.85 / 0.70 mL/s (pumps 1-4). These are the defaults in the sketch.

## Flashing

1. Arduino IDE: install the **esp32** board package (Espressif), then from Library Manager install **PubSubClient** (Nick O'Leary) and **ArduinoJson** (v7, Benoit Blanchon).
2. Copy `secrets.example.h` to `secrets.h` and fill in Wi-Fi, the Pi's IP and the MQTT login. `secrets.h` is gitignored.
   - Optional backup network: `WIFI_SSID2` / `WIFI_PASS2` / `MQTT_HOST2`. The board joins whichever saved network is in range and uses that network's broker address (e.g. home Wi-Fi at home, the Pi's HydroNet hotspot at campus). Leave them out for one network.
3. Board: **ESP32 Dev Module**. Upload, then open Serial Monitor at **115200** baud, line ending **Newline**.

## Bench test without the Pi

Type JSON commands into the Serial Monitor. Pump names: `nutrient_b`, `nutrient_a`, `ph_down`, `ph_up`.

```
{"cmd":"status"}
{"cmd":"prime","pump":"ph_down","seconds":5}
{"cmd":"dose","pump":"ph_up","ml":1}
{"cmd":"stop"}
```

Prime into a cup, never the reservoir: priming doesn't count toward the daily limits.

`prime`, `config` and `reset_daily` work **only from the USB Serial Monitor**. Over MQTT the board rejects them, so nobody with the broker login can prime past the limits, raise them, or clear the 24 h totals. The Pi only uses `dose`, `stop`, `enable` and `status`.

## Safety limits on the board

| Limit | Default | Change with |
|---|---|---|
| One pump at a time | always | fixed |
| Longest single run | 30 s | fixed |
| Largest single dose (all changes over USB serial only) | nutrients 10 mL, pH 5 mL | `{"cmd":"config","max_dose_ml":{"ph_up":4}}` (max 20) |
| Total per pump, rolling 24 h | nutrients 60 mL, pH 30 mL | `{"cmd":"config","daily_max_ml":{"nutrient_a":40}}` (max 200) |
| Gap between doses | 30 s | `{"cmd":"config","min_gap_s":60}` (10-3600) |
| Flow | measured values above | `{"cmd":"config","flow":{"ph_down":0.85}}` |

- Settings, the 24 h totals and the shutoff are saved in flash. After a reboot the 24 h window starts again but keeps the totals already used, so a reboot can only make the limit stricter.
- **Shutoff:** `{"cmd":"enable","on":false,"reason":"..."}` stops any pump and refuses every dose until `{"cmd":"enable","on":true}`. The Pi sends this when one of its fail-safes trips, and the dashboard's **Reset** button turns it back on.
- `{"cmd":"reset_daily"}` (USB serial only) clears the 24 h totals, only after you've checked the reservoir.

## MQTT topics

| Topic | Direction | Payload |
|---|---|---|
| `hydro/dose/cmd` | Pi → ESP32 | `dose`, `stop`, `enable`, `status`; doses carry an `id` |
| `hydro/dose/event` | ESP32 → Pi | `{"event":"dosed","id":"...","pump":"ph_down","ml":1.0}` |
| `hydro/dose/status` | ESP32 → Pi | enabled, current pump, limits and 24 h totals per pump; retained, every 30 s |
| `hydro/dose/online` | ESP32 → Pi | `online` / `offline` (retained; the broker sends `offline` if the board drops) |

Events: `started`, `dosed`, `stopped`, `primed`, `rejected` (with the reason), `enabled`, `disabled`, `config_saved`.

## Mosquitto on the Pi

```bash
sudo apt install -y mosquitto mosquitto-clients
sudo mosquitto_passwd -c /etc/mosquitto/passwd dosing     # the ESP32's login
sudo mosquitto_passwd /etc/mosquitto/passwd backend        # the backend's login
```

Create `/etc/mosquitto/conf.d/hydro.conf`:

```
# Home: listen on the home network. Campus: change to "listener 1883 10.42.0.1"
# so the broker is only reachable from HydroNet, never from SJSU_Guest.
listener 1883
allow_anonymous false
password_file /etc/mosquitto/passwd
```

```bash
sudo chown mosquitto: /etc/mosquitto/passwd && sudo chmod 600 /etc/mosquitto/passwd
sudo systemctl restart mosquitto
mosquitto_sub -h localhost -u backend -P '<password>' -t 'hydro/#' -v    # watch traffic
```

Then in the repo's `.env` on the Pi set `DOSING_ENABLED=True`, `MQTT_USERNAME=backend` and `MQTT_PASSWORD=<password>`, and restart the backend.

## What the Pi does (backend/src/services/dosing_manager.py)

- **Automatic nutrients:** when TDS stays below the active profile's minimum for 3 readings, doses Base A, waits a minute, then the same amount of Base B (default 2 mL each).
- **Automatic pH:** when pH stays above the profile's maximum, doses pH Down; below the minimum, pH Up (default 1 mL of the 1:10 dilution). Nutrients are corrected first, since they shift pH.
- **Mixing wait:** nothing automatic for 10 minutes after any dose, including manual ones and backend restarts.
- **24 h limits for automatic doses:** pH 20 mL, nutrients 30 mL per pump. Reaching one pauses that loop and sends a warning alert.
- **Latched shutoff** (DANGER alert + email, board shut off too) when:
  - a sensor reads something impossible (pH outside 3-10, TDS above 1000 ppm)
  - pH moves the wrong way after a dose (likely swapped bottles)
  - 3 automatic doses in a row change nothing (empty bottle, kinked tube, dead probe)
  - pH needs pH Up within an hour of pH Down, or the reverse (doses overshooting)

All of these are set in `.env` (see `.env.example`, the `DOSING_` keys).
