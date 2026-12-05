#include "../include/mqtt_client.h"
#include "../include/config.h"
#include "../include/secrets.h"

#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <time.h>

static WiFiClient wifiClient;
static PubSubClient mqtt(wifiClient);

static DeviceConfig* gCfg = nullptr;
static ConfigChangedCallback gOnStateChanged = nullptr;

static String topicTelemetry;
static String topicStatus;
static String topicCmd;
static String topicAck;
static String topicConfig;
static String topicConfigAck;

static unsigned long nextMqttRetryMs = 0;
static unsigned long mqttBackoffMs = 1000;

static void publishAck(const char* id, const char* statusStr) {
    JsonDocument doc;
    doc["id"] = id ? id : "";
    doc["status"] = statusStr;
    doc["mode"] = gCfg->mode;
    doc["fan"] = gCfg->fan;
    doc["buzzer"] = gCfg->buzzer;
    doc["token"] = DEVICE_TOKEN;

    char buf[384];
    size_t n = serializeJson(doc, buf, sizeof(buf));
    mqtt.publish(topicAck.c_str(), buf, n);
}

static void publishConfigAck(
    int version,
    const char* statusStr,
    int warn,
    int danger,
    int mq2Warn,
    int mq2Danger,
    float tempWarn,
    float tempDanger,
    float humWarn,
    float humDanger
) {
    JsonDocument doc;
    doc["v"] = version;
    doc["status"] = statusStr;
    doc["warn"] = warn;
    doc["danger"] = danger;
    doc["mq2Warn"] = mq2Warn;
    doc["mq2Danger"] = mq2Danger;
    doc["tempWarn"] = serialized(String(tempWarn, 1));
    doc["tempDanger"] = serialized(String(tempDanger, 1));
    doc["humWarn"] = serialized(String(humWarn, 1));
    doc["humDanger"] = serialized(String(humDanger, 1));
    doc["token"] = DEVICE_TOKEN;

    char buf[384];
    size_t n = serializeJson(doc, buf, sizeof(buf));
    mqtt.publish(topicConfigAck.c_str(), buf, n);
}

// Section 6.5: Handle cmd topic
static void handleCmdMessage(const byte* payload, unsigned int length) {
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, payload, length);
    if (err) {
        Serial.printf("[MQTT] Invalid cmd JSON: %s\n", err.c_str());
        publishAck("", "error");
        return;
    }

    const char* cmdId = doc["id"] | "";
    bool changed = false;
    const char* ackStatus = "ok";

    if (doc["mode"].is<const char*>()) {
        String newMode = doc["mode"].as<String>();
        if (newMode == "auto" || newMode == "manual") {
            gCfg->mode = newMode;
            changed = true;
        } else {
            publishAck(cmdId, "error");
            return;
        }
    }

    if (doc["fan"].is<bool>()) {
        bool requestedFan = doc["fan"].as<bool>();
        if (gCfg->mode == "manual") {
            gCfg->fan = requestedFan;
            changed = true;
        } else {
            ackStatus = "ignored";
        }
    }

    if (doc["buzzer"].is<bool>()) {
        bool requestedBuzzer = doc["buzzer"].as<bool>();
        if (gCfg->mode == "manual") {
            gCfg->buzzer = requestedBuzzer;
            changed = true;
        } else {
            ackStatus = "ignored";
        }
    }

    if (changed) {
        configStoreSaveModeFan(gCfg->mode, gCfg->fan, gCfg->buzzer);
        if (gOnStateChanged) {
            gOnStateChanged(*gCfg);
        }
    }

    publishAck(cmdId, ackStatus);
}

// Section 6.6: Handle config topic (retained threshold sync with version check)
static void handleConfigMessage(const byte* payload, unsigned int length) {
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, payload, length);
    if (err || !doc["warn"].is<int>() || !doc["danger"].is<int>() || !doc["v"].is<int>()) {
        Serial.println("[MQTT] Invalid config payload");
        publishConfigAck(
            0, "invalid",
            gCfg->warn, gCfg->danger, gCfg->mq2Warn, gCfg->mq2Danger,
            gCfg->tempWarn, gCfg->tempDanger, gCfg->humWarn, gCfg->humDanger
        );
        return;
    }

    int warn = doc["warn"].as<int>();
    int danger = doc["danger"].as<int>();
    int mq2Warn = doc["mq2Warn"].is<int>() ? doc["mq2Warn"].as<int>() : gCfg->mq2Warn;
    int mq2Danger = doc["mq2Danger"].is<int>() ? doc["mq2Danger"].as<int>() : gCfg->mq2Danger;
    float tempWarn = doc["tempWarn"].is<float>() ? doc["tempWarn"].as<float>() : gCfg->tempWarn;
    float tempDanger = doc["tempDanger"].is<float>() ? doc["tempDanger"].as<float>() : gCfg->tempDanger;
    float humWarn = doc["humWarn"].is<float>() ? doc["humWarn"].as<float>() : gCfg->humWarn;
    float humDanger = doc["humDanger"].is<float>() ? doc["humDanger"].as<float>() : gCfg->humDanger;
    int v = doc["v"].as<int>();

    bool valid = (warn > 0 && warn < danger)
        && (mq2Warn > 0 && mq2Warn < mq2Danger)
        && (tempWarn > 0.0f && tempWarn < tempDanger && tempDanger <= 100.0f)
        && (humWarn > 0.0f && humWarn < humDanger && humDanger <= 100.0f);

    if (!valid) {
        Serial.printf(
            "[MQTT] Rejected invalid thresholds warn=%d danger=%d mq2=%d/%d temp=%.1f/%.1f hum=%.0f/%.0f\n",
            warn, danger, mq2Warn, mq2Danger, tempWarn, tempDanger, humWarn, humDanger
        );
        publishConfigAck(
            v, "invalid",
            gCfg->warn, gCfg->danger, gCfg->mq2Warn, gCfg->mq2Danger,
            gCfg->tempWarn, gCfg->tempDanger, gCfg->humWarn, gCfg->humDanger
        );
        return;
    }

    if (v <= gCfg->cfgVersion) {
        Serial.printf("[MQTT] Ignored stale config v=%d (current=%d)\n", v, gCfg->cfgVersion);
        publishConfigAck(
            v, "stale",
            gCfg->warn, gCfg->danger, gCfg->mq2Warn, gCfg->mq2Danger,
            gCfg->tempWarn, gCfg->tempDanger, gCfg->humWarn, gCfg->humDanger
        );
        return;
    }

    gCfg->warn = warn;
    gCfg->danger = danger;
    gCfg->mq2Warn = mq2Warn;
    gCfg->mq2Danger = mq2Danger;
    gCfg->tempWarn = tempWarn;
    gCfg->tempDanger = tempDanger;
    gCfg->humWarn = humWarn;
    gCfg->humDanger = humDanger;
    gCfg->cfgVersion = v;
    configStoreSaveThresholds(warn, danger, mq2Warn, mq2Danger, tempWarn, tempDanger, humWarn, humDanger, v);

    if (gOnStateChanged) {
        gOnStateChanged(*gCfg);
    }

    publishConfigAck(v, "ok", warn, danger, mq2Warn, mq2Danger, tempWarn, tempDanger, humWarn, humDanger);
}

