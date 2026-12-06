/*
 * AirGuard IoT - Wokwi Simulation Sketch (Nhóm 11 - Bản hoàn chỉnh)
 * Đồng bộ 100% logic với Firmware Arduino ESP32 thực tế:
 *  - MQ-2 (GPIO34), MQ-135 (GPIO35): lọc trung vị 10 mẫu + bù nhiệt độ/độ ẩm
 *  - DHT22 (GPIO4, thư viện Adafruit DHT.h giống DHT11 ngoài thực tế)
 *  - Hysteresis chống rung: GAS_CLEAR_OFFSET = 20 (tự co theo biên độ ngưỡng)
 *  - Quạt hút (GPIO26): chỉ bật khi MQ-2/MQ-135 >= WARNING, chạy bù 5 giây sau khi về NORMAL
 *  - Còi thụ động (GPIO27): phát xung tone() 3.200 Hz khi gas DANGER hoặc DHT >= WARNING
 *  - OLED SSD1306 I2C (GPIO21/22, 0x3C)
 *  - Lệnh Serial Monitor (115200): auto | manual | fan on | fan off | buzzer on | buzzer off
 */

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <DHT.h>

// ============================================================================
// 1. CẤU HÌNH CHÂN & THAM SỐ (Khớp 100% firmware/esp32/include/config.h)
// ============================================================================
#define FW_VERSION              "1.2.0-wokwi"
#define WOKWI_SCALE_ADC         1       // 1 = Quy đổi ADC 0..4095 -> 0..800

#define PIN_MQ2                 34      // ADC1 - Khí gas / Khói
#define PIN_MQ135               35      // ADC1 - Chất lượng không khí
#define PIN_DHT                 4       // DHT22 DATA (mạch thật là DHT11)
#define PIN_RELAY_FAN           26      // Relay quạt hút (Active-HIGH)
#define PIN_BUZZER              27      // Còi thụ động (PWM tone)
#define BUZZER_FREQ_HZ          3200    // Tần số còi 3.200 Hz
#define PIN_OLED_SDA            21
#define PIN_OLED_SCL            22

#define RELAY_ACTIVE_LOW        0
#define OLED_WIDTH              128
#define OLED_HEIGHT             64
#define OLED_I2C_ADDR           0x3C

#define SENSOR_POLL_INTERVAL_MS 250UL   // Phản hồi nhanh 0,25 giây trên Wokwi
#define TELEMETRY_INTERVAL_MS   2000UL
#define SENSOR_SAMPLE_COUNT     10
#define DHT_MIN_INTERVAL_MS     2200UL
#define DHT_MAX_CONSEC_FAILS    5

// Ngưỡng cảnh báo & độ trễ xả Hysteresis
#define GAS_WARN                300
#define GAS_DANGER              400
#define MQ2_WARN                300
#define MQ2_DANGER              500
#define GAS_CLEAR_OFFSET        20
#define FAN_POST_PURGE_MS       5000UL  // Quạt chạy bù 5 giây

#define TEMP_WARN               35.0f
#define TEMP_DANGER             45.0f
#define TEMP_CLEAR_OFFSET       2.0f
#define HUM_WARN                85.0f
#define HUM_DANGER              95.0f
#define HUM_CLEAR_OFFSET        5.0f

// ============================================================================
// 2. KIỂU DỮ LIỆU & BIẾN TRẠNG THÁI
// ============================================================================
enum AirLevel {
    LEVEL_NORMAL = 0,
    LEVEL_WARNING = 1,
    LEVEL_DANGER = 2
};

struct DeviceConfig {
    String mode       = "auto";
    bool   fan        = false;
    bool   buzzer     = false;
    int    warn       = GAS_WARN;
    int    danger     = GAS_DANGER;
    int    mq2Warn    = MQ2_WARN;
    int    mq2Danger  = MQ2_DANGER;
    float  tempWarn   = TEMP_WARN;
    float  tempDanger = TEMP_DANGER;
    float  humWarn    = HUM_WARN;
    float  humDanger  = HUM_DANGER;
};

struct SensorReading {
    int   gas;
    int   gasRaw;
    int   mq2;
    int   mq2Raw;
    float temp;
    float hum;
    bool  dhtValid;
};

