# SpectraSafe — EMQX Cloud MQTT Configuration

## 1. Broker Configuration

SpectraSafe connects to an existing **EMQX Cloud** deployment using MQTT v3.1.1 over TLS:

| Parameter | Value |
|---|---|
| Broker Hostname | `jf115857.ala.asia-southeast1.emqxsl.com` |
| Port | `8883` |
| Transport Security | TLS (`ssl.CERT_REQUIRED`, CA-verified) |
| Authentication | Username + Password (`SpectraSafe` / `EMQX_PASSWORD`) |
| CA Certificate File | `certificates/emqxsl-ca.crt` (DigiCert Global Root G2) |

---

## 2. Authentication & Credential Handling

- **Python Services**: Load `EMQX_HOST`, `EMQX_PORT`, `EMQX_USERNAME`, `EMQX_PASSWORD`, and `EMQX_CA_CERT` from `.env` via `python-dotenv` (`python/config.py`).
- **ESP32 Firmware**: Load `WIFI_SSID`, `WIFI_PASSWORD`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, and `MQTT_PASSWORD` from local gitignored `firmware/config.h` (copied from `firmware/config.example.h`).
- **Security Rules**:
  - Never include `EMQX_PASSWORD` in MQTT payloads, SQLite rows, dashboard responses, or application logs.
  - Never commit `.env` or `firmware/config.h` to version control.

---

## 3. TLS Certificate Handling

The broker presents a certificate chain signed under **DigiCert Global Root G2** (`CN=DigiCert Global Root G2`, `O=DigiCert Inc`, valid `2013-08-01` to `2038-01-15`), provided in `certificates/emqxsl-ca.crt`.

- **ESP32 (`WiFiClientSecure`)**: Calls `secureClient.setCACert(ROOT_CA)` using the exact PEM block from `certificates/emqxsl-ca.crt`. `setInsecure()` is strictly prohibited. Optionally performs a brief non-blocking SNTP sync (`configTime`) so mbedTLS certificate validity checks have accurate wall-clock time when NTP is reachable.
- **Python (`paho-mqtt`)**: Configures:
  ```python
  client.tls_set(ca_certs=str(ca_cert_path), cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
  client.tls_insecure_set(False)
  ```
  This enforces both CA chain verification and hostname matching against `jf115857.ala.asia-southeast1.emqxsl.com`.

---

## 4. Topic Structure & QoS Policy

| Topic | Direction | QoS | Retain | Purpose |
|---|---|---|---|---|
| `spectrasafe/sensor/rgb` | ESP32 -> Python Receiver | ESP32 `PubSubClient` publishes QoS 0; Python subscribes QoS 1 | `false` | Raw averaged TCS3200 RGB scan telemetry |
| `spectrasafe/device/status` | ESP32 -> Python Receiver | LWT QoS 1; online status publish QoS 0 (`PubSubClient`) | `true` | Retained device availability (`ONLINE` / `OFFLINE`) |
| `spectrasafe/scan/result` | Python Receiver -> ESP32 | Python publishes QoS 1; ESP32 subscribes QoS 1 | `false` | Experimental ML classification result returned to edge node |

> **PubSubClient QoS Note**: Arduino `PubSubClient` v2.8 supports QoS 1 for `subscribe()` and Last Will and Testament (`connect(..., willQos=1, ...)`), while `publish()` only sends QoS 0 packets (`PubSubClient.h`). Python `paho-mqtt` supports full QoS 1 for both `subscribe()` and `publish()`.

---

## 5. Message Schemas

### 5.1 Sensor Scan Payload (`spectrasafe/sensor/rgb`)
Published by ESP32 after averaging 10 valid TCS3200 readings per channel:

```json
{
  "device": "SpectraSafe_01",
  "scan_id": "scan_a1b2_b001_0001",
  "red": 1042,
  "green": 795,
  "blue": 846,
  "timestamp_ms": 11212
}
```

