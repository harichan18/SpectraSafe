# SpectraSafe — Hardware Wiring & Pin Configuration

## 1. Bill of Materials

- **Microcontroller**: ESP32 Dev Module (30-pin or 38-pin DevKit V1)
- **Color Sensor**: TCS3200 Programmable Color Light-to-Frequency Converter Module
- **Display**: 16×2 Character LCD with PCF8574 I2C Backpack (Address `0x27`)
- **Trigger**: Momentary tactile push button
- **Enclosure**: Light-tight matte-black optical chamber (recommended for consistent readings)

---

## 2. Complete Wiring Table

### 2.1 TCS3200 Color Sensor -> ESP32 Dev Module

| TCS3200 Pin | ESP32 GPIO | Function |
|---|---|---|
| `S0` | `GPIO 25` | Frequency scaling bit 0 (`HIGH`) |
| `S1` | `GPIO 26` | Frequency scaling bit 1 (`LOW`) -> 20% scaling |
| `S2` | `GPIO 27` | Photodiode color filter select bit 0 |
| `S3` | `GPIO 14` | Photodiode color filter select bit 1 |
| `OUT` | `GPIO 34` | Square-wave frequency output (input-only GPIO) |
| `VCC` | Module-rated supply (`3.3V` or `5V` per module regulator) | Sensor + LED power |
| `GND` | `GND` | Common ground |
| `OE` | `GND` | Output Enable (active LOW) |

> **Important**: `GPIO 34` on the ESP32 is input-only and has no internal pull-up/pull-down resistors, which is ideal for reading the TCS3200 active push-pull `OUT` signal. Verify your specific TCS3200 breakout board's voltage rating before connecting `VCC` (most GY-31 modules accept 3.3V–5V; if powered at 5V, confirm `OUT` voltage compatibility with ESP32 3.3V GPIO).

### 2.2 Push Button -> ESP32 Dev Module

| Push Button Terminal | ESP32 Connection | Notes |
|---|---|---|
| Terminal 1 | `GPIO 32` | Configured as `INPUT_PULLUP` in firmware |
| Terminal 2 | `GND` | Active LOW trigger with 40 ms debounce |

### 2.3 16×2 I2C LCD -> ESP32 Dev Module

| LCD I2C Pin | ESP32 Connection | Notes |
|---|---|---|
| `SDA` | `GPIO 21` | Default ESP32 I2C data (`Wire.begin(21, 22)`) |
| `SCL` | `GPIO 22` | Default ESP32 I2C clock |
| `GND` | `GND` | Common ground |
| `VCC` | Module-rated supply (`5V` / `VIN` typically required for backlight & contrast) | Verify contrast pot on PCF8574 backpack |

- **I2C Address**: `0x27`
- **Library**: `LiquidCrystal_I2C`
- **No OLED**: Only the 16×2 I2C LCD is supported in this hardware design.

---

## 3. TCS3200 Measurement Method (Preserved Baseline)

To guarantee compatibility with existing `dataset/safe.csv` and future sample collection, `firmware/spectrasafe_mqtt.ino` preserves the verified measurement logic:

- **Frequency Scaling**: `S0 = HIGH`, `S1 = LOW` (20% scaling)
- **Filter Truth Table**:
  - **Red**: `S2 = LOW`, `S3 = LOW`
  - **Green**: `S2 = HIGH`, `S3 = HIGH`
  - **Blue**: `S2 = LOW`, `S3 = HIGH`
- **Sampling Loop per Color Channel**:
  1. Set `S2`/`S3` and wait `100 ms` for filter settling.
  2. Capture 10 `pulseIn(SENSOR_OUT, LOW, 100000UL)` readings spaced by `5 ms`.
  3. Ignore timed-out reads (`pulseWidth == 0`); convert valid pulse widths via `1000000.0 / pulseWidth`.
  4. Require at least `8` valid readings out of `10`; otherwise return `-1` (`Sensor Error`).
  5. Average valid readings and `round()` to integer counts (`R`, `G`, `B`).

---

## 4. Physical Calibration & Troubleshooting Checklist

- **LCD shows blank blocks or no text**: Adjust the blue contrast potentiometer on the back of the I2C module; verify I2C address is `0x27` (`Wire.begin(21, 22)`).
- **`Sensor Error / Check Sensor` on LCD**: Verify `OE` is tied to `GND`, `OUT` is connected to `GPIO 34`, and `S0/S1/S2/S3` jumper wires are seated firmly.
- **Unstable RGB values**: Ensure the optical chamber blocks room light and allow 3–5 minutes warm-up before scanning.
