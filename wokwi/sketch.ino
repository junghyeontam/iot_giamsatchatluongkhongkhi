/*
 * AirGuard IoT - Wokwi Simulation Sketch (Firmware v1.2.0)
 * ========================================================
 * Tuong thich 100% logic voi firmware/esp32/ (MQ-2 + MQ-135 + DHT11 + OLED + Relay + Buzzer)
 *
 * Luu y mo phong tren Wokwi:
 *  1. Wokwi dung linh kien `wokwi-dht22` thay cho DHT11 vat ly -> su dung DHTesp::DHT22.
 *  2. Wokwi dung `wokwi-buzzer` (piezo thu dong) -> dung tone() phat am thanh coi that.
 *  3. Wokwi `wokwi-gas-sensor` xuat ADC 0..4095 (khong qua cau chia ap dien tro) ->
 *     mac dinh bat WOKWI_SCALE_ADC = 1 de keo thanh truot luot muot qua cac nguong
 *     NORMAL (<300) -> WARNING (300..399/499) -> DANGER (>=400/500).
 *  4. Ho tro go lenh truc tiep tren Serial Monitor (115200 baud) de gia lap Dashboard:
 *     `help`, `status`, `mode auto`, `mode manual`, `fan on`, `fan off`,
 *     `buzzer on`, `buzzer off`, `thresh mq135 300 400`, `thresh mq2 300 500`, `reset`
 */

#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <Preferences.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <DHTesp.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <time.h>

// ============================================================================
// 1. WOKWI SIMULATION OPTIONS & HARDWARE PIN MAPPING (matches include/config.h)
// ============================================================================
#define FW_VERSION              "1.2.0-wokwi"

// 1 = Remap Wokwi gas-sensor 12-bit ADC (0..4095) -> 0..800 for easy slider testing
// 0 = Use raw unmodified 12-bit ADC (0..4095)
#define WOKWI_SCALE_ADC         1

// Set to 1 to enable MQTT telemetry/cmd/config over Wi-Fi (Wokwi-GUEST)
#define ENABLE_MQTT             0
#define WIFI_SSID               "Wokwi-GUEST"
#define WIFI_PASS               ""
#define MQTT_HOST               "broker.hivemq.com"
#define MQTT_PORT               1883
#define MQTT_TOPIC_PREFIX       "airguard"
#define DEVICE_ID               "esp32-01"
#define DEVICE_TOKEN            "wokwi-demo-token"
#define MQTT_USER               ""
#define MQTT_PASS               ""

// GPIO Pin Mapping (100% identical to firmware/esp32/include/config.h)
#define PIN_MQ2                 34  // ADC1 - Flammable gas leak
#define PIN_MQ135               35  // ADC1 - General air quality & smoke
#define PIN_DHT                 4   // DHT11 (Wokwi: DHT22) DATA + 10k pull-up
#define PIN_RELAY_FAN           26  // Exhaust fan relay IN
#define PIN_BUZZER              27  // Alarm buzzer + red indicator LED
#define PIN_OLED_SDA            21  // I2C SDA
#define PIN_OLED_SCL            22  // I2C SCL

// Set to 1 if using active-LOW relay module (Wokwi default NPN relay is Active-HIGH)
#define RELAY_ACTIVE_LOW        0

// OLED SSD1306 (128x64 I2C)
#define OLED_WIDTH              128
#define OLED_HEIGHT             64
#define OLED_I2C_ADDR           0x3C

// Timing & Sensor Constants
#define SENSOR_POLL_INTERVAL_MS 1000UL
#define TELEMETRY_INTERVAL_MS   2000UL
#define SENSOR_SAMPLE_COUNT     10
#define DHT_MIN_INTERVAL_MS     2000UL
#define DHT_MAX_CONSEC_FAILS    5

// Default Thresholds (identical to include/config.h)
#define GAS_WARN                300
#define GAS_DANGER              400
#define MQ2_WARN                300
#define MQ2_DANGER              500
#define GAS_CLEAR_OFFSET        10
#define FAN_POST_PURGE_MS       5000UL

#define TEMP_WARN               35.0f
#define TEMP_DANGER             45.0f
#define TEMP_CLEAR_OFFSET       2.0f
#define HUM_WARN                85.0f
#define HUM_DANGER              95.0f
#define HUM_CLEAR_OFFSET        5.0f

#define WIFI_RETRY_MAX_MS       30000UL
#define MQTT_RETRY_MAX_MS       30000UL
#define WARMUP_MS               0UL
#define NTP_SERVER_1            "pool.ntp.org"
#define NTP_SERVER_2            "time.nist.gov"

// ============================================================================
// 2. DATA STRUCTURES
// ============================================================================
enum AirLevel {
    LEVEL_NORMAL = 0,
    LEVEL_WARNING = 1,
    LEVEL_DANGER = 2
};

struct DeviceConfig {
    String mode;
    bool fan;
    bool buzzer;
    int warn;
    int danger;
    int mq2Warn;
    int mq2Danger;
    float tempWarn;
    float tempDanger;
    float humWarn;
    float humDanger;
    int cfgVersion;
};

