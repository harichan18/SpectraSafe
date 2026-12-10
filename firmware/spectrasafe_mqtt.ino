/*
 * SpectraSafe - ESP32 Dev Module Optical Screening Firmware
 * =========================================================
 * Hardware:
 *   - TCS3200 Color Sensor: S0=25, S1=26, S2=27, S3=14, OUT=34, OE=GND
 *   - Push Button         : GPIO 32 (INPUT_PULLUP -> GND)
 *   - 16x2 I2C LCD        : SDA=21, SCL=22, I2C Address=0x27
 *
 * Security:
 *   - Wi-Fi and EMQX credentials are loaded from local `config.h` (gitignored).
 *   - TLS verification uses the DigiCert Global Root G2 CA from `certificates/emqxsl-ca.crt`.
 *   - `setInsecure()` is NEVER used.
 *
 * MQTT QoS Note (PubSubClient v2.8):
 *   - PubSubClient supports QoS 1 for `subscribe()` and Last Will & Testament (`connect()`).
 *   - PubSubClient `publish()` only supports QoS 0 (library limitation).
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <Preferences.h>
#include <math.h>

// Local private credentials header (copy `config.example.h` -> `config.h`)
#include "config.h"

// ==========================================
// 1. EMQX ROOT CA CERTIFICATE (DigiCert Global Root G2)
//    Exact contents of certificates/emqxsl-ca.crt
// ==========================================
const char* ROOT_CA = R"EOF(
-----BEGIN CERTIFICATE-----
MIIDjjCCAnagAwIBAgIQAzrx5qcRqaC7KGSxHQn65TANBgkqhkiG9w0BAQsFADBh
MQswCQYDVQQGEwJVUzEVMBMGA1UEChMMRGlnaUNlcnQgSW5jMRkwFwYDVQQLExB3
d3cuZGlnaWNlcnQuY29tMSAwHgYDVQQDExdEaWdpQ2VydCBHbG9iYWwgUm9vdCBH
MjAeFw0xMzA4MDExMjAwMDBaFw0zODAxMTUxMjAwMDBaMGExCzAJBgNVBAYTAlVT
MRUwEwYDVQQKEwxEaWdpQ2VydCBJbmMxGTAXBgNVBAsTEHd3dy5kaWdpY2VydC5j
b20xIDAeBgNVBAMTF0RpZ2lDZXJ0IEdsb2JhbCBSb290IEcyMIIBIjANBgkqhkiG
9w0BAQEFAAOCAQ8AMIIBCgKCAQEAuzfNNNx7a8myaJCtSnX/RrohCgiN9RlUyfuI
2/Ou8jqJkTx65qsGGmvPrC3oXgkkRLpimn7Wo6h+4FR1IAWsULecYxpsMNzaHxmx
1x7e/dfgy5SDN67sH0NO3Xss0r0upS/kqbitOtSZpLYl6ZtrAGCSYP9PIUkY92eQ
q2EGnI/yuum06ZIya7XzV+hdG82MHauVBJVJ8zUtluNJbd134/tJS7SsVQepj5Wz
tCO7TG1F8PapspUwtP1MVYwnSlcUfIKdzXOS0xZKBgyMUNGPHgm+F6HmIcr9g+UQ
vIOlCsRnKPZzFBQ9RnbDhxSJITRNrw9FDKZJobq7nMWxM4MphQIDAQABo0IwQDAP
BgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBhjAdBgNVHQ4EFgQUTiJUIBiV
5uNu5g/6+rkS7QYXjzkwDQYJKoZIhvcNAQELBQADggEBAGBnKJRvDkhj6zHd6mcY
1Yl9PMWLSn/pvtsrF9+wX3N3KjITOYFnQoQj8kVnNeyIv/iPsGEMNKSuIEyExtv4
NeF22d+mQrvHRAiGfzZ0JFrabA0UWTW98kndth/Jsw1HKj2ZL7tcu7XUIOGZX1NG
Fdtom/DzMNU+MeKNhJ7jitralj41E6Vf8PlwUHBHQRFXGU7Aj64GxJUTFy8bJZ91
8rGOmaFvE7FBcf6IKshPECBV1/MUReXgRPTqh5Uykw7+U0b6LJ3/iyK5S9kJRaTe
pLiaWN0bfVKfjllDiIGknibVb63dDcY3fe0Dkhvld1927jyNxF1WW6LZZm6zNTfl
MrY=
-----END CERTIFICATE-----
)EOF";

// ==========================================
// 2. HARDWARE PINS (PRESERVED WIRING)
// ==========================================
#define S0 25
#define S1 26
#define S2 27
#define S3 14
#define SENSOR_OUT 34
#define BUTTON_PIN 32

LiquidCrystal_I2C lcd(0x27, 16, 2);

// ==========================================
// 3. NETWORK & MQTT CLIENTS
// ==========================================
WiFiClientSecure secureClient;
PubSubClient mqtt(secureClient);
Preferences prefs;

// ==========================================
// 4. STATE & TIMERS
// ==========================================
unsigned long lastWiFiAttempt = 0;
unsigned long lastMQTTAttempt = 0;
unsigned long resultBannerUntil = 0;

const unsigned long WIFI_RETRY_INTERVAL = 10000UL;
const unsigned long MQTT_RETRY_INTERVAL = 5000UL;
const unsigned long RESULT_BANNER_DURATION = 4000UL;

bool previousButtonState = HIGH;
int lastDisplayedState = -1;  // 0=WiFi Offline, 1=MQTT Offline, 2=Online

uint32_t bootCounter = 1;
uint32_t scanCounter = 0;
uint16_t chipTag = 0;

// ==========================================
// 5. LCD HELPER UTILITIES
// ==========================================
void showLcdLines(const String& line0, const String& line1) {
  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print(line0.substring(0, 16));
  lcd.setCursor(0, 1);
  lcd.print(line1.substring(0, 16));
}

void updateIdleDisplay(bool forceRefresh = false) {
  if (!forceRefresh && resultBannerUntil > 0 && millis() < resultBannerUntil) {
    return;
  }
  resultBannerUntil = 0;

  int currentState = 0;
  if (WiFi.status() == WL_CONNECTED) {
    currentState = mqtt.connected() ? 2 : 1;
  }

  if (!forceRefresh && currentState == lastDisplayedState) {
    return;
  }
  lastDisplayedState = currentState;

  if (currentState == 2) {
    showLcdLines("Ready to Scan", "Cloud: Online");
  } else if (currentState == 1) {
    showLcdLines("Ready to Scan", "Cloud: Offline");
  } else {
    showLcdLines("WiFi Offline", "Reconnecting...");
  }
}

// Lightweight JSON string value extraction without extra library dependency
String extractJsonString(const String& json, const char* key) {
  String pattern = String("\"") + key + "\"";
  int keyPos = json.indexOf(pattern);
  if (keyPos < 0) return "";
  int colonPos = json.indexOf(':', keyPos + pattern.length());
  if (colonPos < 0) return "";

  int idx = colonPos + 1;
  while (idx < static_cast<int>(json.length()) &&
         (json[idx] == ' ' || json[idx] == '\t' || json[idx] == '\n' || json[idx] == '\r')) {
    idx++;
  }
  if (idx >= static_cast<int>(json.length()) || json[idx] != '"') {
    return "";  // Value is null, numeric, boolean, or object rather than a string
  }

  int startQuote = idx;
  int endQuote = json.indexOf('"', startQuote + 1);
  if (endQuote <= startQuote) return "";

  return json.substring(startQuote + 1, endQuote);
}

// ==========================================
// 6. MQTT CALLBACK (SUBSCRIPTION HANDLER)
// ==========================================
void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  String message;
  message.reserve(length + 1);
  for (unsigned int i = 0; i < length; i++) {
    message += static_cast<char>(payload[i]);
  }

  Serial.println();
  Serial.print("MQTT Message [");
  Serial.print(topic);
  Serial.println("]:");
  Serial.println(message);

  if (String(topic) == RESULT_TOPIC) {
    String rxDevice = extractJsonString(message, "device");
    if (rxDevice.length() > 0 && rxDevice != DEVICE_ID) {
      return;  // Ignore results intended for another device
    }

    String rxScanId = extractJsonString(message, "scan_id");
    String rxLabel = extractJsonString(message, "predicted_label");
    String rxPrediction = extractJsonString(message, "prediction");
    String rxStatus = extractJsonString(message, "status");

    String topLine = rxScanId.length() > 0 ? rxScanId : "Scan Result";
    String bottomLine = "Exp: Unvalidated";

    if (rxStatus == "OUT_OF_RANGE" || rxPrediction.indexOf("OUT OF TRAINING RANGE") >= 0) {
      bottomLine = "OUT OF RANGE!";
    } else if (rxStatus == "ML_ERROR" || rxPrediction == "PREDICTION_UNAVAILABLE") {
      bottomLine = "ML Unavailable";
    } else if (rxLabel.length() > 0) {
      bottomLine = "Exp:" + rxLabel + " (NoLab)";
    }

    showLcdLines(topLine, bottomLine);
    resultBannerUntil = millis() + RESULT_BANNER_DURATION;
    lastDisplayedState = -1;
  }
}

// ==========================================
// 7. WIFI CONNECTION
// ==========================================
void connectWiFi() {
  Serial.println();
  Serial.print("Connecting to WiFi SSID: ");
  Serial.println(WIFI_SSID);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  showLcdLines("SPECTRASAFE", "Connecting WiFi");

  unsigned long startTime = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startTime < 20000UL) {
    delay(500);
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println();
    Serial.println("WiFi Connected!");
    Serial.print("IP Address: ");
    Serial.println(WiFi.localIP());
    showLcdLines("WiFi Connected", WiFi.localIP().toString());
    delay(1000);
  } else {
    Serial.println();
    Serial.println("WiFi connection failed (will retry in loop)");
    showLcdLines("WiFi Failed", "Retrying...");
    delay(1000);
  }
  lastDisplayedState = -1;
}

// ==========================================
// 8. MQTT CONNECTION
// ==========================================
void connectMQTT() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) {
    return;
  }

  Serial.println("Connecting to EMQX Cloud over TLS...");
  showLcdLines("EMQX Cloud", "MQTT Connecting");

  // Last Will & Testament at QoS 1, retained
  bool connected = mqtt.connect(
    MQTT_CLIENT_ID,
    MQTT_USERNAME,
    MQTT_PASSWORD,
    STATUS_TOPIC,
    1,
    true,
    "OFFLINE"
  );

  if (connected) {
    Serial.println("EMQX Connected!");

    // Publish retained device status (PubSubClient publish uses QoS 0)
    mqtt.publish(STATUS_TOPIC, "ONLINE", true);

    // Subscribe to cloud ML results using QoS 1
    if (mqtt.subscribe(RESULT_TOPIC, 1)) {
      Serial.print("Subscribed (QoS 1) to ");
      Serial.println(RESULT_TOPIC);
    } else {
      Serial.println("Warning: Failed to subscribe to result topic");
    }

    showLcdLines("Cloud Connected", "TLS Verified");
    delay(1000);
  } else {
    Serial.print("MQTT Failed. State: ");
    Serial.println(mqtt.state());
    showLcdLines("MQTT Failed", "State: " + String(mqtt.state()));
    delay(1000);
  }
  lastDisplayedState = -1;
}

// ==========================================
// 9. SENSOR & IDENTIFIER INITIALIZATION
// ==========================================
void initializeSensor() {
  pinMode(S0, OUTPUT);
  pinMode(S1, OUTPUT);
  pinMode(S2, OUTPUT);
  pinMode(S3, OUTPUT);
  pinMode(SENSOR_OUT, INPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);

  // Preserved TCS3200 20% frequency scaling
  digitalWrite(S0, HIGH);
  digitalWrite(S1, LOW);

  Serial.println("TCS3200 Initialized (20% scaling: S0=HIGH, S1=LOW)");
}

void initializeUniqueScanCounter() {
  chipTag = static_cast<uint16_t>(ESP.getEfuseMac() & 0xFFFF);
  if (prefs.begin("spectrasafe", false)) {
    bootCounter = prefs.getUInt("boot_id", 0) + 1;
    prefs.putUInt("boot_id", bootCounter);
    prefs.end();
  } else {
    bootCounter = static_cast<uint32_t>(esp_random() & 0xFFFF);
  }
  Serial.print("Boot Counter for Unique Scan IDs: ");
  Serial.println(bootCounter);
}

// ==========================================
// 10. TCS3200 READ COLOR (PRESERVED LOGIC)
// ==========================================
float readColor(bool s2, bool s3) {
  digitalWrite(S2, s2);
  digitalWrite(S3, s3);

  delay(100);

  float totalFrequency = 0;
  int validReadings = 0;

  for (int i = 0; i < 10; i++) {
    unsigned long pulseWidth = pulseIn(SENSOR_OUT, LOW, 100000UL);

    if (pulseWidth > 0) {
      float frequency = 1000000.0 / pulseWidth;
      totalFrequency += frequency;
      validReadings++;
    }

    delay(5);
  }

  // Reject incomplete sensor readings
  if (validReadings < 8) {
    return -1;
  }

  return totalFrequency / validReadings;
}

// ==========================================
// 11. RGB SCAN & MQTT PUBLISH
// ==========================================
void performScan() {
  Serial.println();
  Serial.println("Starting SpectraSafe Scan...");
  showLcdLines("SPECTRASAFE", "Scanning Sample");

  // Filter selections preserved: RED(L,L), GREEN(H,H), BLUE(L,H)
  float red = readColor(LOW, LOW);
  float green = readColor(HIGH, HIGH);
  float blue = readColor(LOW, HIGH);

  if (!isfinite(red) || !isfinite(green) || !isfinite(blue) ||
      red <= 0 || green <= 0 || blue <= 0) {
    Serial.println("Invalid sensor readings (check TCS3200 wiring/OE/OUT)!");
    showLcdLines("Sensor Error", "Check Sensor");
    delay(2000);
    lastDisplayedState = -1;
    updateIdleDisplay(true);
    return;
  }

  int R = static_cast<int>(round(red));
  int G = static_cast<int>(round(green));
  int B = static_cast<int>(round(blue));

  if (R <= 0 || G <= 0 || B <= 0 || R > 500000 || G > 500000 || B > 500000) {
    Serial.println("Sensor values out of physical plausibility bounds!");
    showLcdLines("Sensor Range Err", "Retry Scan");
    delay(2000);
    lastDisplayedState = -1;
    updateIdleDisplay(true);
    return;
  }

  Serial.println("========== RGB SCAN ==========");
  Serial.print("Red: ");
  Serial.println(R);
  Serial.print("Green: ");
  Serial.println(G);
  Serial.print("Blue: ");
  Serial.println(B);
  Serial.println("==============================");

  String row0 = "R:" + String(R) + " G:" + String(G);
  String row1 = "B:" + String(B);

  scanCounter++;
  char scanID[32];
  snprintf(
    scanID,
    sizeof(scanID),
    "scan_%04x_b%lu_%lu",
    chipTag,
    static_cast<unsigned long>(bootCounter),
    static_cast<unsigned long>(scanCounter)
  );

  char payload[256];
  snprintf(
    payload,
    sizeof(payload),
    "{\"device\":\"%s\","
    "\"scan_id\":\"%s\","
    "\"red\":%d,"
    "\"green\":%d,"
    "\"blue\":%d,"
    "\"timestamp_ms\":%lu}",
    DEVICE_ID,
    scanID,
    R,
    G,
    B,
    millis()
  );

  if (mqtt.connected()) {
    // PubSubClient publishes at QoS 0 (broker subscription & LWT use QoS 1)
    bool published = mqtt.publish(RGB_TOPIC, payload, false);

    if (published) {
      Serial.println("MQTT Publish Successful!");
      Serial.println(payload);
      showLcdLines(row0, row1 + " SENT");
    } else {
      Serial.println("MQTT Publish Failed");
      showLcdLines(row0, row1 + " FAIL");
    }
  } else {
    Serial.println("MQTT Offline - Scan not published");
    showLcdLines(row0, row1 + " OFF");
  }

  delay(2500);
  lastDisplayedState = -1;
  updateIdleDisplay(true);
}

// ==========================================
// 12. SETUP
// ==========================================
void setup() {
  Serial.begin(115200);
  Wire.begin(21, 22);

  lcd.init();
  lcd.backlight();
  showLcdLines("SPECTRASAFE", "Initializing...");

  initializeSensor();
  initializeUniqueScanCounter();

  // Enforce strict TLS CA verification (never use setInsecure())
  secureClient.setCACert(ROOT_CA);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setKeepAlive(60);
  mqtt.setSocketTimeout(15);
  mqtt.setBufferSize(768);

  delay(1200);

  connectWiFi();
  if (WiFi.status() == WL_CONNECTED) {
    connectMQTT();
  }

  updateIdleDisplay(true);

  Serial.println();
  Serial.println("SPECTRASAFE READY");
  Serial.println("Press push button on GPIO 32 to scan");
}

// ==========================================
// 13. MAIN LOOP
// ==========================================
void loop() {
  // Non-blocking Wi-Fi reconnection
  if (WiFi.status() != WL_CONNECTED) {
    if (millis() - lastWiFiAttempt > WIFI_RETRY_INTERVAL) {
      lastWiFiAttempt = millis();
      Serial.println("Reconnecting WiFi...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
  }

  // Non-blocking MQTT reconnection
  if (WiFi.status() == WL_CONNECTED && !mqtt.connected()) {
    if (millis() - lastMQTTAttempt > MQTT_RETRY_INTERVAL) {
      lastMQTTAttempt = millis();
      connectMQTT();
    }
  }

  if (mqtt.connected()) {
    mqtt.loop();
  }

  updateIdleDisplay(false);

  // Push-button edge detection with 40 ms debounce
  bool currentButtonState = digitalRead(BUTTON_PIN);
  if (previousButtonState == HIGH && currentButtonState == LOW) {
    delay(40);
    if (digitalRead(BUTTON_PIN) == LOW) {
      performScan();
    }
  }
  previousButtonState = currentButtonState;

  delay(10);
}
