# SpectraSafe — System Architecture

## 1. High-Level Architecture

SpectraSafe is a portable experimental IoT optical screening system for turmeric powder color analysis. It separates physical optical acquisition (ESP32 + TCS3200), cross-network cloud transport (EMQX Cloud MQTT over TLS), inference and persistence (Python receiver + KNN model + SQLite), and visualization (Flask REST API + responsive browser dashboard).

Because the ESP32 and laptop communicate strictly through the EMQX Cloud MQTT broker over port `8883` with TLS, the hardware node and the laptop backend can operate on completely different Wi-Fi networks or mobile hotspots.

```mermaid
flowchart TD
    subgraph HW["Hardware Layer (Edge Node)"]
        TCS["TCS3200 Color Sensor (S0-S3, OUT)"] --> ESP["ESP32 Dev Module"]
        BTN["Push Button (GPIO 32 INPUT_PULLUP)"] --> ESP
        ESP --> LCD["16x2 I2C LCD (0x27, SDA 21 / SCL 22)"]
    end

    subgraph COMM["Communication Layer (Cloud Broker)"]
        ESP -- "MQTT over TLS 8883 (QoS 0 publish)" --> EMQX["EMQX Cloud Broker (jf115857.ala.asia-southeast1.emqxsl.com)"]
        EMQX -- "MQTT over TLS 8883 (QoS 1 subscribe)" --> ESP
        EMQX -- "MQTT over TLS 8883 (QoS 1)" --> RX["Python MQTT Receiver"]
        RX -- "MQTT over TLS 8883 (QoS 1)" --> EMQX
    end

    subgraph PROC["Processing & Storage Layer"]
        RX --> VAL["RGB & Payload Validator"]
        VAL --> PRE["StandardScaler Preprocessing"]
        PRE --> KNN["KNN Prediction Engine + OOD Check"]
        KNN --> RESVAL["Prediction Validation & Disclaimer Tagging"]
        RESVAL --> DB["SQLite Database (database/spectrasafe.db)"]
        RESVAL --> RX
    end

    subgraph APP["Application Layer (Laptop / Browser)"]
        DB --> API["Flask Backend API (python/app.py)"]
        API --> UI["Live Monitoring Dashboard (HTML/CSS/JS)"]
    end
```

---

## 2. Hardware Architecture

The edge sensing unit consists of an **ESP32 Dev Module** wired directly to a **TCS3200** light-to-frequency sensor, a **16×2 I2C LCD** (`0x27`), and a **tactile push button**.

- **TCS3200 Frequency Scaling**: `S0 = HIGH` (GPIO 25), `S1 = LOW` (GPIO 26) configures 20% output frequency scaling.
- **Filter Selection**: `S2` (GPIO 27) and `S3` (GPIO 14) select Red (`LOW/LOW`), Green (`HIGH/HIGH`), and Blue (`LOW/HIGH`) photodiode banks sequentially.
- **Signal Acquisition**: `SENSOR_OUT` (GPIO 34, input-only pin) is sampled using `pulseIn(SENSOR_OUT, LOW, 100000UL)` 10 times per channel, converted to pseudo-frequency counts via `1000000.0 / pulseWidth`, and averaged when at least 8 of 10 samples succeed.
- **User Trigger & Feedback**: Pressing the GPIO 32 button (`INPUT_PULLUP`) triggers a scan after 40 ms debounce. Local feedback is displayed on the 16×2 LCD via I2C (`SDA = 21`, `SCL = 22`).

See [HARDWARE_WIRING.md](HARDWARE_WIRING.md) for the complete pin table and optical chamber rules.

---

## 3. Software Architecture

The software stack is organized into single-responsibility modules:

| Layer | Module | Responsibility |
|---|---|---|
| Firmware | `firmware/spectrasafe_mqtt.ino` | Sensor init, RGB sampling, button debounce, LCD feedback, Wi-Fi/TLS MQTT client, scan publishing, result subscription |
| Firmware Config | `firmware/config.example.h` | Template for local `config.h` holding Wi-Fi and EMQX credentials (gitignored) |
| Configuration | `python/config.py` | Loads `.env` safely, resolves paths, defines validation bounds and topic defaults |
| Shared Utilities | `python/utils.py` | Structured logging with secret redaction, payload parsing, device/scan/RGB validators |
| ML Training | `train_knn.py` | Trains `StandardScaler` + `KNeighborsClassifier`, runs Group/Stratified evaluation, exports `models/spectrasafe_knn.joblib` |
| ML Inference | `python/ml_engine.py` | Loads saved model once, scales RGB inputs, checks training distribution bounds, returns structured experimental results |
| Persistence | `python/database.py` | Thread-safe SQLite CRUD, duplicate `scan_id` protection, live component status heartbeats, CSV export |
| Cloud Bridge | `python/mqtt_receiver.py` | TLS Paho MQTT subscriber/publisher, deduplication, validation, ML execution, DB logging, result publishing |
| Dataset Manager | `python/data_collector.py` | Controlled CSV data collection (`Sample_ID,Red,Green,Blue,Label`) into `dataset/real/` |
| Web API & UI | `python/app.py`, `dashboard/` | Flask REST API reading SQLite state + responsive browser UI for telemetry, RGB charts, ML output, and history |

