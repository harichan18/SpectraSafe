# SpectraSafe — Project Summary

**Project:** SpectraSafe — Portable IoT Spice Optical Screening System  
**Repository:** `D:\SpectraSafe` (Git branch: `main`, user: `harichan`)  
**Status:** Active prototype / experimental screening system  
**License/Disclaimer:** Experimental screening only — **not laboratory validated** (`NOT_LAB_VALIDATED`). Not food-safety certification or CIE laboratory colorimetry.

---

## 1. Project Overview

SpectraSafe is an end-to-end IoT and Machine Learning optical screening prototype built around:

| Component | Technology |
|---|---|
| Edge MCU | ESP32 Dev Module (30-pin or 38-pin DevKit V1) |
| Optical sensor | TCS3200 programmable light-to-frequency color sensor |
| Display | 16×2 I2C LCD via PCF8574 adapter (I2C address `0x27`) |
| User input | Momentary push button (GPIO 32, active LOW, debounced) |
| Cloud transport | EMQX Cloud MQTT broker over TLS (port `8883`) |
| Python backend | Flask REST API + Paho MQTT receiver |
| ML model | scikit-learn `StandardScaler` + `KNeighborsClassifier(k=5)` |
| Storage | SQLite (`database/spectrasafe.db`) |
| Dashboard | Responsive HTML/CSS/JS browser UI (live monitoring) |
| Firmware language | Arduino C++ (`spectrasafe_mqtt.ino`) |

Because all telemetry crosses EMQX Cloud over TLS, the ESP32 hardware and the laptop dashboard can run on **completely separate Wi-Fi networks or mobile hotspots**.

**Core workflow:**
1. Operator presses the GPIO 32 button on the ESP32.
2. TCS3200 samples Red/Green/Blue via `pulseIn` (10 samples per channel, ≥8 must succeed).
3. ESP32 publishes a JSON RGB payload to `spectrasafe/sensor/rgb` on EMQX Cloud (QoS 0).
4. Python MQTT receiver subscribes (QoS 1), validates/deduplicates the payload, runs KNN inference with out-of-distribution (OOD) checks, and writes the record to SQLite.
5. Receiver publishes the experimental prediction back to `spectrasafe/scan/result`; ESP32 displays it on the LCD.
6. Flask dashboard reads SQLite state via read-only REST endpoints and renders live readings, charts, history, colour calibration, and India spice intelligence.

**High-level data flow:**
```
TCS3200 Sensor → ESP32 Dev Module →(TLS MQTT 8883)→ EMQX Cloud Broker
                                                    ↓
                              Python MQTT Receiver → KNN ML Engine + OOD Check → SQLite DB
                                                                           ↓
                                                                Flask Backend → Browser Dashboard
```

---

## 2. Hardware Components & Wiring

**Components:**
- ESP32 Dev Module (30-pin / 38-pin DevKit V1)
- TCS3200 Programmable Color Sensor Module
- 16×2 Character LCD with PCF8574 I2C Adapter (`0x27`)
- Momentary push button (scan trigger)
- Jumper wires, USB data cable, light-tight optical chamber

**Required Arduino libraries:** `PubSubClient` v2.8+, `LiquidCrystal_I2C`, built-in `WiFi.h`, `WiFiClientSecure.h`, `Wire.h`, `Preferences.h`.

**TCS3200 pin mapping (ESP32 Dev Module):**
| TCS3200 Pin | ESP32 GPIO | Configuration |
|---|---|---|
| S0 | GPIO 25 | HIGH (20% frequency scaling) |
| S1 | GPIO 26 | LOW (20% frequency scaling) |
| S2 | GPIO 27 | Filter select bit 0 |
| S3 | GPIO 14 | Filter select bit 1 |
| OUT | GPIO 34 | Input-only GPIO (`pulseIn` frequency capture) |
| VCC | Module-rated supply | Verify 3.3V / 5V rating |
| GND | GND | Common ground |
| OE | GND | Output enable (active LOW) |