struct ControlOutputs {
    AirLevel level;
    bool     fanOn;
    bool     buzzerOn;
};

static Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
static DHT dht(PIN_DHT, DHT22);

static bool oledReady = false;
static DeviceConfig deviceCfg;
static AirLevel levelMq135 = LEVEL_NORMAL;
static AirLevel levelMq2   = LEVEL_NORMAL;
static AirLevel levelTemp  = LEVEL_NORMAL;
static AirLevel levelHum   = LEVEL_NORMAL;
static SensorReading  lastReading = {0, 0, 0, 0, 28.0f, 60.0f, false};
static ControlOutputs lastOutputs = {LEVEL_NORMAL, false, false};

static unsigned long lastDhtReadMs   = 0;
static float         cachedTemp      = 28.0f;
static float         cachedHum       = 60.0f;
static bool          hasValidDht     = false;
static int           dhtConsecFails  = 0;

static bool          fanPostPurgeActive = false;
static unsigned long fanSafeSinceMs     = 0;
static bool          prevGasTriggered   = false;
static bool          buzzerToneActive   = false;

static unsigned long lastPollMs      = 0;
static unsigned long lastLogMs       = 0;
static bool          firstPollDone   = false;

// ============================================================================
// 3. CẢM BIẾN (Khớp 100% firmware/esp32/src/sensors.cpp)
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
    dht.begin();
}

static int readMedianCompensated(uint8_t pin, float temp, float hum, bool dhtValid, int* rawOut) {
    int samples[SENSOR_SAMPLE_COUNT];
    analogRead(pin);
    for (int i = 0; i < SENSOR_SAMPLE_COUNT; ++i) {
        samples[i] = analogRead(pin);
        delay(2);
    }
    sortIntArray(samples, SENSOR_SAMPLE_COUNT);

    int mid = SENSOR_SAMPLE_COUNT / 2;
    int medianRaw = (SENSOR_SAMPLE_COUNT % 2 == 0)
        ? (samples[mid - 1] + samples[mid]) / 2
        : samples[mid];

    if (rawOut) *rawOut = medianRaw;

#if WOKWI_SCALE_ADC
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

    if (lastDhtReadMs == 0 || (now - lastDhtReadMs >= DHT_MIN_INTERVAL_MS)) {
        lastDhtReadMs = now;
        float t = dht.readTemperature();
        float h = dht.readHumidity();
        if (!isnan(t) && !isnan(h) && h >= 0.0f && h <= 100.0f) {
            cachedTemp = t;
            cachedHum  = h;
            hasValidDht = true;
            dhtConsecFails = 0;
        } else if (hasValidDht) {
            ++dhtConsecFails;
            if (dhtConsecFails >= DHT_MAX_CONSEC_FAILS) {
                hasValidDht = false;
            }
        }
    }

    out.temp     = cachedTemp;
    out.hum      = cachedHum;
    out.dhtValid = hasValidDht;
    out.gas      = readMedianCompensated(PIN_MQ135, cachedTemp, cachedHum, hasValidDht, &out.gasRaw);
    out.mq2      = readMedianCompensated(PIN_MQ2,   cachedTemp, cachedHum, hasValidDht, &out.mq2Raw);
    return out;
}

// ============================================================================
// 4. HYSTERESIS & ĐIỀU KHIỂN QUẠT / CÒI (Khớp 100% firmware/esp32/src/control.cpp)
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

static void writeBuzzer(bool on) {
    if (on) {
        if (!buzzerToneActive) {
            tone(PIN_BUZZER, BUZZER_FREQ_HZ);
            buzzerToneActive = true;
        }
    } else {
        if (buzzerToneActive) {
            noTone(PIN_BUZZER);
            buzzerToneActive = false;
        }
        digitalWrite(PIN_BUZZER, LOW);
    }
}

static void controlResetPostPurge() {
    fanPostPurgeActive = false;
    prevGasTriggered   = false;
    fanSafeSinceMs     = 0;
}

static void controlBegin() {
    pinMode(PIN_RELAY_FAN, OUTPUT);
    pinMode(PIN_BUZZER, OUTPUT);
    controlResetPostPurge();
    writeRelay(false);
    writeBuzzer(false);
}

