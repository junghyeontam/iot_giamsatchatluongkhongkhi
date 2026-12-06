#pragma once

// AirGuard IoT - Firmware Constants (Sections 4 & 5 of spec.md)
#define FW_VERSION              "1.2.0"

// GPIO Pin Mapping (matches real hardware wiring)
// Note: MQ2 & MQ135 MUST use ADC1 (GPIO32-39) because ADC2 is unavailable while Wi-Fi is active.
#define PIN_MQ2                 34
#define PIN_MQ135               35
#define PIN_DHT11               4
#define PIN_RELAY_FAN           26
#define PIN_BUZZER              27
#define BUZZER_FREQ_HZ          3200
#define PIN_OLED_SDA            21
#define PIN_OLED_SCL            22

// Set to 1 if your relay module is active-LOW
#define RELAY_ACTIVE_LOW        0

// OLED SSD1306 (128x64 I2C)
#define OLED_WIDTH              128
#define OLED_HEIGHT             64
#define OLED_I2C_ADDR           0x3C

// LAN Mosquitto broker (Section 3 & 7)
#define MQTT_HOST               "192.168.34.5"
#define MQTT_PORT               1883
#define MQTT_TOPIC_PREFIX       "airguard"

// Timing & Sensor Constants (Fast realtime response)
#define SENSOR_POLL_INTERVAL_MS 1000UL
#define TELEMETRY_INTERVAL_MS   2000UL
#define SENSOR_SAMPLE_COUNT     10
#define DHT_MIN_INTERVAL_MS     2000UL
#define DHT_MAX_CONSEC_FAILS    5

// Default thresholds (overridden by NVS / server retained config)
#define GAS_WARN                300
#define GAS_DANGER              400
#define MQ2_WARN                300
#define MQ2_DANGER              500
#define GAS_CLEAR_OFFSET        20
#define FAN_POST_PURGE_MS       5000UL

#define TEMP_WARN               35.0f
#define TEMP_DANGER             45.0f
#define TEMP_CLEAR_OFFSET       2.0f
#define HUM_WARN                85.0f
#define HUM_DANGER              95.0f
#define HUM_CLEAR_OFFSET        5.0f

// Reconnect & Startup Constants
#define WIFI_RETRY_MAX_MS       30000UL
#define MQTT_RETRY_MAX_MS       30000UL
#define WARMUP_MS               0UL
#define CONFIG_WAIT_MS          1500UL

// NTP Servers (UTC epoch seconds; backend & dashboard handle VN UTC+7 display)
#define NTP_SERVER_1            "pool.ntp.org"
#define NTP_SERVER_2            "time.nist.gov"