**Push button:** Terminal 1 → GPIO 32 (`INPUT_PULLUP`); Terminal 2 → GND (active LOW, 40 ms debounce).

**LCD (I2C, `0x27`):** SDA → GPIO 21; SCL → GPIO 22; VCC/GND to module supply.

**Firmware config:** `firmware/config.example.h` → copy to `firmware/config.h` (gitignored; holds local Wi-Fi and EMQX credentials). Upload manually via Arduino IDE.

---

## 3. Software Architecture

### Layered architecture (from `docs/SYSTEM_ARCHITECTURE.md`)

| Layer | Module | Responsibility |
|---|---|---|
| Firmware | `firmware/spectrasafe_mqtt.ino` | Sensor init, RGB sampling, button debounce, LCD feedback, Wi-Fi/TLS MQTT client, scan publishing, result subscription |
| Firmware Config | `firmware/config.example.h` / `config.h` | Template and local secrets (gitignored) |
| Configuration | `python/config.py` | Loads `.env`, resolves paths, defines validation bounds and topic defaults |
| Utilities | `python/utils.py` | Structured logging with secret redaction, payload parsing, device/scan/RGB validators |
| ML Training | `train_knn.py` | Trains StandardScaler + KNN, group/stratified evaluation, exports model artifact |
| ML Inference | `python/ml_engine.py` | Loads model once, scales RGB, OOD checks, structured results |
| Persistence | `python/database.py` | Thread-safe SQLite CRUD, duplicate `scan_id` protection, status heartbeats, CSV export |
| Cloud Bridge | `python/mqtt_receiver.py` | TLS Paho MQTT, deduplication, validation, ML execution, DB logging, result publishing |
| Dataset Manager | `python/data_collector.py` | Controlled CSV collection (`Sample_ID,Red,Green,Blue,Label`) into `dataset/real/` |
| Colour Calibration | `python/colour_calibration.py` | Repeated-scan aggregation, dark/white normalization, CIE XYZ/Lab CCM, CIEDE2000 |
| India Spice | `python/india_spice.py` | State→Spice→Scan→Compare chromaticity workflow |
| Regional Intelligence | `python/regional_intelligence.py` | Read-only agriculture statistics over processed public datasets |
| External Optical Research | `python/optical_research.py` | Read-only Mendeley research data (colourimeter, FTIR, spectral, image features, multispectral) |
| Web API & UI | `python/app.py` + `dashboard/` | Flask API + responsive browser dashboard |

### MQTT topics (EMQX Cloud, `jf115857.ala.asia-southeast1.emqxsl.com:8883`, TLS)
| Topic | Direction | Payload |
|---|---|---|
| `spectrasafe/sensor/rgb` | ESP32 → Python | `{device, scan_id, red, green, blue, timestamp_ms}` |
| `spectrasafe/device/status` | ESP32 → Python | Retained `ONLINE` / LWT `OFFLINE` |
| `spectrasafe/scan/result` | Python → ESP32 | `{device, scan_id, prediction, confidence, validation_status, …}` |

**Security:** DigiCert Global Root G2 CA verification on both ESP32 (`setCACert`) and Python (`ssl.CERT_REQUIRED`). `setInsecure()` / `CERT_NONE` is never used. Credentials live only in gitignored `.env` (Python) and `firmware/config.h` (ESP32); templates hold placeholders only. Logs use a secret-redacting filter.

### ML model (experimental)
- Artifact: `models/spectrasafe_knn.joblib` (`StandardScaler` + `KNeighborsClassifier(n_neighbors=5)`)
- Metadata: `models/model_metadata.json`
- Training source: `dataset/safe.csv` (100 Safe readings) + `dataset/adulterated_demo.csv` (98 demo readings, NOT lab-verified)
- Classes: `Safe`, `Adulterated`; test accuracy 1.0 on demo split (pipeline verification only, not lab-validated)
- Trained: 2026-12-10T17:10:19+00:00; 158 train / 40 test rows
- OOD thresholds: max scaled NN distance 1.5; max |z-score| 3.0
- Out-of-training-range inputs return: `"OUT OF TRAINING RANGE — CALIBRATION REQUIRED"` rather than a forced class label
- Model is loaded once per process; no per-scan retraining

