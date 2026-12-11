# SpectraSafe — Portable IoT Spice Optical Screening System

**SpectraSafe** is an end-to-end IoT and Machine Learning optical screening prototype built with an **ESP32 Dev Module**, **TCS3200 color sensor**, **16×2 I2C LCD**, **EMQX Cloud MQTT over TLS**, **Python**, **scikit-learn (KNN)**, **SQLite**, and a **Flask live monitoring dashboard**.

> **Scientific Disclaimer:** `Experimental screening only — not laboratory validated.`
> Demo datasets (`dataset/adulterated_demo.csv`) and regional RGB tables (`dataset/regional/india_states_spice_rgb.csv`) are experimental optical screening tools, not food safety certification or CIE laboratory colorimetry (`NOT_LAB_VALIDATED`).

---

## 1. Project Overview

SpectraSafe captures RGB frequency counts from spice samples using an ESP32 and TCS3200 optical chamber, publishes readings securely over TLS MQTT (`port 8883`) to EMQX Cloud, runs baseline normalization, ML screening (`KNN, k=5` with out-of-distribution checks), and Indian state-based spice RGB reference comparisons, stores deduplicated scan history in SQLite, and visualizes live results in a web dashboard with **Value Screening**, **Colour Calibration**, and **India Spice Intelligence**.

Because telemetry travels through EMQX Cloud over TLS, the ESP32 hardware and laptop dashboard operate across **separate Wi-Fi networks or mobile hotspots**.

---

## 2. Hardware Components

- **ESP32 Dev Module** (30-pin or 38-pin DevKit V1)
- **TCS3200 Programmable Color Sensor Module**
- **16×2 Character LCD** with PCF8574 I2C Adapter (I2C Address `0x27`)
- **Momentary Push Button** (scan trigger)
- **Jumper wires**, USB data cable, light-tight optical chamber

---

## 3. Complete Hardware Wiring

### TCS3200 → ESP32 Dev Module
| TCS3200 Pin | ESP32 GPIO | Configuration / Notes |
|---|---|---|
| `S0` | `25` | `HIGH` (20% frequency scaling) |
| `S1` | `26` | `LOW` (20% frequency scaling) |
| `S2` | `27` | Filter select bit 0 |
| `S3` | `14` | Filter select bit 1 |
| `OUT` | `34` | Input-only GPIO (`pulseIn` frequency capture) |
| `VCC` | Module-rated supply | Verify 3.3V/5V rating |
| `GND` | `GND` | Common ground |
| `OE` | `GND` | Output enable (active LOW) |

### Push Button → ESP32
| Terminal | ESP32 GPIO | Mode |
|---|---|---|
| Terminal 1 | `GPIO 32` | `INPUT_PULLUP` |
| Terminal 2 | `GND` | Active LOW (debounced trigger) |

### 16×2 I2C LCD → ESP32 (`0x27`)
| LCD Pin | ESP32 GPIO |
|---|---|
| `SDA` | `GPIO 21` |
| `SCL` | `GPIO 22` |
| `GND` | `GND` |
| `VCC` | Module-rated supply |

*(Required Arduino libraries: `PubSubClient` v2.8+, `LiquidCrystal_I2C`, and built-in ESP32 `WiFi.h`, `WiFiClientSecure.h`, `Wire.h`, `Preferences.h`. Upload manually via Arduino IDE; see [docs/HARDWARE_WIRING.md](docs/HARDWARE_WIRING.md) and [docs/DEPLOYMENT_GUIDE.md](docs/DEPLOYMENT_GUIDE.md).)*

---

## 4. Software Architecture & Directory Structure

```mermaid
flowchart LR
    TCS["TCS3200 Sensor"] --> ESP["ESP32 Dev Module + LCD + Button"]
    ESP -- "TLS 8883" --> EMQX["EMQX Cloud Broker"]
    EMQX -- "TLS 8883" --> RX["Python MQTT Receiver"]
    RX --> ML["KNN ML Engine + OOD Check"]
    ML --> DB["SQLite Database"]
    RX -- "spectrasafe/scan/result" --> EMQX
    DB --> API["Flask Backend & Live Dashboard"]
```