struct SensorReading {
    int gas;       // MQ-135 processed value
    int mq2;       // MQ-2 processed value
    int gasRaw;    // MQ-135 raw 12-bit ADC (diagnostic)
    int mq2Raw;    // MQ-2 raw 12-bit ADC (diagnostic)
    float temp;
    float hum;
    bool dhtValid;
};

struct ControlOutputs {
    AirLevel level;
    bool fanOn;
    bool buzzerOn;
};

// ============================================================================
// 3. GLOBAL STATE
// ============================================================================
static Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
static bool oledReady = false;

static DHTesp dht;
static unsigned long lastDhtReadMs = 0;
static float cachedTemp = 28.0f;
static float cachedHum = 62.0f;
static bool hasValidDht = false;
static int dhtConsecFails = 0;

static Preferences prefs;
static const char* NVS_NAMESPACE = "airguard";
static DeviceConfig deviceCfg;

static AirLevel levelMq135 = LEVEL_NORMAL;
static AirLevel levelMq2 = LEVEL_NORMAL;
static AirLevel levelTemp = LEVEL_NORMAL;
static AirLevel levelHum = LEVEL_NORMAL;
static AirLevel currentLevel = LEVEL_NORMAL;

static SensorReading lastReading = {0, 0, 0, 0, 28.0f, 62.0f, false};
static ControlOutputs lastOutputs = {LEVEL_NORMAL, false, false};

static bool fanPostPurgeActive = false;
static unsigned long fanSafeSinceMs = 0;
static bool prevGasTriggered = false;

static unsigned long bootMs = 0;
static unsigned long lastPollMs = 0;
static unsigned long lastTelemetryMs = 0;
static bool firstPublishDone = false;

static unsigned long nextWifiRetryMs = 0;
static unsigned long wifiBackoffMs = 1000;
static bool ntpConfigured = false;

static bool buzzerSirenHigh = false;
static unsigned long lastSirenToggleMs = 0;

#if ENABLE_MQTT
static WiFiClient wifiClient;
static PubSubClient mqtt(wifiClient);
static String topicTelemetry, topicStatus, topicCmd, topicAck, topicConfig, topicConfigAck;
static unsigned long nextMqttRetryMs = 0;
static unsigned long mqttBackoffMs = 1000;
#endif

static String serialLineBuf;

// ============================================================================
// 4. NVS CONFIG STORE (matches src/config_store.cpp)
// ============================================================================
static void configStoreBegin() {
    prefs.begin(NVS_NAMESPACE, false);
}

static DeviceConfig configStoreLoad() {
    DeviceConfig cfg;
    cfg.mode = prefs.getString("mode", "auto");
    if (cfg.mode != "auto" && cfg.mode != "manual") cfg.mode = "auto";
    cfg.fan = prefs.getBool("fan", false);
    cfg.buzzer = prefs.getBool("buzzer", false);
    cfg.warn = prefs.getInt("warn", GAS_WARN);
    cfg.danger = prefs.getInt("danger", GAS_DANGER);
    cfg.mq2Warn = prefs.getInt("mq2Warn", MQ2_WARN);
    cfg.mq2Danger = prefs.getInt("mq2Danger", MQ2_DANGER);
    cfg.tempWarn = prefs.getFloat("tempWarn", TEMP_WARN);
    cfg.tempDanger = prefs.getFloat("tempDanger", TEMP_DANGER);
    cfg.humWarn = prefs.getFloat("humWarn", HUM_WARN);
    cfg.humDanger = prefs.getFloat("humDanger", HUM_DANGER);
    cfg.cfgVersion = prefs.getInt("cfgVersion", 0);

    if (!(cfg.warn > 0 && cfg.warn < cfg.danger)) {
        cfg.warn = GAS_WARN;
        cfg.danger = GAS_DANGER;
    }
    if (!(cfg.mq2Warn > 0 && cfg.mq2Warn < cfg.mq2Danger)) {
        cfg.mq2Warn = MQ2_WARN;
        cfg.mq2Danger = MQ2_DANGER;
    }
    if (!(cfg.tempWarn > 0.0f && cfg.tempWarn < cfg.tempDanger && cfg.tempDanger <= 100.0f)) {
        cfg.tempWarn = TEMP_WARN;
        cfg.tempDanger = TEMP_DANGER;
    }
    if (!(cfg.humWarn > 0.0f && cfg.humWarn < cfg.humDanger && cfg.humDanger <= 100.0f)) {
        cfg.humWarn = HUM_WARN;
        cfg.humDanger = HUM_DANGER;
    }
    if (cfg.cfgVersion < 0) cfg.cfgVersion = 0;

    Serial.printf(
        "[NVS] Loaded: mode=%s fan=%d buzzer=%d mq135=%d/%d mq2=%d/%d temp=%.1f/%.1f hum=%.0f/%.0f v=%d\n",
        cfg.mode.c_str(), cfg.fan ? 1 : 0, cfg.buzzer ? 1 : 0,
        cfg.warn, cfg.danger, cfg.mq2Warn, cfg.mq2Danger,
        cfg.tempWarn, cfg.tempDanger, cfg.humWarn, cfg.humDanger, cfg.cfgVersion
    );
    return cfg;
}

