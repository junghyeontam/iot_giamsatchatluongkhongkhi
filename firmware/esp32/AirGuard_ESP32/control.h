#pragma once

#include <Arduino.h>

enum AirLevel {
    LEVEL_NORMAL = 0,
    LEVEL_WARNING = 1,
    LEVEL_DANGER = 2
};

struct ControlOutputs {
    AirLevel level;
    bool fanOn;
    bool buzzerOn;
};

void controlBegin();
void controlResetPostPurge();
const char* levelToString(AirLevel level);
AirLevel evaluateLevelHysteresis(AirLevel current, int gas, int warn, int danger);
AirLevel evaluateFloatLevelHysteresis(AirLevel current, float val, float warn, float danger, float clearOffset);
ControlOutputs controlApply(
    AirLevel gasLevel,
    AirLevel dhtLevel,
    const String& mode,
    bool manualFan,
    bool manualBuzzer,
    bool inWarmup
);