---

## 4. Directory Structure

```
SpectraSafe/
├── .env / .env.example              # EMQX credentials (gitignored) + template
├── .cursorrules
├── LOVABLE.md                       # AI agent project rules
├── .gitignore
├── .vscode/settings.json
├── Start_SpectraSafe.bat            # Windows one-click launcher
├── requirements.txt                 # Python dependencies
├── analyze_dataset.py               # Exploratory dataset plotter
├── train_knn.py                     # Offline KNN training pipeline (k=5)
├── collect_dataset_template.py      # Dataset collector launcher
├── dashboard/
│   ├── templates/index.html         # Value Screening / Colour Calibration / India Spice Intelligence
│   └── static/{css/styles.css, js/dashboard.js}
├── database/spectrasafe.db          # SQLite scan history & component telemetry
├── dataset/
│   ├── safe.csv                     # Baseline safe turmeric TCS3200 readings
│   ├── adulterated_demo.csv         # Demo class (NOT chemically confirmed)
│   ├── regional/
│   │   └── india_states_spice_rgb.csv   # 180 Indian State/UT × spice 8-bit RGB references
│   └── real/                        # Controlled sample collection template + README
├── data_external/                   # Preserved Mendeley & Dataful external archives + metadata
├── docs/                            # Architecture, MQTT, ML validation, wiring, cleanup manifest, external data compatibility
├── firmware/
│   ├── spectrasafe_mqtt.ino         # ESP32 firmware
│   ├── config.h                     # Local secrets (gitignored)
│   └── config.example.h             # Firmware config template
├── models/
│   ├── spectrasafe_knn.joblib       # Trained KNN pipeline artifact
│   ├── model_metadata.json          # Model metadata
│   ├── research_cache.json
│   ├── research_colourimeter_benchmark.json
│   └── research_multispectral_summary.json
├── python/
│   ├── __init__.py, app.py, config.py, utils.py
│   ├── ml_engine.py, mqtt_receiver.py, database.py
│   ├── data_collector.py, colour_calibration.py
│   ├── india_spice.py, regional_intelligence.py
│   ├── optical_research.py, external_sources.py
│   ├── agriculture_stats.py, ingest_mendeley_colourimeter.py
│   ├── ingest_mendeley_multispectral.py, run_system.py, optical_research.py
├── results/                         # Saved confusion matrix & exploratory plots (PNG)
├── tests/                           # Automated pytest suite
├── archive/review_required/         # Archived review material (SpectraSafe.ino, project_summary.txt, cursorrules)
└── certificates/emqxsl-ca.crt       # DigiCert Global Root G2 TLS CA cert
```

---

## 5. Dashboard Views

The Flask dashboard runs at `http://127.0.0.1:5000` (configurable via `.env`) with three tabbed views:

### 5.1 Value Screening (turmeric)
- Live sensor readings (R/G/B raw TCS3200 frequency counts from latest scan)
- Normalized color preview swatch (proportional scaling, not calibrated sRGB)
- Successive scan comparison (ΔRed/ΔGreen/ΔBlue)
- RGB bar chart (canvas) vs training reference means
- Historical RGB trend line chart (last 20 scans)
- Scan history table with search, in-distribution filtering, and CSV export