static void configStoreSaveModeFan(const String& mode, bool fan, bool buzzer) {
    prefs.putString("mode", mode);
    prefs.putBool("fan", fan);
    prefs.putBool("buzzer", buzzer);
}

static void configStoreSaveThresholds(const DeviceConfig& cfg) {
    prefs.putInt("warn", cfg.warn);
    prefs.putInt("danger", cfg.danger);
    prefs.putInt("mq2Warn", cfg.mq2Warn);
    prefs.putInt("mq2Danger", cfg.mq2Danger);
    prefs.putFloat("tempWarn", cfg.tempWarn);
    prefs.putFloat("tempDanger", cfg.tempDanger);
    prefs.putFloat("humWarn", cfg.humWarn);
    prefs.putFloat("humDanger", cfg.humDanger);
    prefs.putInt("cfgVersion", cfg.cfgVersion);
}

// ============================================================================
// 5. SENSORS (matches src/sensors.cpp)
// ============================================================================
static void sortIntArray(int* arr, int len) {
    for (int i = 1; i < len; ++i) {
        int key = arr[i];
        int j = i - 1;
        while (j >= 0 && arr[j] > key) {
            arr[j + 1] = arr[j];
            --j;
        }
        arr[j + 1] = key;
    }
}

static void sensorsBegin() {
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_MQ135, ADC_11db);
    analogSetPinAttenuation(PIN_MQ2, ADC_11db);
    pinMode(PIN_MQ135, INPUT);
    pinMode(PIN_MQ2, INPUT);
    dht.setup(PIN_DHT, DHTesp::DHT22);
}

static int readMedianCompensated(uint8_t pin, float temp, float hum, bool dhtValid, int* rawOut) {
    int samples[SENSOR_SAMPLE_COUNT];
    analogRead(pin);
    for (int i = 0; i < SENSOR_SAMPLE_COUNT; ++i) {
        samples[i] = analogRead(pin);
        delay(2);
    }
    sortIntArray(samples, SENSOR_SAMPLE_COUNT);

    int medianRaw;
    if (SENSOR_SAMPLE_COUNT % 2 == 0) {
        int mid = SENSOR_SAMPLE_COUNT / 2;
        medianRaw = (samples[mid - 1] + samples[mid]) / 2;
    } else {
        medianRaw = samples[SENSOR_SAMPLE_COUNT / 2];
    }

    if (rawOut) *rawOut = medianRaw;

#if WOKWI_SCALE_ADC
    // Map Wokwi 12-bit ADC (0..4095) into AirGuard indoor scale (0..800)
    float baseVal = (static_cast<float>(medianRaw) * 800.0f) / 4095.0f;
#else
    float baseVal = static_cast<float>(medianRaw);
#endif

    float compensated = baseVal;
    if (dhtValid) {
        float factor = 1.0f + 0.005f * (temp - 20.0f) + 0.002f * (hum - 33.0f);
        if (factor < 0.7f) factor = 0.7f;
        if (factor > 1.3f) factor = 1.3f;
        compensated = baseVal / factor;
    }

    return compensated < 0.0f ? 0 : static_cast<int>(compensated + 0.5f);
}

static SensorReading sensorsRead() {
    SensorReading out;
    unsigned long now = millis();

    if (!hasValidDht || (now - lastDhtReadMs >= DHT_MIN_INTERVAL_MS)) {
        TempAndHumidity th = dht.getTempAndHumidity();
        lastDhtReadMs = now;
        if (!isnan(th.temperature) && !isnan(th.humidity) && th.humidity >= 0.0f && th.humidity <= 100.0f) {
            cachedTemp = th.temperature;
            cachedHum = th.humidity;
            hasValidDht = true;
            dhtConsecFails = 0;
        } else if (hasValidDht) {
            ++dhtConsecFails;
            if (dhtConsecFails >= DHT_MAX_CONSEC_FAILS) {
                hasValidDht = false;
            }
        }
    }

    out.temp = cachedTemp;
    out.hum = cachedHum;
    out.dhtValid = hasValidDht;
    out.gas = readMedianCompensated(PIN_MQ135, cachedTemp, cachedHum, hasValidDht, &out.gasRaw);
    out.mq2 = readMedianCompensated(PIN_MQ2, cachedTemp, cachedHum, hasValidDht, &out.mq2Raw);
    return out;
}

// ============================================================================
// 6. HYSTERESIS & ACTUATOR CONTROL (matches src/control.cpp)
// ============================================================================
static const char* levelToString(AirLevel level) {
    switch (level) {
        case LEVEL_WARNING: return "warning";
        case LEVEL_DANGER:  return "danger";
        default:            return "normal";
    }
}

static void writeRelay(bool on) {
#if RELAY_ACTIVE_LOW
    digitalWrite(PIN_RELAY_FAN, on ? LOW : HIGH);
#else
    digitalWrite(PIN_RELAY_FAN, on ? HIGH : LOW);
#endif
}

