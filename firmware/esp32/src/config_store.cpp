#include "../include/config_store.h"
#include "../include/config.h"

#include <Preferences.h>

static Preferences prefs;
static const char* NVS_NAMESPACE = "airguard";

void configStoreBegin() {
    prefs.begin(NVS_NAMESPACE, false);
}

DeviceConfig configStoreLoad() {
    DeviceConfig cfg;
    cfg.mode = prefs.getString("mode", "auto");
    if (cfg.mode != "auto" && cfg.mode != "manual") {
        cfg.mode = "auto";
    }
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

    // Fallback to config.h defaults if NVS data is corrupted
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
    if (cfg.cfgVersion < 0) {
        cfg.cfgVersion = 0;
    }

    Serial.printf(
        "[NVS] Loaded: mode=%s fan=%d buzzer=%d warn=%d danger=%d mq2=%d/%d temp=%.1f/%.1f hum=%.0f/%.0f v=%d\n",
        cfg.mode.c_str(),
        cfg.fan ? 1 : 0,
        cfg.buzzer ? 1 : 0,
        cfg.warn,
        cfg.danger,
        cfg.mq2Warn,
        cfg.mq2Danger,
        cfg.tempWarn,
        cfg.tempDanger,
        cfg.humWarn,
        cfg.humDanger,
        cfg.cfgVersion
    );
    return cfg;
}

void configStoreSaveModeFan(const String& mode, bool fan, bool buzzer) {
    prefs.putString("mode", mode);
    prefs.putBool("fan", fan);
    prefs.putBool("buzzer", buzzer);
    Serial.printf("[NVS] Saved mode=%s fan=%d buzzer=%d\n", mode.c_str(), fan ? 1 : 0, buzzer ? 1 : 0);
}

void configStoreSaveThresholds(
    int warn,
    int danger,
    int mq2Warn,
    int mq2Danger,
    float tempWarn,
    float tempDanger,
    float humWarn,
    float humDanger,
    int cfgVersion
) {
    prefs.putInt("warn", warn);
    prefs.putInt("danger", danger);
    prefs.putInt("mq2Warn", mq2Warn);
    prefs.putInt("mq2Danger", mq2Danger);
    prefs.putFloat("tempWarn", tempWarn);
    prefs.putFloat("tempDanger", tempDanger);
    prefs.putFloat("humWarn", humWarn);
    prefs.putFloat("humDanger", humDanger);
    prefs.putInt("cfgVersion", cfgVersion);
    Serial.printf(
        "[NVS] Saved thresholds warn=%d danger=%d mq2=%d/%d temp=%.1f/%.1f hum=%.0f/%.0f v=%d\n",
        warn, danger, mq2Warn, mq2Danger, tempWarn, tempDanger, humWarn, humDanger, cfgVersion
    );
}