### 5.2 Colour Calibration (calibration)
- Automatic sensor baseline normalization: `normalized_R = raw_R / 1773`, `G / 1419`, `B / 1575`
- Default baseline: RED=1773, GREEN=1419, BLUE=1575, tolerance ±5.0%, status COMPLETE
- Editable baseline values, tolerance, rolling baseline option (tight ±2.5% lock, EMA α=0.1, only updates when already inside lock)
- Reset to default button
- Optional dark reference / matte white reference capture
- Swatch palette storage with colour family, shade name, median RGB, Chart CIE Lab (L*, a*, b*)
- Regularized 3×3 Colour Correction Matrix (Normalized RGB → CIE XYZ, D65) fitted from ≥4 chart-referenced swatches
- CIELAB conversion + exact CIEDE2000 (ΔE 2000) colour difference
- Reliability tiers: HIGH (ΔE≤3), MODERATE (≤8), LOW (>8); "NO RELIABLE MATCH" when above threshold
- CSV export of calibration samples and colour recognition history

### 5.3 India Spice Intelligence (india)
- Select Indian State / Union Territory (28 States + 8 UTs)
- Select spice: Turmeric Powder, Chilli Powder, Coriander Powder, Cumin Powder, Black Pepper
- Click SCAN SAMPLE: normalizes live TCS3200 counts against active baseline, compares normalized channel proportions against the selected CSV reference's 8-bit RGB proportions
- Two-slice Optical Match Score Pie Chart (out of 100%) with tiered levels:
  - L1 High 85–100%, L2 Moderate 65–84.9%, L3 Low 40–64.9%, L4 Divergent 0–39.9%
- Side-by-side Live vs Reference colour swatches, FRESH SCAN vs STORED SCAN status
- Stale-scan guard: readings older than 45s (configurable) or already-consumed are flagged STALE
- Outside-baseline-tolerance warnings (±5%) and sensor saturation / dark-floor limits → INCONCLUSIVE
- Explicitly NOT ML confidence, NOT adulteration detection, NOT lab colorimetry (`NOT_LAB_VALIDATED`)

---

## 6. Datasets

| Dataset | Records | Purpose | Notes |
|---|---|---|---|
| `dataset/safe.csv` | 100 | Baseline safe turmeric TCS3200 readings | Genuine hardware readings |
| `dataset/adulterated_demo.csv` | 98 | Demo second class for ML pipeline verification | NOT chemically verified adulteration |
| `dataset/regional/india_states_spice_rgb.csv` | 180 | 36 Indian States/UTs × 5 spices (30 Regional/GI + 150 Generic) | 8-bit sRGB references; imported into SQLite `india_spice_references` |
| `dataset/real/` | template | Controlled future sample collection (`Sample_ID,Red,Green,Blue,Label`) | Run via `python.data_collector` |
| `data_external/mendeley_colourimeter` | 350 samples × 5 modalities | HunterLab Lab, spectral reflectance 360–780, FTIR-ATR, image RGB, EfficientNetB0 features | CC BY 4.0 (DOI 10.17632/cb5kbt7bgv.2); complete |
| `data_external/mendeley_multispectral` | 296 JPGs (partial) | Multispectral images of adulterated turmeric powder | CC0 1.0 (DOI 10.17632/b7cwddkcjm.3); download incomplete (1,268 expected) |
| `data_external/dataful_district` | 0 | District-wise turmeric area/production/yield | Login/subscription blocked |
| `data_external/dataful_state` | 0 | State-wise turmeric area/production | Login/subscription blocked |

All external research datasets are reference-only, never treated as TCS3200 equivalents, and never feed the ML engine.

---

## 7. Python Modules (Key APIs)