static void updateBuzzerOutput(bool on) {
    if (!on) {
        noTone(PIN_BUZZER);
        digitalWrite(PIN_BUZZER, LOW);
        buzzerSirenHigh = false;
        lastSirenToggleMs = 0;
        return;
    }
    // Dual-tone alarm for Wokwi passive piezo buzzer (also keeps parallel red ALARM LED lit)
    unsigned long now = millis();
    if (lastSirenToggleMs == 0 || (now - lastSirenToggleMs >= 350UL)) {
        lastSirenToggleMs = now;
        buzzerSirenHigh = !buzzerSirenHigh;
        tone(PIN_BUZZER, buzzerSirenHigh ? 2200 : 1700);
    }
}

static void controlResetPostPurge() {
    fanPostPurgeActive = false;
    prevGasTriggered = false;
    fanSafeSinceMs = 0;
}

static void controlBegin() {
    pinMode(PIN_RELAY_FAN, OUTPUT);
    pinMode(PIN_BUZZER, OUTPUT);
    controlResetPostPurge();
    writeRelay(false);
    updateBuzzerOutput(false);
}

static AirLevel evaluateFloatLevelHysteresis(AirLevel current, float val, float warn, float danger, float clearOffset) {
    float effOffset = clearOffset;
    float maxByWarn = warn * 0.25f;
    float maxByGap = (danger - warn) * 0.5f;
    if (maxByWarn < effOffset) effOffset = maxByWarn;
    if (maxByGap < effOffset) effOffset = maxByGap;
    if (effOffset < 0.0f) effOffset = 0.0f;

    if (val >= danger) return LEVEL_DANGER;

    if (current == LEVEL_DANGER) {
        if (val < danger - effOffset) {
            if (val < warn - effOffset) return LEVEL_NORMAL;
            return LEVEL_WARNING;
        }
        return LEVEL_DANGER;
    }

    if (current == LEVEL_WARNING) {
        if (val < warn - effOffset) return LEVEL_NORMAL;
        return LEVEL_WARNING;
    }

    if (val >= warn) return LEVEL_WARNING;
    return LEVEL_NORMAL;
}

static AirLevel evaluateLevelHysteresis(AirLevel current, int gas, int warn, int danger) {
    return evaluateFloatLevelHysteresis(
        current,
        static_cast<float>(gas),
        static_cast<float>(warn),
        static_cast<float>(danger),
        static_cast<float>(GAS_CLEAR_OFFSET)
    );
}

static ControlOutputs controlApply(
    AirLevel gasLevel,
    AirLevel dhtLevel,
    const String& mode,
    bool manualFan,
    bool manualBuzzer,
    bool inWarmup
) {
    ControlOutputs out;
    out.level = (dhtLevel > gasLevel) ? dhtLevel : gasLevel;

    if (mode == "manual") {
        controlResetPostPurge();
        out.fanOn = manualFan;
        out.buzzerOn = manualBuzzer;
    } else {
        bool gasWarnOrDanger = (gasLevel == LEVEL_DANGER) || ((!inWarmup) && (gasLevel == LEVEL_WARNING));
        if (gasWarnOrDanger) {
            prevGasTriggered = true;
            fanPostPurgeActive = false;
            out.fanOn = true;
        } else {
            if (prevGasTriggered) {
                prevGasTriggered = false;
                fanPostPurgeActive = true;
                fanSafeSinceMs = millis();
            }
            if (fanPostPurgeActive) {
                if ((millis() - fanSafeSinceMs) < FAN_POST_PURGE_MS) {
                    out.fanOn = true;
                } else {
                    fanPostPurgeActive = false;
                    out.fanOn = false;
                }
            } else {
                out.fanOn = false;
            }
        }
        out.buzzerOn = (gasLevel == LEVEL_DANGER) || (dhtLevel >= LEVEL_WARNING);
    }

    writeRelay(out.fanOn);
    updateBuzzerOutput(out.buzzerOn);
    return out;
}

static AirLevel evaluateCombinedSensorLevel(const DeviceConfig& cfg) {
    levelMq135 = evaluateLevelHysteresis(levelMq135, lastReading.gas, cfg.warn, cfg.danger);
    levelMq2 = evaluateLevelHysteresis(levelMq2, lastReading.mq2, cfg.mq2Warn, cfg.mq2Danger);
    if (lastReading.dhtValid) {
        levelTemp = evaluateFloatLevelHysteresis(
            levelTemp, lastReading.temp, cfg.tempWarn, cfg.tempDanger, TEMP_CLEAR_OFFSET
        );
        levelHum = evaluateFloatLevelHysteresis(
            levelHum, lastReading.hum, cfg.humWarn, cfg.humDanger, HUM_CLEAR_OFFSET
        );
    } else {
        levelTemp = LEVEL_NORMAL;
        levelHum = LEVEL_NORMAL;
    }
    AirLevel best = (levelMq2 > levelMq135) ? levelMq2 : levelMq135;
    if (levelTemp > best) best = levelTemp;
    if (levelHum > best) best = levelHum;
    return best;
}

// ============================================================================
// 7. OLED RENDERER (pixel-identical to firmware/esp32/src/main.ino)
// ============================================================================
static bool isMqttConnected() {
#if ENABLE_MQTT
    return mqtt.connected();
#else
    return false;
#endif
}