```text
SpectraSafe/
├── certificates/emqxsl-ca.crt              # DigiCert Global Root G2 TLS CA cert
├── dashboard/
│   ├── templates/index.html                # Value Screening, Colour Calibration, India Spice Intelligence
│   └── static/{css/styles.css, js/dashboard.js}
├── database/spectrasafe.db                 # SQLite scan history, baseline config & spice references
├── dataset/
│   ├── safe.csv                            # Baseline safe turmeric readings
│   ├── adulterated_demo.csv                # Demo class dataset (NOT chemically confirmed adulteration)
│   ├── regional/india_states_spice_rgb.csv # 180 Indian State/UT spice 8-bit RGB references
│   └── real/                               # Controlled sample collection template & README
├── data_external/                          # External Mendeley & Dataful source archives & metadata
├── docs/                                   # Architecture, MQTT, ML validation, wiring & cleanup manifest
├── firmware/
│   ├── spectrasafe_mqtt.ino                # ESP32 TCS3200 + TLS MQTT firmware
│   ├── config.h                            # Local secrets (gitignored)
│   └── config.example.h                    # Firmware configuration template
├── models/                                 # Saved KNN pipeline & JSON metadata
├── python/                                 # Flask app, MQTT receiver, ML, SQLite, calibration & spice modules
├── results/                                # Saved confusion matrix & exploratory plots
├── tests/                                  # Automated pytest suite
├── .env / .env.example                     # EMQX credentials (gitignored) & template
├── train_knn.py                            # Offline KNN training script
├── analyze_dataset.py                      # Exploratory dataset plotter
├── collect_dataset_template.py             # Dataset collector launcher
├── requirements.txt                        # Python dependencies
└── Start_SpectraSafe.bat                   # Windows one-click launcher
```

Detailed diagrams and technical references are in [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md).

---

## 5. MQTT Configuration (EMQX Cloud over TLS)

- **Broker Hostname:** `jf115857.ala.asia-southeast1.emqxsl.com`
- **Port:** `8883` (`MQTT over TLS`, CA verification enabled — never uses `setInsecure()` / `CERT_NONE`)
- **Username:** `SpectraSafe` (password stored privately in `.env` and `firmware/config.h`)
- **CA Certificate:** `certificates/emqxsl-ca.crt`
- **Topics:**
  - `spectrasafe/sensor/rgb` — ESP32 publishes JSON scan readings (`device`, `scan_id`, `red`, `green`, `blue`, `timestamp_ms`)
  - `spectrasafe/device/status` — ESP32 LWT `ONLINE` / `OFFLINE` status
  - `spectrasafe/scan/result` — Python publishes ML prediction & validation status

See [docs/MQTT_CONFIGURATION.md](docs/MQTT_CONFIGURATION.md) for topic schemas and security rules.

---

## 6. Dataset Information & Attributions

| Dataset Path | Purpose | Attribution / Scientific Notes |
|---|---|---|
| `dataset/safe.csv` & `dataset/adulterated_demo.csv` | Baseline KNN demonstration dataset | Experimental hardware benchmark only (`NOT_LAB_VALIDATED`). Second class is demonstration data, not lab-verified adulteration. |
| `dataset/regional/india_states_spice_rgb.csv` | 180 records covering 36 Indian States/UTs × 5 spices (`30` Regional/GI varieties, `150` Generic references) | Imported automatically into SQLite `india_spice_references`. Contains 8-bit sRGB (`0–255`) values used for exploratory relative chromaticity comparison only. |
| `dataset/real/` | Controlled future sample collection schema | Uses `Sample_ID,Red,Green,Blue,Label`. Run `.venv\Scripts\python.exe -m python.data_collector`. |
| `data_external/mendeley_*`, `dataful_*` | Preserved external reference repositories | Preserved raw/processed archives, `SOURCE.md` attributions, and manifests for reference compatibility documentation ([docs/EXTERNAL_DATA_COMPATIBILITY.md](docs/EXTERNAL_DATA_COMPATIBILITY.md)). |

---

## 7. ML Model Explanation & Out-of-Distribution Safety

