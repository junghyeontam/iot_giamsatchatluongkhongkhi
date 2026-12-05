#include "../include/control.h"
#include "../include/config.h"

static void writeRelay(bool on) {
#if RELAY_ACTIVE_LOW
    digitalWrite(PIN_RELAY_FAN, on ? LOW : HIGH);
#else
    digitalWrite(PIN_RELAY_FAN, on ? HIGH : LOW);
#endif
}

static bool buzzerToneActive = false;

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

static bool fanPostPurgeActive = false;
static unsigned long fanSafeSinceMs = 0;
static bool prevGasTriggered = false;

void controlResetPostPurge() {
    fanPostPurgeActive = false;
    prevGasTriggered = false;
    fanSafeSinceMs = 0;
}

void controlBegin() {
    pinMode(PIN_RELAY_FAN, OUTPUT);
    pinMode(PIN_BUZZER, OUTPUT);
    controlResetPostPurge();
    writeRelay(false);
    writeBuzzer(false);
}

const char* levelToString(AirLevel level) {
    switch (level) {
        case LEVEL_WARNING:
            return "warning";
        case LEVEL_DANGER:
            return "danger";
        default:
            return "normal";
    }
}

// Section 6.3: Hysteresis level calculation (bounded so small/tight thresholds never stick)
AirLevel evaluateFloatLevelHysteresis(AirLevel current, float val, float warn, float danger, float clearOffset) {
    float effOffset = clearOffset;
    float maxByWarn = warn * 0.25f;
    float maxByGap = (danger - warn) * 0.5f;
    if (maxByWarn < effOffset) effOffset = maxByWarn;
    if (maxByGap < effOffset) effOffset = maxByGap;
    if (effOffset < 0.0f) effOffset = 0.0f;

    if (val >= danger) {
        return LEVEL_DANGER;
    }

    if (current == LEVEL_DANGER) {
        if (val < danger - effOffset) {
            if (val < warn - effOffset) {
                return LEVEL_NORMAL;
            }
            return LEVEL_WARNING;
        }
        return LEVEL_DANGER;
    }

    if (current == LEVEL_WARNING) {
        if (val < warn - effOffset) {
            return LEVEL_NORMAL;
        }
        return LEVEL_WARNING;
    }

    if (val >= warn) {
        return LEVEL_WARNING;
    }
    return LEVEL_NORMAL;
}

AirLevel evaluateLevelHysteresis(AirLevel current, int gas, int warn, int danger) {
    return evaluateFloatLevelHysteresis(
        current,
        static_cast<float>(gas),
        static_cast<float>(warn),
        static_cast<float>(danger),
        static_cast<float>(GAS_CLEAR_OFFSET)
    );
}

// Control table:
// - Manual: user has full control over fan and buzzer even if alert hasn't cleared.
// - Auto:
//   * Fan turns ON ONLY when MQ-2 or MQ-135 exceeds threshold (WARNING/DANGER).
//   * Buzzer turns ON when MQ-2/MQ-135 reaches DANGER OR when DHT11 (temp/hum) exceeds threshold (>= WARNING).
ControlOutputs controlApply(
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
    writeBuzzer(out.buzzerOn);
    return out;
}
