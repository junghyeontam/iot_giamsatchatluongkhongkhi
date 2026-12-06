#include "../include/sensors.h"
#include "../include/config.h"

#include <DHT.h>

static DHT dht(PIN_DHT11, DHT11);
static unsigned long lastDhtReadMs = 0;
static float cachedTemp = 25.0f;
static float cachedHum = 60.0f;
static bool hasValidDht = false;
static int dhtConsecFails = 0;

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

void sensorsBegin() {
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_MQ135, ADC_11db);
    analogSetPinAttenuation(PIN_MQ2, ADC_11db);
    pinMode(PIN_MQ135, INPUT);
    pinMode(PIN_MQ2, INPUT);
    dht.begin();
}

static int readMedianCompensated(uint8_t pin, float temp, float hum, bool dhtValid) {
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

    float compensated = static_cast<float>(medianRaw);
    if (dhtValid) {
        float factor = 1.0f + 0.005f * (temp - 20.0f) + 0.002f * (hum - 33.0f);
        if (factor < 0.7f) factor = 0.7f;
        if (factor > 1.3f) factor = 1.3f;
        compensated = static_cast<float>(medianRaw) / factor;
    }

    return compensated < 0.0f ? 0 : static_cast<int>(compensated + 0.5f);
}

SensorReading sensorsRead() {
    SensorReading out;

    // 1. Read DHT11 respecting DHT_MIN_INTERVAL_MS (2000 ms), invalidate after consecutive failures
    unsigned long now = millis();
    if (lastDhtReadMs == 0 || (now - lastDhtReadMs >= DHT_MIN_INTERVAL_MS)) {
        float t = dht.readTemperature();
        float h = dht.readHumidity();
        lastDhtReadMs = now;
        if (!isnan(t) && !isnan(h) && h >= 0.0f && h <= 100.0f) {
            cachedTemp = t;
            cachedHum = h;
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

    // 2. Read MQ135 (GPIO35) and MQ2 (GPIO34): fast 10-sample median + temp/hum compensation (zero lag)
    out.gas = readMedianCompensated(PIN_MQ135, cachedTemp, cachedHum, hasValidDht);
    out.mq2 = readMedianCompensated(PIN_MQ2, cachedTemp, cachedHum, hasValidDht);
    return out;
}