static void renderOled(bool inWarmup) {
    if (!oledReady) return;

    display.clearDisplay();
    display.setTextSize(1);
    display.setTextWrap(false);

    // 1. Inverted header bar (y = 0..10)
    display.fillRect(0, 0, 128, 11, SSD1306_WHITE);
    display.setTextColor(SSD1306_BLACK);
    display.setCursor(2, 2);
    display.print("AIR MON");
    display.setCursor(50, 2);
    display.printf("B:%s F:%s",
        lastOutputs.buzzerOn ? "ON " : "OFF",
        lastOutputs.fanOn ? "ON" : "OFF");

    display.setTextColor(SSD1306_WHITE);

    // 2. DHT: Temp & Hum (y = 14..22)
    display.setCursor(0, 14);
    display.print("T:");
    if (lastReading.dhtValid) {
        display.print(lastReading.temp, 1);
        int cx = display.getCursorX() + 1;
        display.drawCircle(cx, 15, 1, SSD1306_WHITE);
        display.setCursor(cx + 3, 14);
        display.print("C");
        if (levelTemp > LEVEL_NORMAL) display.print("!");
    } else {
        display.print("ERR");
    }

    display.drawFastVLine(66, 13, 10, SSD1306_WHITE);

    display.setCursor(71, 14);
    display.print("H:");
    if (lastReading.dhtValid) {
        display.print(lastReading.hum, 0);
        display.print("%");
        if (levelHum > LEVEL_NORMAL) display.print("!");
    } else {
        display.print("ERR");
    }

    display.drawFastHLine(0, 25, 128, SSD1306_WHITE);

    // 3. MQ2 (GPIO34) & MQ135 (GPIO35)
    display.setCursor(0, 28);
    display.printf("MQ2  : %d", lastReading.mq2);
    if (levelMq2 > LEVEL_NORMAL) {
        display.setCursor(114, 28);
        display.print(levelMq2 == LEVEL_DANGER ? "!!" : "!");
    }

    display.setCursor(0, 39);
    display.printf("MQ135: %d", lastReading.gas);
    if (levelMq135 > LEVEL_NORMAL) {
        display.setCursor(114, 39);
        display.print(levelMq135 == LEVEL_DANGER ? "!!" : "!");
    }

    // 4. Bottom status bar (y = 52..63)
    if (lastOutputs.level > LEVEL_NORMAL) {
        display.fillRect(0, 52, 128, 12, SSD1306_WHITE);
        display.setTextColor(SSD1306_BLACK);
        display.setCursor(4, 54);
        if (levelMq2 > LEVEL_NORMAL && levelMq135 > LEVEL_NORMAL) {
            display.printf("%s: MQ2 & MQ135!", levelToString(lastOutputs.level));
        } else if (levelMq2 > LEVEL_NORMAL) {
            display.printf("%s: GAS (MQ2)!", levelToString(lastOutputs.level));
        } else if (levelMq135 > LEVEL_NORMAL) {
            display.printf("%s: AIR (MQ135)", levelToString(lastOutputs.level));
        } else if (levelTemp > LEVEL_NORMAL && levelHum > LEVEL_NORMAL) {
            display.printf("%s: TEMP & HUM!", levelToString(lastOutputs.level));
        } else if (levelTemp > LEVEL_NORMAL) {
            display.printf("%s: HIGH TEMP!", levelToString(lastOutputs.level));
        } else {
            display.printf("%s: HIGH HUM!", levelToString(lastOutputs.level));
        }
    } else {
        display.drawFastHLine(0, 51, 128, SSD1306_WHITE);
        display.setTextColor(SSD1306_WHITE);
        display.setCursor(4, 54);
        display.printf("%s | %s W:%s M:%s",
            inWarmup ? "WARM" : "OK",
            deviceCfg.mode == "manual" ? "MAN" : "AUT",
            WiFi.status() == WL_CONNECTED ? "1" : "0",
            isMqttConnected() ? "1" : "0");
    }

    display.display();
}

// ============================================================================
// 8. TELEMETRY JSON & OPTIONAL MQTT
// ============================================================================
static String buildTelemetryJson() {
    time_t epoch = time(nullptr);
    long ts = (epoch > 1700000000L) ? static_cast<long>(epoch) : 0L;

    JsonDocument doc;
    doc["ts"] = ts;
    doc["gas"] = lastReading.gas;
    doc["mq2"] = lastReading.mq2;
    if (lastReading.dhtValid) {
        doc["temp"] = serialized(String(lastReading.temp, 1));
        doc["hum"] = serialized(String(lastReading.hum, 0));
    } else {
        doc["temp"] = nullptr;
        doc["hum"] = nullptr;
    }
    doc["mode"] = deviceCfg.mode;
    doc["fan"] = lastOutputs.fanOn;
    doc["buzzer"] = lastOutputs.buzzerOn;
    doc["level"] = levelToString(lastOutputs.level);
    doc["token"] = DEVICE_TOKEN;

    String out;
    serializeJson(doc, out);
    return out;
}

