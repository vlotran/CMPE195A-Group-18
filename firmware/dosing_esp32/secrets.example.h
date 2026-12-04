// Copy this file to secrets.h (same folder) and fill it in.
// secrets.h is gitignored, so real passwords never reach GitHub.
#pragma once

// Home: your home Wi-Fi. Campus: the Pi's hotspot (HydroNet).
#define WIFI_SSID "your-wifi-name"
#define WIFI_PASS "your-wifi-password"

// Home: the Pi's IP on your home Wi-Fi (reserve it in your router).
// Campus: 10.42.0.1 (the Pi's address on HydroNet).
#define MQTT_HOST "192.168.1.50"
#define MQTT_PORT 1883

// The Mosquitto login created for the dosing board (see README.md)
#define MQTT_USER "dosing"
#define MQTT_PASS "change-me"

// Optional backup network. The board joins whichever saved network is in
// range. The Pi must be reachable on it too, at MQTT_HOST2. Delete these three
// lines if you don't need a backup.
#define WIFI_SSID2 "backup-wifi-name"
#define WIFI_PASS2 "backup-wifi-password"
#define MQTT_HOST2 "10.42.0.1"