static AirLevel evaluateFloatLevelHysteresis(AirLevel current, float val, float warn, float danger, float clearOffset) {
    float effOffset = clearOffset;
    float maxByWarn = warn * 0.25f;
    float maxByGap  = (danger - warn) * 0.5f;
    if (maxByWarn < effOffset) effOffset = maxByWarn;
    if (maxByGap  < effOffset) effOffset = maxByGap;
    if (effOffset < 0.0f)      effOffset = 0.0f;

    if (val >= danger) return LEVEL_DANGER;

    if (current == LEVEL_DANGER) {
        if (val < danger - effOffset) {
            return (val < warn - effOffset) ? LEVEL_NORMAL : LEVEL_WARNING;
        }
        return LEVEL_DANGER;
    }
    if (current == LEVEL_WARNING) {
        return (val < warn - effOffset) ? LEVEL_NORMAL : LEVEL_WARNING;
    }
    return (val >= warn) ? LEVEL_WARNING : LEVEL_NORMAL;
}

static AirLevel evaluateLevelHysteresis(AirLevel current, int gas, int warn, int danger) {
    return evaluateFloatLevelHysteresis(
        current, static_cast<float>(gas), static_cast<float>(warn),
        static_cast<float>(danger), static_cast<float>(GAS_CLEAR_OFFSET)
    );
}

static ControlOutputs controlApply(AirLevel gasLevel, AirLevel dhtLevel, const DeviceConfig& cfg) {
    ControlOutputs out;
    out.level = (dhtLevel > gasLevel) ? dhtLevel : gasLevel;

    if (cfg.mode == "manual") {
        controlResetPostPurge();
        out.fanOn    = cfg.fan;
        out.buzzerOn = cfg.buzzer;
    } else {
        // Quạt CHỈ bật khi MQ-2 hoặc MQ-135 vượt ngưỡng (không bật vì DHT)
        bool gasWarnOrDanger = (gasLevel >= LEVEL_WARNING);
        if (gasWarnOrDanger) {
            prevGasTriggered   = true;
            fanPostPurgeActive = false;
            out.fanOn          = true;
        } else {
            if (prevGasTriggered) {
                prevGasTriggered   = false;
                fanPostPurgeActive = true;
                fanSafeSinceMs     = millis();
            }
            if (fanPostPurgeActive) {
                if ((millis() - fanSafeSinceMs) < FAN_POST_PURGE_MS) {
                    out.fanOn = true;
                } else {
                    fanPostPurgeActive = false;
                    out.fanOn          = false;
                }
            } else {
                out.fanOn = false;
            }
        }
        // Còi bật khi Gas mức DANGER hoặc DHT (nhiệt/ẩm) >= WARNING
        out.buzzerOn = (gasLevel == LEVEL_DANGER) || (dhtLevel >= LEVEL_WARNING);
    }

    writeRelay(out.fanOn);
    writeBuzzer(out.buzzerOn);
    return out;
}

// ============================================================================
// 5. HIỂN THỊ OLED SSD1306 (Khớp 100% AirGuard_ESP32.ino)
// ============================================================================
static void renderOled() {
    if (!oledReady) return;

    display.clearDisplay();
    display.setTextSize(1);
    display.setTextWrap(false);

    display.fillRect(0, 0, 128, 11, SSD1306_WHITE);
    display.setTextColor(SSD1306_BLACK);
    display.setCursor(2, 2);
    display.print("AIR MON");
    display.setCursor(50, 2);
    display.printf("B:%s F:%s",
        lastOutputs.buzzerOn ? "ON " : "OFF",
        lastOutputs.fanOn    ? "ON"  : "OFF");

    display.setTextColor(SSD1306_WHITE);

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
        display.printf("OK | %s SIM:WOKWI",
            deviceCfg.mode == "manual" ? "MAN" : "AUT");
    }

    display.display();
}

