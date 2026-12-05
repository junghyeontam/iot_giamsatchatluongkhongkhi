#pragma once

#include <Arduino.h>
#include "config_store.h"
#include "control.h"
#include "sensors.h"

typedef void (*ConfigChangedCallback)(const DeviceConfig& cfg);

void mqttClientBegin(DeviceConfig* sharedCfg, ConfigChangedCallback onStateChanged);
void mqttClientLoop();
bool mqttClientConnected();
void mqttPublishTelemetry(const SensorReading& reading, const DeviceConfig& cfg, const ControlOutputs& out);
void mqttPublishStatusOnline();