---

## 4. MQTT Communication Architecture

All cloud messaging routes through **EMQX Cloud** (`jf115857.ala.asia-southeast1.emqxsl.com:8883`) over **TLS 1.2+**:

- `spectrasafe/sensor/rgb` (**ESP32 -> EMQX -> Python Receiver**): JSON scan payload containing `device`, `scan_id`, `red`, `green`, `blue`, `timestamp_ms`.
- `spectrasafe/device/status` (**ESP32 -> EMQX -> Python Receiver**): Retained `"ONLINE"` / LWT `"OFFLINE"` lifecycle state.
- `spectrasafe/scan/result` (**Python Receiver -> EMQX -> ESP32**): JSON prediction result containing `device`, `scan_id`, `red`, `green`, `blue`, `prediction`, `confidence`, `validation_status`.

---

## 5. Data Flow Diagram

```mermaid
sequenceDiagram
    participant User as Operator / Sample
    participant ESP as ESP32 + TCS3200
    participant EMQX as EMQX Cloud (TLS 8883)
    participant RX as Python MQTT Receiver
    participant ML as KNN ML Engine
    participant DB as SQLite DB
    participant UI as Flask Dashboard

    User->>ESP: Press scan button (GPIO 32)
    ESP->>ESP: Read R, G, B (10x pulseIn avg) & generate unique scan_id
    ESP->>EMQX: Publish JSON to spectrasafe/sensor/rgb
    EMQX->>RX: Deliver scan payload (QoS 1)
    RX->>RX: Parse JSON & validate device, scan_id, R/G/B
    RX->>DB: Check duplicate scan_id
    alt New valid scan
        RX->>ML: Predict(R, G, B, scan_id)
        ML-->>RX: Experimental prediction + OOD check + NOT_LAB_VALIDATED
        RX->>DB: Insert scan record & update status
        RX->>EMQX: Publish result to spectrasafe/scan/result (QoS 1)
        EMQX-->>ESP: Deliver result notification
        ESP->>User: Show status on 16x2 LCD & Serial
    else Duplicate or malformed
        RX->>DB: Log error or skip duplicate safely
    end
    UI->>DB: Poll /api/status, /api/latest-scan, /api/scans
    DB-->>UI: Real telemetry & experimental result
```

---

## 6. Component Responsibilities

1. **ESP32 Firmware**: Maintains Wi-Fi and TLS MQTT connectivity, enforces valid sensor sampling (>= 8 of 10 pulse captures per channel), generates reboot-safe unique `scan_id` values via NVS `Preferences`, and reports LWT status.
2. **EMQX Cloud Broker**: Authenticates clients using username/password over TLS, routes pub/sub topics across independent networks, and fires Last Will and Testament (`OFFLINE`) if the ESP32 drops unexpectedly.
3. **Python MQTT Receiver**: Validates incoming payloads, blocks duplicates, invokes the pre-trained KNN engine without retraining, persists results to SQLite, publishes predictions back to `spectrasafe/scan/result`, and writes heartbeats to SQLite.
4. **ML Prediction Engine**: Applies the exact fitted `StandardScaler` and `KNeighborsClassifier`, checks z-scores and scaled Euclidean neighbor distance against training distribution bounds, and labels OOD inputs as `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"`.
5. **SQLite Storage**: Enforces `UNIQUE(scan_id)`, uses parameterized SQL queries only, stores scan history and live receiver/MQTT/ESP32 status without storing credentials, and generates CSV exports.
6. **Flask Backend & Dashboard**: Serves read-only API endpoints backed exclusively by SQLite and renders live cards, charts, disclaimers, and CSV download controls.

---

## 7. Communication Protocols