- Model: `StandardScaler` + `KNeighborsClassifier(n_neighbors=5)` (`models/spectrasafe_knn.joblib`, metadata in `models/model_metadata.json`).
- Retraining does **not** occur per scan; `python/ml_engine.py` loads the saved pipeline once.
- Before outputting any class label, inputs are checked against training feature bounds, per-feature $|Z|$-scores, and scaled nearest-neighbor distances. Any scan outside defensible training limits returns **`"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"`**. See [docs/ML_VALIDATION.md](docs/ML_VALIDATION.md).

---

## 8. Colour Calibration Instructions (Automatic Baseline)

Open the **Colour Calibration** tab (`http://127.0.0.1:5000/calibration`):

- **Automatic Startup Reference:** Defaults to fixed hardware baseline `RED_BASELINE = 1773`, `GREEN_BASELINE = 1315`, `BLUE_BASELINE = 4090` (`±5.0%` engineering stability tolerance) with status `COMPLETE`.
- **Automatic Normalization:** Computes `normalized_R = raw_R / 1773`, `normalized_G = raw_G / 1315`, `normalized_B = raw_B / 4090` while preserving unmodified raw scans in SQLite.
- **Adjustment & Reset:** Edit custom baselines/tolerance in the form or click **Reset to Default (1773 / 1315 / 4090)** at any time.

---

## 9. India Spice Intelligence Instructions

Open the **India Spice Intelligence** tab (`http://127.0.0.1:5000/india`):

1. **Select Indian State / Union Territory** (28 States + 8 Union Territories).
2. **Select Spice** (`Turmeric Powder`, `Chilli Powder`, `Coriander Powder`, `Cumin Powder`, `Black Pepper`).
3. **Click `SCAN SAMPLE`**:
   - Normalizes raw TCS3200 frequency counts against active hardware baselines (`1773 / 1315 / 4090`).
   - Compares normalized sensor channel proportions against the selected CSV reference's 8-bit RGB proportions.
   - Displays a two-slice **Optical Match Score Pie Chart (out of 100%)** with tiered levels (**L1 High 85–100%**, **L2 Moderate 65–84.9%**, **L3 Low 40–64.9%**, **L4 Divergent 0–39.9%**), side-by-side Live vs Reference colour swatches, and `FRESH SCAN` vs `STORED SCAN` status.

---

## 10. Installation (Windows PowerShell)

```powershell
cd D:\SpectraSafe
python -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` to set your real `EMQX_PASSWORD`, and configure `firmware/config.h` from `firmware/config.example.h` for Arduino IDE.

---

## 11. Starting the Backend

Run both the EMQX Cloud MQTT receiver and Flask dashboard together:

```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.run_system
```

Or double-click **`Start_SpectraSafe.bat`**.

*(To run components separately: `.venv\Scripts\python.exe -m python.mqtt_receiver` in Terminal 1 and `.venv\Scripts\python.exe -m python.app` in Terminal 2.)*

---

## 12. Opening the Dashboard & Testing

- Open **`http://127.0.0.1:5000`** in Chrome / Edge / mobile browser.
- Run automated tests:
  ```powershell
  cd D:\SpectraSafe
  .venv\Scripts\python.exe -m pytest -v
  ```
- Local simulated scan (without physical hardware):
  ```powershell
  .venv\Scripts\python.exe -m python.mqtt_receiver --simulate
  ```

---

## 13. Troubleshooting

- **`EMQX_PASSWORD is missing or placeholder 'CHANGE_ME'`:** Confirm `.env` exists in `D:\SpectraSafe` with valid credentials.
- **`Model artifact not found`:** Re-generate artifacts with `.venv\Scripts\python.exe train_knn.py`.
- **`STORED SCAN` shown in India Spice Intelligence:** Latest scan in SQLite is older than 45s; press the ESP32 `GPIO 32` button for a fresh live hardware reading.
- **ESP32 `Sensor Error` / `MQTT Failed`:** Verify TCS3200 `OE -> GND`, `OUT -> GPIO 34`, 2.4 GHz Wi-Fi connectivity, and outbound TCP port `8883`.