- `python/config.py` — `load_config()` → `SpectraSafeConfig` (EMQX host/port/creds, topics, DB/model paths, Flask host/port, RGB bounds 1–500000, stale threshold 30s)
- `python/utils.py` — `parse_scan_payload()`, `validate_rgb_values()`, `validate_identifier()`, `SecretRedactingFilter`, `utc_now_iso()`, constants (`EXPERIMENTAL_DISCLAIMER`, `OOD_PREDICTION_LABEL`)
- `python/ml_engine.py` — `SpectraSafeMLEngine.predict(red, green, blue, scan_id)` → structured result with prediction, confidence (None for demo mode), validation_status, in_distribution, nearest_distance, max_abs_z, ood_reasons
- `python/mqtt_receiver.py` — `SpectraSafeMQTTReceiver.start()`, `--simulate` local test mode, `--publish-test` cloud test publish, `run_local_simulation()`
- `python/database.py` — `SpectraSafeDatabase` (thread-safe SQLite, WAL mode, parameterized queries, `UNIQUE(scan_id)`, health check, statistics, CSV export, component statuses, baseline config, spice references)
- `python/colour_calibration.py` — `normalize_with_baseline()`, `recognize_colour_with_baseline()`, `build_session_calibration()`, `delta_e_2000()`, `xyz_to_lab()`, `infer_relative_colour_family()`
- `python/india_spice.py` — `evaluate_spice_scan()`, `inspect_spice_selection()`, `get_spice_options()`, `load_spice_rgb_dataset()` (180 records, dynamic counts)
- `python/regional_intelligence.py` — `list_states()`, `list_districts()`, `query_production()`, `agriculture_summary()` (honest-availability while Dataful sources unimported)
- `python/optical_research.py` — `processed_counts()`, `get_dataset_stats()`, `get_levels()`, `get_samples()`, `get_images()`, `multispectral_status()`, `compatibility_matrix()`
- `python/external_sources.py` — `load_sources()` (source registry manifests)
- `train_knn.py` — CLI: `--data <csv>`, `--predict R G B`, `--k N`, `--no-interactive`
- `analyze_dataset.py` — exploratory dataset plotter
- `collect_dataset_template.py` — dataset collector launcher
- `python/run_system.py` — unified launcher for MQTT receiver + Flask dashboard
- `python/data_collector.py` — controlled CSV data collection

---

## 8. Tests (`tests/`)

