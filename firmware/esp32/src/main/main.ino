#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <time.h>

#include "../include/config.h"
#include "../include/secrets.h"
#include "../include/config_store.h"
#include "../include/sensors.h"
#include "../include/control.h"
#include "../include/mqtt_client.h"

static Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
static bool oledReady = false;

static DeviceConfig deviceCfg;
static AirLevel levelMq135 = LEVEL_NORMAL;
static AirLevel levelMq2 = LEVEL_NORMAL;
static AirLevel levelTemp = LEVEL_NORMAL;
static AirLevel levelHum = LEVEL_NORMAL;
static AirLevel currentLevel = LEVEL_NORMAL;
static SensorReading lastReading = {0, 0, 0.0f, 0.0f, false};
static ControlOutputs lastOutputs = {LEVEL_NORMAL, false, false};

static unsigned long bootMs = 0;
static unsigned long lastPollMs = 0;
static unsigned long lastTelemetryMs = 0;
static bool firstPublishDone = false;

// Non-blocking Wi-Fi reconnect with exponential backoff (Section 6.7)
static unsigned long nextWifiRetryMs = 0;
static unsigned long wifiBackoffMs = 1000;
static bool ntpConfigured = false;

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

    // 2. DHT11: Temp & Hum (y = 14..22)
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
            mqttClientConnected() ? "1" : "0");
    }

    display.display();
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

static void onConfigOrCmdUpdated(const DeviceConfig& cfg) {
    bool inWarmup = (WARMUP_MS > 0) && ((millis() - bootMs) < WARMUP_MS);
    // Reset hysteresis latches and post-purge so raising thresholds or Manual immediately applies
    levelMq135 = LEVEL_NORMAL;
    levelMq2 = LEVEL_NORMAL;
    levelTemp = LEVEL_NORMAL;
    levelHum = LEVEL_NORMAL;
    controlResetPostPurge();
    currentLevel = evaluateCombinedSensorLevel(cfg);
    AirLevel gasBest = (levelMq2 > levelMq135) ? levelMq2 : levelMq135;
    AirLevel dhtBest = (levelHum > levelTemp) ? levelHum : levelTemp;
    lastOutputs = controlApply(gasBest, dhtBest, cfg.mode, cfg.fan, cfg.buzzer, inWarmup);
    renderOled(inWarmup);
    mqttPublishTelemetry(lastReading, cfg, lastOutputs);
}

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
        Serial.printf("[WiFi] Reconnecting to %s (backoff %lu ms)...\n", WIFI_SSID, wifiBackoffMs);
        WiFi.disconnect(false);
        WiFi.begin(WIFI_SSID, WIFI_PASS);
        nextWifiRetryMs = now + wifiBackoffMs;
        wifiBackoffMs = min(wifiBackoffMs * 2UL, WIFI_RETRY_MAX_MS);
    }
}

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\n=== AirGuard IoT ESP32 Firmware v" FW_VERSION " ===");

    bootMs = millis();

    // Init I2C & OLED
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

    // Init hardware & load persisted NVS state (Section 6.1)
    controlBegin();
    sensorsBegin();
    configStoreBegin();
    deviceCfg = configStoreLoad();

    // Apply saved manual fan/buzzer state if booting in Manual mode (T08)
    lastOutputs = controlApply(LEVEL_NORMAL, LEVEL_NORMAL, deviceCfg.mode, deviceCfg.fan, deviceCfg.buzzer, false);

    // Connect Wi-Fi (disable modem sleep for stable LAN MQTT keepalive during defense)
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    unsigned long wifiStart = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < 10000UL) {
        delay(250);
    }

    if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[WiFi] Connected, IP=%s\n", WiFi.localIP().toString().c_str());
        configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);
        ntpConfigured = true;
    } else {
        Serial.println("[WiFi] Not connected at boot; running local mode with retry backoff");
    }

    // Connect MQTT and wait up to CONFIG_WAIT_MS (5s) for retained config (Section 6.1)
    mqttClientBegin(&deviceCfg, onConfigOrCmdUpdated);
    unsigned long waitStart = millis();
    while ((millis() - waitStart) < CONFIG_WAIT_MS) {
        mqttClientLoop();
        delay(50);
    }

    renderOled(true);
}

void loop() {
    ensureWifiConnected();
    mqttClientLoop();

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
            mqttPublishTelemetry(lastReading, deviceCfg, lastOutputs);

            Serial.printf(
                "[LOOP] mq135=%d mq2=%d temp=%.1f hum=%.0f level=%s mode=%s fan=%d buzzer=%d\n",
                lastReading.gas,
                lastReading.mq2,
                lastReading.temp,
                lastReading.hum,
                levelToString(lastOutputs.level),
                deviceCfg.mode.c_str(),
                lastOutputs.fanOn ? 1 : 0,
                lastOutputs.buzzerOn ? 1 : 0
            );
        }
    }
    delay(10);
}
