#ifndef SPECTRASAFE_CONFIG_H
#define SPECTRASAFE_CONFIG_H

// ============================================================================
// SpectraSafe Local Firmware Configuration Template
// ============================================================================
// INSTRUCTIONS:
//   1. Copy this file to `config.h` in the same folder as `spectrasafe_mqtt.ino`.
//   2. Replace the placeholder values below with your real Wi-Fi & EMQX details.
//   3. NEVER commit `config.h` to Git (it is ignored via `.gitignore`).
// ============================================================================

// 1. Wi-Fi Credentials (2.4 GHz network required by ESP32)
#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// 2. EMQX Cloud MQTT Broker Settings
#define MQTT_HOST "jf115857.ala.asia-southeast1.emqxsl.com"
#define MQTT_PORT 8883
#define MQTT_USERNAME "SpectraSafe"
#define MQTT_PASSWORD "CHANGE_ME"

// 3. Device Identification
// Keep DEVICE_ID and MQTT_CLIENT_ID distinct from the Python receiver client ID.
#define DEVICE_ID "SpectraSafe_01"
#define MQTT_CLIENT_ID "SpectraSafe_ESP32_01"

// 4. MQTT Topics
#define RGB_TOPIC "spectrasafe/sensor/rgb"
#define STATUS_TOPIC "spectrasafe/device/status"
#define RESULT_TOPIC "spectrasafe/scan/result"

#endif  // SPECTRASAFE_CONFIG_H