static void reapplyControlAndRender() {
    bool inWarmup = (WARMUP_MS > 0) && ((millis() - bootMs) < WARMUP_MS);
    levelMq135 = LEVEL_NORMAL;
    levelMq2 = LEVEL_NORMAL;
    levelTemp = LEVEL_NORMAL;
    levelHum = LEVEL_NORMAL;
    controlResetPostPurge();
    currentLevel = evaluateCombinedSensorLevel(deviceCfg);
    AirLevel gasBest = (levelMq2 > levelMq135) ? levelMq2 : levelMq135;
    AirLevel dhtBest = (levelHum > levelTemp) ? levelHum : levelTemp;
    lastOutputs = controlApply(gasBest, dhtBest, deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer, inWarmup);
    renderOled(inWarmup);
}

#if ENABLE_MQTT
static void mqttPublishStatusOnline() {
    if (!mqtt.connected()) return;
    JsonDocument doc;
    doc["online"] = true;
    doc["fw"] = FW_VERSION;
    doc["token"] = DEVICE_TOKEN;
    char buf[256];
    serializeJson(doc, buf, sizeof(buf));
    mqtt.publish(topicStatus.c_str(), buf, true);
}

static void onMqttMessage(char* topic, byte* payload, unsigned int length) {
    String t(topic);
    JsonDocument doc;
    if (deserializeJson(doc, payload, length)) return;

    if (t == topicCmd) {
        if (doc["mode"].is<const char*>()) {
            String m = doc["mode"].as<String>();
            if (m == "auto" || m == "manual") deviceCfg.mode = m;
        }
        if (doc["fan"].is<bool>() && deviceCfg.mode == "manual") {
            deviceCfg.fan = doc["fan"].as<bool>();
        }
        if (doc["buzzer"].is<bool>() && deviceCfg.mode == "manual") {
            deviceCfg.buzzer = doc["buzzer"].as<bool>();
        }
        configStoreSaveModeFan(deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer);
        reapplyControlAndRender();
    } else if (t == topicConfig) {
        int warn = doc["warn"] | deviceCfg.warn;
        int danger = doc["danger"] | deviceCfg.danger;
        int mq2Warn = doc["mq2Warn"] | deviceCfg.mq2Warn;
        int mq2Danger = doc["mq2Danger"] | deviceCfg.mq2Danger;
        float tempWarn = doc["tempWarn"] | deviceCfg.tempWarn;
        float tempDanger = doc["tempDanger"] | deviceCfg.tempDanger;
        float humWarn = doc["humWarn"] | deviceCfg.humWarn;
        float humDanger = doc["humDanger"] | deviceCfg.humDanger;
        int v = doc["v"] | 0;
        if (v > deviceCfg.cfgVersion && warn > 0 && warn < danger && mq2Warn > 0 && mq2Warn < mq2Danger) {
            deviceCfg.warn = warn;
            deviceCfg.danger = danger;
            deviceCfg.mq2Warn = mq2Warn;
            deviceCfg.mq2Danger = mq2Danger;
            deviceCfg.tempWarn = tempWarn;
            deviceCfg.tempDanger = tempDanger;
            deviceCfg.humWarn = humWarn;
            deviceCfg.humDanger = humDanger;
            deviceCfg.cfgVersion = v;
            configStoreSaveThresholds(deviceCfg);
            reapplyControlAndRender();
        }
    }
}

static void mqttLoop() {
    if (WiFi.status() != WL_CONNECTED) return;
    if (!mqtt.connected()) {
        unsigned long now = millis();
        if (now < nextMqttRetryMs) return;
        bool ok = strlen(MQTT_USER) > 0
            ? mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS, topicStatus.c_str(), 1, true, "{\"online\":false}")
            : mqtt.connect(DEVICE_ID, topicStatus.c_str(), 1, true, "{\"online\":false}");
        if (ok) {
            Serial.println("[MQTT] Connected");
            mqttBackoffMs = 1000;
            nextMqttRetryMs = 0;
            mqttPublishStatusOnline();
            mqtt.subscribe(topicCmd.c_str(), 1);
            mqtt.subscribe(topicConfig.c_str(), 1);
        } else {
            nextMqttRetryMs = now + mqttBackoffMs;
            mqttBackoffMs = min(mqttBackoffMs * 2UL, MQTT_RETRY_MAX_MS);
        }
    } else {
        mqtt.loop();
    }
}
#endif

// ============================================================================
// 9. INTERACTIVE SERIAL COMMAND CONSOLE (Simulate Dashboard Controls)
// ============================================================================
static void printHelp() {
    Serial.println("\n--- AirGuard Wokwi Serial Commands ---");
    Serial.println("  help                          : Hien thi huong dan");
    Serial.println("  status                        : Xem JSON telemetry & nguong hien tai");
    Serial.println("  mode auto | mode manual       : Chuyen che do AUTO / MANUAL");
    Serial.println("  fan on    | fan off           : Bat/tat quat (khi o che do MANUAL)");
    Serial.println("  buzzer on | buzzer off        : Bat/tat coi (khi o che do MANUAL)");
    Serial.println("  thresh mq135 <warn> <danger>  : Doi nguong MQ-135 (mac dinh 300 400)");
    Serial.println("  thresh mq2   <warn> <danger>  : Doi nguong MQ-2   (mac dinh 300 500)");
    Serial.println("  thresh temp  <warn> <danger>  : Doi nguong nhiet  (mac dinh 35 45)");
    Serial.println("  thresh hum   <warn> <danger>  : Doi nguong am     (mac dinh 85 95)");
    Serial.println("  reset                         : Khoi phuc cau hinh mac dinh\n");
}