Validation rules enforced by `python/utils.py`:
- `device`: non-empty string (`1..64` chars, alphanumeric/`_`/`-`).
- `scan_id`: non-empty string (`1..64` chars).
- `red`, `green`, `blue`: finite numbers strictly `> 0` and `<= 500000`.
- `timestamp_ms`: optional non-negative integer.

### 5.2 Device Status Payload (`spectrasafe/device/status`)
Published with `retain=true`:
- `"ONLINE"` upon successful MQTT connect.
- `"OFFLINE"` automatically delivered by EMQX Last Will and Testament on unexpected disconnect.

### 5.3 Scan Result Payload (`spectrasafe/scan/result`)
Published by `python/mqtt_receiver.py` after ML inference:

```json
{
  "device": "SpectraSafe_01",
  "scan_id": "scan_a1b2_b001_0001",
  "red": 1042,
  "green": 795,
  "blue": 846,
  "prediction": "Experimental model prediction: Safe (Demo Class)",
  "predicted_label": "Safe",
  "confidence": null,
  "validation_status": "NOT_LAB_VALIDATED",
  "in_distribution": true,
  "status": "OK"
}
```

When a reading falls outside the training distribution:

```json
{
  "device": "SpectraSafe_01",
  "scan_id": "scan_a1b2_b001_0002",
  "red": 1795,
  "green": 1429,
  "blue": 1582,
  "prediction": "OUT OF TRAINING RANGE — CALIBRATION REQUIRED",
  "predicted_label": null,
  "confidence": null,
  "validation_status": "NOT_LAB_VALIDATED",
  "in_distribution": false,
  "status": "OUT_OF_RANGE"
}
```

When the ML model file is unavailable:

```json
{
  "device": "SpectraSafe_01",
  "scan_id": "scan_a1b2_b001_0003",
  "red": 1042,
  "green": 795,
  "blue": 846,
  "prediction": "PREDICTION_UNAVAILABLE",
  "predicted_label": null,
  "confidence": null,
  "validation_status": "NOT_LAB_VALIDATED",
  "in_distribution": false,
  "status": "ML_ERROR",
  "error": "Model artifact not loaded"
}
```

---

## 6. Publisher and Subscriber Responsibilities

- **ESP32**:
  - Generates globally unique `scan_id` values across reboots using NVS `Preferences` + chip MAC suffix.
  - Publishes only validated RGB counts (`> 0`).
  - Processes incoming `spectrasafe/scan/result` messages via `mqtt.loop()` and updates the LCD cleanly.
- **Python Receiver**:
  - Never crashes on malformed JSON, unexpected types, or missing fields.
  - Checks `database.scan_exists(scan_id)` before running inference to guarantee idempotent processing.
  - Updates `system_status` in SQLite on connect, disconnect, and periodic heartbeat.

---

## 7. Connection Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| `MQTT Failed. State: -2` (ESP32) | TCP/TLS handshake failure, DNS issue, or blocked port `8883` | Verify internet access on Wi-Fi, confirm `MQTT_HOST` and `8883` outbound firewall rules |
| `MQTT Failed. State: 5` / `rc=5` (Python) | Invalid MQTT username/password | Check `EMQX_USERNAME` and `EMQX_PASSWORD` in `.env` or `firmware/config.h` |
| `SSLCertVerificationError` (Python) | Missing or wrong CA file | Verify `EMQX_CA_CERT=certificates/emqxsl-ca.crt` exists and matches DigiCert Global Root G2 |
| Client disconnects immediately after connect | Duplicate `MQTT_CLIENT_ID` | Ensure ESP32 and Python receiver use distinct `CLIENT_ID` values (`SpectraSafe_ESP32_01` vs `SpectraSafe_Python_Receiver`) |
| No result displayed on ESP32 LCD | `mqtt.loop()` not running or receiver offline | Confirm `python/mqtt_receiver.py` is running and subscribed to `spectrasafe/sensor/rgb` |