Automated pytest suite covering:
- `test_api_and_dashboard.py` — Flask API endpoints & dashboard
- `test_colour_calibration.py` — colour calibration & CIE recognition
- `test_data_collector.py` — dataset collector
- `test_database.py` — SQLite persistence
- `test_india_dashboard.py` — India spice RGB import validation, dynamic counts (180 records, 36 state/UTs, 28 states, 8 UTs, 5 spices, 30 Regional/GI, 150 Generic), exact state/spice lookups (e.g. Maharashtra+Turmeric = Sangli/Waigaon GI #E0A322), stale-scan guards, INCONCLUSIVE limits
- `test_ingest_mendeley_multispectral.py` — multispectral ingestion
- `test_ml_engine.py` — ML inference & OOD behavior
- `test_mqtt_receiver.py` — MQTT receiver logic
- `test_regional_api.py` — regional agriculture API
- `test_validation_and_parsing.py` — payload validation & parsing

Run: `.venv\Scripts\python.exe -m pytest -v`

---

## 9. Installation & Running (Windows PowerShell)

```powershell
cd D:\SpectraSafe
python -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` with real `EMQX_PASSWORD`, and configure `firmware/config.h` from `firmware/config.example.h` for Arduino IDE.

**Start backend:**
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.run_system
```
Or double-click `Start_SpectraSafe.bat`. Separate terminals: `python.mqtt_receiver` + `python.app`.

**Open dashboard:** `http://127.0.0.1:5000`

**Simulated scan (no hardware):** `.venv\Scripts\python.exe -m python.mqtt_receiver --simulate`

**Retrain model:** `.venv\Scripts\python.exe train_knn.py`

---

## 10. Failure Handling & Security

- Sensor timeout: `readColor()` returns `-1` if <8 of 10 `pulseIn` samples succeed; scan aborts, LCD shows "Sensor Error"
- Wi-Fi / MQTT disconnect: non-blocking `millis()` retries (10s Wi-Fi, 5s MQTT); EMQX LWT retained `OFFLINE`; Python uses `reconnect_delay_set(min=2, max=60)`
- Malformed JSON / out-of-range values: caught, logged, receiver continues
- Duplicate scan_id: blocked at Python level and `UNIQUE(scan_id)` schema constraint; reboot collision disambiguated with `_r<timestamp>` suffix
- Missing ML model: raw scan stored with `PREDICTION_UNAVAILABLE`, error result published (no fabricated predictions)
- OOD readings: explicitly flagged rather than forced into Safe/Adulterated
- TLS: CA verification on both ends; credentials never in SQLite or Flask JSON responses; log redaction filter

---

## 11. Key Files Summary

| File | Purpose |
|---|---|
| `firmware/spectrasafe_mqtt.ino` | ESP32 TCS3200 + TLS MQTT firmware |
| `firmware/config.example.h` | Firmware credentials template |
| `python/app.py` | Flask REST API + dashboard server factory |
| `python/mqtt_receiver.py` | EMQX TLS MQTT receiver + ML bridge |
| `python/ml_engine.py` | KNN inference + OOD safeguards |
| `python/database.py` | Thread-safe SQLite repository |
| `python/utils.py` | Logging, validation, secret redaction |
| `python/config.py` | Environment configuration |
| `python/colour_calibration.py` | Baseline normalization, CIE CCM, CIEDE2000 |
| `python/india_spice.py` | India spice chromaticity comparison |
| `python/regional_intelligence.py` | Read-only agriculture statistics |
| `python/optical_research.py` | Read-only external optical research data |
| `train_knn.py` | KNN training pipeline |
| `dashboard/templates/index.html` | Single-page dashboard (3 views) |
| `dashboard/static/js/dashboard.js` | Dashboard frontend (polling, charts, India UI) |
| `dashboard/static/css/styles.css` | Dashboard styling |
| `models/spectrasafe_knn.joblib` | Trained model artifact |
| `models/model_metadata.json` | Model metadata |
| `database/spectrasafe.db` | SQLite database |
| `certificates/emqxsl-ca.crt` | DigiCert Global Root G2 CA |
| `dataset/safe.csv` | Baseline safe readings |
| `dataset/adulterated_demo.csv` | Demo class readings |
| `dataset/regional/india_states_spice_rgb.csv` | 180 India spice RGB references |
| `tests/` | pytest suite |
| `Start_SpectraSafe.bat` | Windows launcher |
| `docs/SYSTEM_ARCHITECTURE.md` | System architecture |
| `docs/MQTT_CONFIGURATION.md` | MQTT topic schemas & security |
| `docs/ML_VALIDATION.md` | ML validation documentation |
| `docs/HARDWARE_WIRING.md` | Hardware wiring details |
| `docs/DEPLOYMENT_GUIDE.md` | Deployment guide |
| `docs/CLEANUP_MANIFEST.md` | Cleanup manifest |
| `docs/EXTERNAL_DATA_COMPATIBILITY.md` | External data compatibility |
| `docs/INDIA_TURMERIC_INTELLIGENCE.md` | External source records & ingestion |
| `docs/SpectraSafe_Project_Summary.pdf` | Previously generated project summary PDF |

---

## 12. Scientific Disclaimer

> Experimental screening only — not laboratory validated.
> Demo datasets and regional RGB tables are experimental optical screening tools, not food safety certification or CIE laboratory colorimetry (`NOT_LAB_VALIDATED`).
> The KNN model on demo data reflects pipeline separation only — do not claim laboratory-validated detection accuracy.
> Approximate Reference Similarity in India Spice Intelligence measures normalized channel-proportion proximity only — NOT ML confidence, NOT adulteration detection, NOT lab CIE colorimetry.

---

*Summary generated from analysis of the `D:\SpectraSafe` repository (branch `main`). This Markdown document can be exported to PDF from any Markdown editor or browser print dialog.*