static void handleSerialCommand(String cmd) {
    cmd.trim();
    if (cmd.length() == 0) return;

    if (cmd == "help") {
        printHelp();
    } else if (cmd == "status") {
        Serial.println("[TELEMETRY] " + buildTelemetryJson());
        Serial.printf(
            "[THRESH] mq135=%d/%d mq2=%d/%d temp=%.1f/%.1f hum=%.0f/%.0f | rawADC: mq2=%d mq135=%d\n",
            deviceCfg.warn, deviceCfg.danger, deviceCfg.mq2Warn, deviceCfg.mq2Danger,
            deviceCfg.tempWarn, deviceCfg.tempDanger, deviceCfg.humWarn, deviceCfg.humDanger,
            lastReading.mq2Raw, lastReading.gasRaw
        );
    } else if (cmd == "mode auto" || cmd == "mode manual") {
        deviceCfg.mode = (cmd == "mode manual") ? "manual" : "auto";
        configStoreSaveModeFan(deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer);
        reapplyControlAndRender();
        Serial.printf("[CMD] Mode -> %s\n", deviceCfg.mode.c_str());
    } else if (cmd == "fan on" || cmd == "fan off") {
        if (deviceCfg.mode != "manual") {
            Serial.println("[CMD] Ignored: hay chuyen sang `mode manual` truoc!");
        } else {
            deviceCfg.fan = (cmd == "fan on");
            configStoreSaveModeFan(deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer);
            reapplyControlAndRender();
            Serial.printf("[CMD] Manual fan -> %s\n", deviceCfg.fan ? "ON" : "OFF");
        }
    } else if (cmd == "buzzer on" || cmd == "buzzer off") {
        if (deviceCfg.mode != "manual") {
            Serial.println("[CMD] Ignored: hay chuyen sang `mode manual` truoc!");
        } else {
            deviceCfg.buzzer = (cmd == "buzzer on");
            configStoreSaveModeFan(deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer);
            reapplyControlAndRender();
            Serial.printf("[CMD] Manual buzzer -> %s\n", deviceCfg.buzzer ? "ON" : "OFF");
        }
    } else if (cmd.startsWith("thresh ")) {
        char target[16];
        float w = 0, d = 0;
        if (sscanf(cmd.c_str(), "thresh %15s %f %f", target, &w, &d) == 3 && w > 0 && w < d) {
            String t(target);
            if (t == "mq135") {
                deviceCfg.warn = (int)w;
                deviceCfg.danger = (int)d;
            } else if (t == "mq2") {
                deviceCfg.mq2Warn = (int)w;
                deviceCfg.mq2Danger = (int)d;
            } else if (t == "temp" && d <= 100.0f) {
                deviceCfg.tempWarn = w;
                deviceCfg.tempDanger = d;
            } else if (t == "hum" && d <= 100.0f) {
                deviceCfg.humWarn = w;
                deviceCfg.humDanger = d;
            } else {
                Serial.println("[CMD] Invalid target/range");
                return;
            }
            deviceCfg.cfgVersion++;
            configStoreSaveThresholds(deviceCfg);
            reapplyControlAndRender();
            Serial.printf("[CMD] Updated %s thresholds -> warn=%.1f danger=%.1f (v=%d)\n", target, w, d, deviceCfg.cfgVersion);
        } else {
            Serial.println("[CMD] Cu phap: thresh <mq135|mq2|temp|hum> <warn> <danger>");
        }
    } else if (cmd == "reset") {
        deviceCfg.mode = "auto";
        deviceCfg.fan = false;
        deviceCfg.buzzer = false;
        deviceCfg.warn = GAS_WARN;
        deviceCfg.danger = GAS_DANGER;
        deviceCfg.mq2Warn = MQ2_WARN;
        deviceCfg.mq2Danger = MQ2_DANGER;
        deviceCfg.tempWarn = TEMP_WARN;
        deviceCfg.tempDanger = TEMP_DANGER;
        deviceCfg.humWarn = HUM_WARN;
        deviceCfg.humDanger = HUM_DANGER;
        deviceCfg.cfgVersion = 0;
        configStoreSaveModeFan(deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer);
        configStoreSaveThresholds(deviceCfg);
        reapplyControlAndRender();
        Serial.println("[CMD] Da khoi phuc cau hinh mac dinh.");
    } else {
        Serial.println("[CMD] Lenh khong hop le. Go `help` de xem danh sach lenh.");
    }
}

static void pollSerialCommands() {
    while (Serial.available()) {
        char c = static_cast<char>(Serial.read());
        if (c == '\n' || c == '\r') {
            if (serialLineBuf.length() > 0) {
                handleSerialCommand(serialLineBuf);
                serialLineBuf = "";
            }
        } else if (serialLineBuf.length() < 96) {
            serialLineBuf += c;
        }
    }
}

