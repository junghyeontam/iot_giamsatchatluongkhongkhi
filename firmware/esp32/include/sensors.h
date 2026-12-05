#pragma once

#include <Arduino.h>

struct SensorReading {
    int gas;   // MQ-135 (general air quality & smoke)
    int mq2;   // MQ-2 (flammable gas leak)
    float temp;
    float hum;
    bool dhtValid;
};

void sensorsBegin();
SensorReading sensorsRead();
