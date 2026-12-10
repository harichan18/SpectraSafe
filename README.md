# SpectraSafe — Portable IoT Turmeric Optical Screening System

**SpectraSafe** is an end-to-end IoT and Machine Learning optical color-screening prototype built with an **ESP32 Dev Module**, **TCS3200 color sensor**, **16×2 I2C LCD**, **EMQX Cloud MQTT over TLS**, **Python**, **scikit-learn (KNN)**, **SQLite**, and a **Flask live monitoring dashboard**.

> **Scientific Disclaimer**: `Experimental screening only — not laboratory validated.`
> The baseline second dataset (`dataset/adulterated_demo.csv`) is a demonstration class rather than chemically verified adulterated turmeric. Predictions are tagged `NOT_LAB_VALIDATED` and must not be presented as food safety certification.

---

## 1. Project Overview

SpectraSafe captures optical RGB reflectance frequency counts from turmeric powder using a TCS3200 sensor inside a controlled optical enclosure, publishes scans over TLS MQTT (`port 8883`) to EMQX Cloud, validates and evaluates each scan using a trained K-Nearest Neighbors (`k=5`) pipeline with out-of-distribution (OOD) detection, stores deduplicated records in SQLite, publishes experimental results back to the ESP32, and visualizes live telemetry in a web dashboard.

Because communication passes through EMQX Cloud over TLS, the ESP32 and laptop work seamlessly even on **separate Wi-Fi networks or mobile hotspots**.

---

## 2. Key Features

- **Preserved TCS3200 Measurement Method**: 20% frequency scaling (`S0=HIGH, S1=LOW`), 10-sample `pulseIn` frequency averaging (`1000000.0 / pulseWidth`), timeout/sensor fault rejection.
- **Hardened ESP32 Firmware**: Reboot-safe unique `scan_id` generation (`Preferences` + MAC tag), push-button debouncing (`GPIO 32`), 16×2 I2C LCD feedback (`0x27`), LWT `ONLINE`/`OFFLINE` tracking, and `spectrasafe/scan/result` subscription.
- **Secure Cloud MQTT over TLS**: `WiFiClientSecure` + `paho-mqtt` with DigiCert Global Root G2 CA verification (`certificates/emqxsl-ca.crt`) and externalized credentials (`.env` and `firmware/config.h`).
- **Reusable KNN + OOD Safeguards**: Uses saved `StandardScaler` + `KNeighborsClassifier` without retraining per scan; flags out-of-range inputs as `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"`.
- **SQLite History & CSV Export**: Parameterized queries, `UNIQUE(scan_id)` duplicate prevention, and one-click CSV export.
- **Responsive Live Dashboard**: Real-time overview, RGB KPI cards, normalized color preview, bar & trend charts, successive scan deltas, ML disclaimer/OOD alerts, and system diagnostics.

---

## 3. System Architecture

```mermaid
flowchart LR
    TCS["TCS3200 Sensor"] --> ESP["ESP32 Dev Module + LCD + Button"]
    ESP -- "TLS 8883" --> EMQX["EMQX Cloud Broker"]
    EMQX -- "TLS 8883" --> RX["Python MQTT Receiver"]
    RX --> ML["KNN ML Engine + OOD Check"]
    ML --> DB["SQLite Database"]
    RX -- "spectrasafe/scan/result" --> EMQX
    DB --> API["Flask API + Live Dashboard"]
```

Detailed diagrams and component specs are documented in:
- [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md)
- [docs/MQTT_CONFIGURATION.md](docs/MQTT_CONFIGURATION.md)
- [docs/ML_VALIDATION.md](docs/ML_VALIDATION.md)
- [docs/HARDWARE_WIRING.md](docs/HARDWARE_WIRING.md)
- [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md)

---

## 4. Hardware Requirements

- ESP32 Dev Module (30-pin or 38-pin DevKit V1)
- TCS3200 Programmable Color Sensor Module
- 16×2 Character LCD with PCF8574 I2C Adapter (Address `0x27`)
- Momentary Push Button
- Jumper wires, USB data cable, matte-black light-tight optical chamber

---

## 5. Complete Hardware Wiring

### TCS3200 -> ESP32 Dev Module
| TCS3200 | ESP32 GPIO | Notes |
|---|---|---|
| `S0` | `25` | `HIGH` (20% frequency scaling) |
| `S1` | `26` | `LOW` (20% frequency scaling) |
| `S2` | `27` | Filter select bit 0 |
| `S3` | `14` | Filter select bit 1 |
| `OUT` | `34` | Input-only GPIO |
| `VCC` | Module-rated supply | Verify 3.3V/5V rating |
| `GND` | `GND` | Common ground |
| `OE` | `GND` | Output enable (active LOW) |

### Push Button -> ESP32
| Terminal | ESP32 | Mode |
|---|---|---|
| Terminal 1 | `GPIO 32` | `INPUT_PULLUP` |
| Terminal 2 | `GND` | Active LOW |

### 16×2 I2C LCD -> ESP32 (`0x27`)
| LCD Pin | ESP32 |
|---|---|
| `SDA` | `GPIO 21` |
| `SCL` | `GPIO 22` |
| `GND` | `GND` |
| `VCC` | Module-rated supply |

---

## 6. Required Software

- **Windows 10 / 11**
- **Python 3.10+** (verified on Python 3.14)
- **Arduino IDE 2.x** (or 1.8.19+) with **ESP32 by Espressif Systems** board package

---

## 7. Required Arduino Libraries

Install via Arduino IDE **Library Manager**:
1. `PubSubClient` by Nick O'Leary (`v2.8+`)
2. `LiquidCrystal_I2C` (`0x27` I2C LCD library supporting `init()` / `backlight()`)