// ============================================================================
// 10. WI-FI HELPER & ARDUINO ENTRYPOINTS
// ============================================================================
static void ensureWifiConnected() {
    if (WiFi.status() == WL_CONNECTED) {
        wifiBackoffMs = 1000;
        if (!ntpConfigured) {
            configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);
            ntpConfigured = true;
        }
        return;
    }

    unsigned long now = millis();
    if (now >= nextWifiRetryMs) {
        WiFi.disconnect(false);
        WiFi.begin(WIFI_SSID, WIFI_PASS, 6);
        nextWifiRetryMs = now + wifiBackoffMs;
        wifiBackoffMs = min(wifiBackoffMs * 2UL, WIFI_RETRY_MAX_MS);
    }
}

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\n=== AirGuard IoT ESP32 Wokwi Simulator v" FW_VERSION " ===");

    bootMs = millis();

    // Init I2C & OLED SSD1306
    Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
    oledReady = display.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR);
    if (oledReady) {
        display.clearDisplay();
        display.setTextSize(1);
        display.setTextColor(SSD1306_WHITE);
        display.setCursor(0, 0);
        display.println("AirGuard IoT v1.2");
        display.println("Wokwi Simulation");
        display.println("Dang khoi dong...");
        display.display();
    } else {
        Serial.println("[OLED] SSD1306 init failed!");
    }

    // Init hardware & NVS
    controlBegin();
    sensorsBegin();
    configStoreBegin();
    deviceCfg = configStoreLoad();

    lastOutputs = controlApply(LEVEL_NORMAL, LEVEL_NORMAL, deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer, false);

    // Connect Wokwi virtual Wi-Fi
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    WiFi.begin(WIFI_SSID, WIFI_PASS, 6);
    unsigned long wifiStart = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < 5000UL) {
        delay(200);
    }

    if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[WiFi] Connected (%s), IP=%s\n", WIFI_SSID, WiFi.localIP().toString().c_str());
        configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);
        ntpConfigured = true;
    } else {
        Serial.println("[WiFi] Offline at boot; running local safety loop with retry backoff");
    }

#if ENABLE_MQTT
    String base = String(MQTT_TOPIC_PREFIX) + "/" + String(DEVICE_ID) + "/";
    topicTelemetry = base + "telemetry";
    topicStatus    = base + "status";
    topicCmd       = base + "cmd";
    topicAck       = base + "ack";
    topicConfig    = base + "config";
    topicConfigAck = base + "config_ack";
    mqtt.setServer(MQTT_HOST, MQTT_PORT);
    mqtt.setBufferSize(768);
    mqtt.setKeepAlive(30);
    mqtt.setCallback(onMqttMessage);
#endif

    printHelp();
    renderOled(false);
}

void loop() {
    ensureWifiConnected();
#if ENABLE_MQTT
    mqttLoop();
#endif
    pollSerialCommands();

    // Keep siren tone oscillating smoothly while buzzer is active
    if (lastOutputs.buzzerOn) {
        updateBuzzerOutput(true);
    }

    unsigned long now = millis();
    bool inWarmup = (WARMUP_MS > 0) && ((now - bootMs) < WARMUP_MS);

    if (!firstPublishDone || (now - lastPollMs >= SENSOR_POLL_INTERVAL_MS)) {
        lastPollMs = now;

        AirLevel prevLevel = lastOutputs.level;
        bool prevFan = lastOutputs.fanOn;
        bool prevBuzzer = lastOutputs.buzzerOn;

        lastReading = sensorsRead();
        currentLevel = evaluateCombinedSensorLevel(deviceCfg);
        AirLevel gasBest = (levelMq2 > levelMq135) ? levelMq2 : levelMq135;
        AirLevel dhtBest = (levelHum > levelTemp) ? levelHum : levelTemp;
        lastOutputs = controlApply(gasBest, dhtBest, deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer, inWarmup);

        renderOled(inWarmup);

        bool stateChanged = !firstPublishDone
            || (lastOutputs.level != prevLevel)
            || (lastOutputs.fanOn != prevFan)
            || (lastOutputs.buzzerOn != prevBuzzer);

        if (stateChanged || (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS)) {
            lastTelemetryMs = now;
            firstPublishDone = true;

#if ENABLE_MQTT
            if (mqtt.connected()) {
                String payload = buildTelemetryJson();
                mqtt.publish(topicTelemetry.c_str(), payload.c_str());
            }
#endif

            Serial.printf(
                "[LOOP] mq2=%d(raw:%d) mq135=%d(raw:%d) T=%.1fC H=%.0f%% | level=%s mode=%s fan=%d buzzer=%d\n",
                lastReading.mq2, lastReading.mq2Raw,
                lastReading.gas, lastReading.gasRaw,
                lastReading.temp, lastReading.hum,
                levelToString(lastOutputs.level),
                deviceCfg.mode.c_str(),
                lastOutputs.fanOn ? 1 : 0,
                lastOutputs.buzzerOn ? 1 : 0
            );
        }
    }

    delay(10);
}
