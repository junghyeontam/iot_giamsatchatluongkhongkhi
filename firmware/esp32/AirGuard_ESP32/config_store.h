#pragma once

#include <Arduino.h>

struct DeviceConfig {
    String mode;       // "auto" or "manual"
    bool fan;          // saved manual fan state
    bool buzzer;       // saved manual buzzer state
    int warn;          // MQ-135 warning threshold
    int danger;        // MQ-135 danger threshold
    int mq2Warn;       // MQ-2 gas leak warning threshold
    int mq2Danger;     // MQ-2 gas leak danger threshold
    float tempWarn;    // DHT11 temperature warning threshold (C)
    float tempDanger;  // DHT11 temperature danger threshold (C)
    float humWarn;     // DHT11 humidity warning threshold (%)
    float humDanger;   // DHT11 humidity danger threshold (%)
    int cfgVersion;    // last applied config version
};

void configStoreBegin();
DeviceConfig configStoreLoad();
void configStoreSaveModeFan(const String& mode, bool fan, bool buzzer);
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
);