Built-in ESP32 core libraries used: `WiFi.h`, `WiFiClientSecure.h`, `Wire.h`, `Preferences.h`.

---

## 8. ESP32 Firmware Configuration

1. Copy [firmware/config.example.h](firmware/config.example.h) to `firmware/config.h`.
2. Edit `firmware/config.h` with your local 2.4 GHz Wi-Fi SSID/password and EMQX password (`MQTT_PASSWORD`).
3. Leave `firmware/config.h` untracked (automatically excluded by `.gitignore`).

---

## 9. Manual Arduino IDE Upload Procedure

> Firmware is uploaded manually via Arduino IDE; no automatic COM-port upload is performed.

1. Open `firmware/spectrasafe_mqtt.ino` in **Arduino IDE** (confirm `config.h` sits in the same sketch directory).
2. Select **Tools -> Board -> ESP32 Arduino -> ESP32 Dev Module**.
3. Set **Upload Speed**: `115200`, **CPU Frequency**: `240MHz`, **Flash Size**: `4MB (32Mb)`, **Port**: your ESP32 COM port.
4. Click **Verify** to compile, then click **Upload**.
5. Open **Serial Monitor** at **`115200` baud** to confirm Wi-Fi and EMQX TLS connection.

---

## 10. EMQX Cloud Configuration

- **Hostname**: `jf115857.ala.asia-southeast1.emqxsl.com`
- **Port**: `8883` (MQTT over TLS)
- **Username**: `SpectraSafe`
- **CA Certificate**: `certificates/emqxsl-ca.crt` (DigiCert Global Root G2)
- **Topics**:
  - `spectrasafe/sensor/rgb` (ESP32 -> Python)
  - `spectrasafe/device/status` (ESP32 LWT `ONLINE`/`OFFLINE`)
  - `spectrasafe/scan/result` (Python -> ESP32)

---

## 11. Python Environment Setup (Windows PowerShell)

```powershell
cd D:\SpectraSafe
python -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

*(Using `.venv\Scripts\python.exe -m pip` and `--system-site-packages` avoids Windows Smart App Control blocks on newly downloaded binary `.pyd`/`.exe` shims while keeping pure-Python dependencies isolated in `.venv`.)*

Edit `.env` and replace `EMQX_PASSWORD=CHANGE_ME` with your actual EMQX password.

---

## 12. ML Model Training

Train the KNN model (`k=5`) and export `models/spectrasafe_knn.joblib` + `models/model_metadata.json`:

```powershell
.venv\Scripts\python.exe train_knn.py
```

Optional dataset exploration plots:

```powershell
.venv\Scripts\python.exe analyze_dataset.py
```

---

## 13. MQTT Receiver Startup

```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.mqtt_receiver
```

---

## 14. Dashboard Startup

```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.app
```

Or launch both services together in one terminal:

```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.run_system
```

Open **`http://127.0.0.1:5000`** in your browser.

---

## 15. Database Management & Data Collection

- SQLite database file: `database/spectrasafe.db` (auto-created on startup).
- Export scan history via dashboard **Export CSV** button or `GET /api/scans/export`.
- Collect controlled new `Sample_ID` readings into `dataset/real/turmeric_real_dataset.csv`:

```powershell
.venv\Scripts\python.exe -m python.data_collector
```

---

## 16. Testing Procedures

### A. Automated Unit & Mocked Integration Tests
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m pytest -v
```

### B. Local Simulated MQTT Test (No ESP32 or Broker Needed)
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.mqtt_receiver --simulate
```

### C. Optional Live EMQX Cloud Simulated Scan (Requires `.env`)
With `mqtt_receiver.py` running in Terminal 1:
```powershell
.venv\Scripts\python.exe -m python.mqtt_receiver --publish-test --rgb 1042 795 846
```

### D. Physical Hardware Test (Manual)
Flash firmware manually via Arduino IDE, press the GPIO 32 button, and verify Serial Monitor, 16×2 LCD, Python receiver logs, and live browser dashboard updates.

---

## 17. Troubleshooting

- **`EMQX_PASSWORD is missing or placeholder 'CHANGE_ME'`**: Ensure `.env` exists in `D:\SpectraSafe` with your real EMQX password.
- **`Model artifact not found`**: Run `.venv\Scripts\python.exe train_knn.py` before starting the receiver.
- **ESP32 `Sensor Error` on LCD**: Check TCS3200 `OE -> GND`, `OUT -> GPIO 34`, and power pins.
- **ESP32 `MQTT Failed. State: -2`**: Verify 2.4 GHz Wi-Fi internet access and outbound TCP `8883`.

---

## 18. Security Precautions

- Never commit `.env` or `firmware/config.h`.
- Never disable TLS certificate verification (`setInsecure()` / `CERT_NONE`).
- Never embed passwords in MQTT payloads, SQLite records, or dashboard API responses.

---

## 19. Scientific Limitations

- `dataset/adulterated_demo.csv` is a demonstration class, not chemically confirmed adulterated turmeric.
- Demo clusters have near-zero intra-class variance ($\sigma < 1.0$) from static setups; 100% test separation on demo data proves pipeline correctness only.
- Out-of-distribution readings (including uncalibrated ambient-light shifts such as `1795, 1429, 1582`) trigger `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"` instead of forcing a prediction.

---

## 20. Future Improvements

1. Collect genuine multi-batch `Sample_ID`-tracked turmeric reference datasets using a standardized light-tight 3D-printed enclosure.
2. Perform `GroupKFold` cross-validation across independent physical batches.
3. Add optional Clear-channel normalization (`R/C`, `G/C`, `B/C`) once a controlled real dataset is collected.
4. Support multi-device fleet filtering in the dashboard UI.