static void onMqttMessage(char* topic, byte* payload, unsigned int length) {
    String t(topic);
    if (t == topicCmd) {
        handleCmdMessage(payload, length);
    } else if (t == topicConfig) {
        handleConfigMessage(payload, length);
    }
}

void mqttClientBegin(DeviceConfig* sharedCfg, ConfigChangedCallback onStateChanged) {
    gCfg = sharedCfg;
    gOnStateChanged = onStateChanged;

    String base = String(MQTT_TOPIC_PREFIX) + "/" + String(DEVICE_ID) + "/";
    topicTelemetry = base + "telemetry";
    topicStatus = base + "status";
    topicCmd = base + "cmd";
    topicAck = base + "ack";
    topicConfig = base + "config";
    topicConfigAck = base + "config_ack";

    wifiClient.setTimeout(3);
    mqtt.setServer(MQTT_HOST, MQTT_PORT);
    mqtt.setBufferSize(768);
    mqtt.setKeepAlive(30);
    mqtt.setSocketTimeout(5);
    mqtt.setCallback(onMqttMessage);
}

void mqttPublishStatusOnline() {
    if (!mqtt.connected()) return;
    JsonDocument doc;
    doc["online"] = true;
    doc["fw"] = FW_VERSION;
    doc["token"] = DEVICE_TOKEN;

    char buf[256];
    serializeJson(doc, buf, sizeof(buf));
    mqtt.publish(topicStatus.c_str(), buf, true);
}

static void tryReconnectMqtt() {
    if (WiFi.status() != WL_CONNECTED) return;

    unsigned long now = millis();
    if (now < nextMqttRetryMs) return;

    Serial.printf("[MQTT] Connecting to %s:%d as %s...\n", MQTT_HOST, MQTT_PORT, DEVICE_ID);
    const char* lwtPayload = "{\"online\":false}";

    bool ok = mqtt.connect(
        DEVICE_ID,
        MQTT_USER,
        MQTT_PASS,
        topicStatus.c_str(),
        1,     // QoS 1
        true,  // Retained LWT
        lwtPayload
    );

    if (ok) {
        Serial.println("[MQTT] Connected");
        mqttBackoffMs = 1000;
        nextMqttRetryMs = 0;
        mqttPublishStatusOnline();
        mqtt.subscribe(topicCmd.c_str(), 1);
        mqtt.subscribe(topicConfig.c_str(), 1);
    } else {
        Serial.printf("[MQTT] Connect failed (rc=%d), retry in %lu ms\n", mqtt.state(), mqttBackoffMs);
        nextMqttRetryMs = now + mqttBackoffMs;
        mqttBackoffMs = min(mqttBackoffMs * 2UL, MQTT_RETRY_MAX_MS);
    }
}

void mqttClientLoop() {
    if (!mqtt.connected()) {
        tryReconnectMqtt();
    } else {
        mqtt.loop();
    }
}

bool mqttClientConnected() {
    return mqtt.connected();
}

void mqttPublishTelemetry(const SensorReading& reading, const DeviceConfig& cfg, const ControlOutputs& out) {
    // Section 6.2: if MQTT is disconnected, skip publishing without queueing
    if (!mqtt.connected()) return;

    time_t epoch = time(nullptr);
    long ts = (epoch > 1700000000L) ? static_cast<long>(epoch) : 0L;

    JsonDocument doc;
    doc["ts"] = ts;
    doc["gas"] = reading.gas;
    doc["mq2"] = reading.mq2;
    if (reading.dhtValid) {
        doc["temp"] = serialized(String(reading.temp, 1));
        doc["hum"] = serialized(String(reading.hum, 0));
    } else {
        doc["temp"] = nullptr;
        doc["hum"] = nullptr;
    }
    doc["mode"] = cfg.mode;
    doc["fan"] = out.fanOn;
    doc["buzzer"] = out.buzzerOn;
    doc["level"] = levelToString(out.level);
    doc["token"] = DEVICE_TOKEN;

    char buf[512];
    size_t n = serializeJson(doc, buf, sizeof(buf));
    if (!mqtt.publish(topicTelemetry.c_str(), buf, n)) {
        Serial.println("[MQTT] Telemetry publish failed");
    }
}
