# SpectraSafe — Deployment & Operations Guide

## 1. Prerequisites

- **Hardware**: Wired ESP32 Dev Module + TCS3200 + 16×2 I2C LCD (`0x27`) + Push Button (GPIO 32).
- **Arduino IDE**: Arduino IDE 2.x (or 1.8.19+) with **ESP32 Board Package** installed (`esp32` by Espressif Systems).
- **Arduino Libraries**:
  - `PubSubClient` (Nick O'Leary, v2.8+)
  - `LiquidCrystal_I2C` (Frank de Brabander / Marco Schwartz compatible `init()` API)
  - Built-in ESP32 core libraries: `WiFi`, `WiFiClientSecure`, `Wire`, `Preferences`
- **Python**: Python 3.10+ on Windows.
- **Cloud Broker**: Existing EMQX Cloud deployment at `jf115857.ala.asia-southeast1.emqxsl.com:8883` with CA file `certificates/emqxsl-ca.crt`.

---

## 2. Step 1 — Configure & Upload ESP32 Firmware (Manual Arduino IDE)

> **Note**: Firmware upload must be performed manually by the user via Arduino IDE.

1. Open `firmware/` in File Explorer (`D:\SpectraSafe\firmware\`).
2. Copy `firmware/config.example.h` to `firmware/config.h` in the same `firmware/` folder (or inside your Arduino sketch folder alongside `spectrasafe_mqtt.ino`).
3. Edit `firmware/config.h` with your real Wi-Fi SSID/password and EMQX password (`MQTT_PASSWORD`). **Never commit `config.h`.**
4. Open `firmware/spectrasafe_mqtt.ino` in **Arduino IDE**.
   *(If Arduino IDE asks to place `spectrasafe_mqtt.ino` inside a folder named `spectrasafe_mqtt`, click OK and ensure `config.h` is in that same folder.)*
5. Select **Tools -> Board -> ESP32 Arduino -> ESP32 Dev Module**.
6. Configure recommended board settings:
   - **Upload Speed**: `115200` (or `921600` if stable on your USB-UART bridge)
   - **CPU Frequency**: `240MHz (WiFi/BT)`
   - **Flash Frequency**: `80MHz`
   - **Flash Mode**: `QIO`
   - **Flash Size**: `4MB (32Mb)`
   - **Partition Scheme**: `Default 4MB with spiffs (1.2MB APP/1.5MB SPIFFS)`
   - **Port**: Select your ESP32 COM port under **Tools -> Port**.
7. Click **Verify** (checkmark) to confirm compilation succeeds cleanly.
8. Click **Upload** (arrow). If the ESP32 does not enter boot mode automatically, hold the **BOOT** button while "Connecting..." appears.
9. Open **Serial Monitor** at **`115200` baud** to confirm:
   - `TCS3200 Initialized`
   - `WiFi Connected!`
   - `EMQX Connected!`
   - `Subscribed to spectrasafe/scan/result`
   - `SPECTRASAFE READY`

---

## 3. Step 2 — Set Up Python Environment (Windows PowerShell)

```powershell
cd D:\SpectraSafe
python -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and replace `EMQX_PASSWORD=CHANGE_ME` with your actual EMQX password.

---

## 4. Step 3 — Train & Verify the KNN Model

```powershell
.venv\Scripts\python.exe train_knn.py
```

This generates:
- `models/spectrasafe_knn.joblib`
- `models/model_metadata.json`
- `confusion_matrix.png` and `results/confusion_matrix.png`

---

## 5. Step 4 — Run the Live System (Cross-Network Operation)

You may connect the ESP32 to Hotspot/Router A and your laptop to Wi-Fi/Router B.

### Option A: Run in Two Terminals (Recommended for Monitoring Logs)

**Terminal 1 — Cloud MQTT Receiver + ML Bridge:**
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.mqtt_receiver
```

**Terminal 2 — Live Monitoring Dashboard:**
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.app
```

### Option B: Unified Single-Command Launcher
```powershell
cd D:\SpectraSafe
.venv\Scripts\python.exe -m python.run_system
```

Open your browser to **`http://127.0.0.1:5000`**.

---

## 6. Step 5 — Verify Without Physical Hardware (Simulation Mode)

To verify the receiver, ML engine, SQLite database, and dashboard end-to-end without powering the ESP32:

```powershell
# Local pipeline simulation (injects test payloads without requiring live broker connection)
.venv\Scripts\python.exe -m python.mqtt_receiver --simulate

# Run automated unit & integration test suite
.venv\Scripts\python.exe -m pytest -v
```

*(Note: Simulation and mocked tests validate software behavior only; physical ESP32 + TCS3200 + live EMQX round-trip validation requires manual hardware testing.)*

---

## 7. Production Security Checklist

- [ ] `.env` exists locally and is listed in `.gitignore`.
- [ ] `firmware/config.h` exists locally and is listed in `.gitignore`.
- [ ] `certificates/emqxsl-ca.crt` is present and unchanged.
- [ ] TLS verification is enabled (`setCACert` on ESP32, `CERT_REQUIRED` in Python).
- [ ] Dashboard disclaimer `"Experimental screening only — not laboratory validated."` is visible.