| Hop | Protocol | Security / Integrity | Notes |
|---|---|---|---|
| TCS3200 <-> ESP32 | Digital GPIO + Square Wave Frequency | Hardware electrical isolation | `pulseIn` timeout `100,000 us` prevents infinite blocking |
| ESP32 <-> LCD | I2C (`Wire.h`, `0x27`) | Local bus (GPIO 21/22) | 16 columns x 2 rows |
| ESP32 <-> EMQX | MQTT v3.1.1 over TLS (`8883`) | DigiCert Global Root G2 CA + Username/Password | `PubSubClient` publishes QoS 0, subscribes & LWT at QoS 1 |
| Python <-> EMQX | MQTT v3.1.1 over TLS (`8883`) | `ssl.CERT_REQUIRED` + `emqxsl-ca.crt` + Auth | Paho MQTT subscribes and publishes at QoS 1 |
| Browser <-> Flask | HTTP/JSON (`127.0.0.1:5000`) | Local loopback binding by default | Read-only GET endpoints; zero secret exposure |

---

## 8. Failure-Handling Strategy

- **Sensor Timeout / Wiring Fault**: `readColor()` returns `-1` if fewer than 8 of 10 `pulseIn` samples succeed; `performScan()` aborts MQTT publishing and shows `Sensor Error` on the LCD.
- **Wi-Fi / MQTT Disconnect**: ESP32 uses non-blocking `millis()` retry intervals (`10s` Wi-Fi, `5s` MQTT). EMQX publishes retained `"OFFLINE"` LWT on ungraceful drop. Python `mqtt_receiver.py` uses Paho `reconnect_delay_set(min_delay=2, max_delay=60)` and updates SQLite status on disconnect.
- **Malformed or Out-of-Range JSON**: Python receiver catches JSON decode errors, validates required keys and numeric bounds (`1 <= RGB <= 500000`), logs structured warnings, and continues running without crashing.
- **Duplicate Scan Delivery**: Checked in `database.scan_exists()` and enforced at schema level with `UNIQUE(scan_id)` (`sqlite3.IntegrityError` handled cleanly).
- **Missing ML Model**: `ml_engine.py` raises/returns a structured `ML_UNAVAILABLE` status; receiver records the raw scan with `"PREDICTION_UNAVAILABLE"` and publishes an error result payload instead of fabricating predictions.
- **Out-of-Distribution Readings**: Flagged explicitly as `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"` rather than forcing a misleading `"Safe"` or `"Adulterated"` prediction.

---

## 9. Security Architecture

- **Transport Security**: Both ESP32 (`WiFiClientSecure.setCACert`) and Python (`ssl.CERT_REQUIRED` via `certificates/emqxsl-ca.crt`) verify the DigiCert Global Root G2 CA chain and broker hostname. `setInsecure()` is never used.
- **Credential Isolation**: Real passwords live solely in gitignored `.env` (Python) and gitignored `firmware/config.h` (ESP32). Templates `.env.example` and `firmware/config.example.h` hold placeholders only.
- **Log Redaction**: `python/utils.py` installs a logging filter that masks configured secret values if accidentally formatted into log messages.
- **Database & API Hygiene**: Parameterized SQL prevents SQL injection; MQTT passwords are never saved in SQLite or returned by Flask JSON endpoints.

---

## 10. Deployment Architecture

```mermaid
flowchart LR
    subgraph Field["Portable Hardware Unit"]
        ESP32["ESP32 + TCS3200 + LCD"] -- "Hotspot / Wi-Fi A" --> Internet
    end
    subgraph Cloud["Managed Cloud"]
        Internet["Public Internet (TLS 8883)"] --> EMQX["EMQX Cloud Serverless"]
    end
    subgraph Host["Laptop / Ground Station"]
        EMQX -- "Wi-Fi B / Ethernet" --> PY["python/mqtt_receiver.py"]
        PY --> SQLite["database/spectrasafe.db"]
        PY --> Model["models/spectrasafe_knn.joblib"]
        SQLite --> Flask["python/app.py (127.0.0.1:5000)"]
        Flask --> Browser["Operator Browser"]
    end
```

1. **Edge Firmware**: Flash `firmware/spectrasafe_mqtt.ino` (with local `firmware/config.h`) manually via Arduino IDE.
2. **Model Training**: Run `python train_knn.py` once to generate `models/spectrasafe_knn.joblib` and `models/model_metadata.json`.
3. **Runtime Services**: Start `python python/mqtt_receiver.py` and `python python/app.py` (or `python python/run_system.py` for unified startup) on the laptop.