// ============================================================================
// 6. ĐIỀU KHIỂN NHANH QUA SERIAL MONITOR
// ============================================================================
static void handleSerialCommand() {
    if (!Serial.available()) return;
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    cmd.toLowerCase();
    if (cmd.isEmpty()) return;

    if (cmd == "mode auto" || cmd == "auto") {
        deviceCfg.mode = "auto";
        Serial.println("[CMD] Chế độ AUTO");
    } else if (cmd == "mode manual" || cmd == "manual") {
        deviceCfg.mode = "manual";
        Serial.println("[CMD] Chế độ MANUAL");
    } else if (cmd == "fan on") {
        deviceCfg.mode = "manual";
        deviceCfg.fan  = true;
        Serial.println("[CMD] MANUAL -> Quạt BẬT");
    } else if (cmd == "fan off") {
        deviceCfg.mode = "manual";
        deviceCfg.fan  = false;
        Serial.println("[CMD] MANUAL -> Quạt TẮT");
    } else if (cmd == "buzzer on") {
        deviceCfg.mode   = "manual";
        deviceCfg.buzzer = true;
        Serial.println("[CMD] MANUAL -> Còi BẬT (3200 Hz)");
    } else if (cmd == "buzzer off") {
        deviceCfg.mode   = "manual";
        deviceCfg.buzzer = false;
        Serial.println("[CMD] MANUAL -> Còi TẮT");
    } else {
        Serial.println("[HELP] Lệnh: auto | manual | fan on | fan off | buzzer on | buzzer off");
    }
}

// ============================================================================
// 7. SETUP & LOOP
// ============================================================================
void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\n=== AirGuard IoT Wokwi Firmware v" FW_VERSION " ===");

    Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
    oledReady = display.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR);
    if (oledReady) {
        display.clearDisplay();
        display.setTextSize(1);
        display.setTextColor(SSD1306_WHITE);
        display.setCursor(0, 0);
        display.println("AirGuard IoT");
        display.println("Dang khoi dong...");
        display.display();
    }

    controlBegin();
    sensorsBegin();
    delay(200);
}

void loop() {
    handleSerialCommand();

    unsigned long now = millis();
    if (!firstPollDone || (now - lastPollMs >= SENSOR_POLL_INTERVAL_MS)) {
        lastPollMs = now;

        AirLevel prevLevel = lastOutputs.level;
        bool     prevFan   = lastOutputs.fanOn;
        bool     prevBuz   = lastOutputs.buzzerOn;

        lastReading = sensorsRead();

        levelMq135 = evaluateLevelHysteresis(levelMq135, lastReading.gas, deviceCfg.warn, deviceCfg.danger);
        levelMq2   = evaluateLevelHysteresis(levelMq2,   lastReading.mq2, deviceCfg.mq2Warn, deviceCfg.mq2Danger);
        if (lastReading.dhtValid) {
            levelTemp = evaluateFloatLevelHysteresis(levelTemp, lastReading.temp, deviceCfg.tempWarn, deviceCfg.tempDanger, TEMP_CLEAR_OFFSET);
            levelHum  = evaluateFloatLevelHysteresis(levelHum,  lastReading.hum,  deviceCfg.humWarn,  deviceCfg.humDanger,  HUM_CLEAR_OFFSET);
        } else {
            levelTemp = LEVEL_NORMAL;
            levelHum  = LEVEL_NORMAL;
        }

        AirLevel gasBest = (levelMq2 > levelMq135) ? levelMq2 : levelMq135;
        AirLevel dhtBest = (levelHum > levelTemp)  ? levelHum : levelTemp;
        lastOutputs = controlApply(gasBest, dhtBest, deviceCfg);

        renderOled();

        bool changed = !firstPollDone || (lastOutputs.level != prevLevel)
                    || (lastOutputs.fanOn != prevFan) || (lastOutputs.buzzerOn != prevBuz);

        if (changed || (now - lastLogMs >= TELEMETRY_INTERVAL_MS)) {
            lastLogMs     = now;
            firstPollDone = true;
            Serial.printf(
                "[LOOP] mq2=%d(raw:%d) mq135=%d(raw:%d) T=%.1fC H=%.0f%% dht=%s | level=%s mode=%s fan=%d buzzer=%d\n",
                lastReading.mq2, lastReading.mq2Raw,
                lastReading.gas, lastReading.gasRaw,
                lastReading.temp, lastReading.hum,
                lastReading.dhtValid ? "OK" : "ERR",
                levelToString(lastOutputs.level),
                deviceCfg.mode.c_str(),
                lastOutputs.fanOn ? 1 : 0,
                lastOutputs.buzzerOn ? 1 : 0
            );
        }
    }
    delay(10);
}
