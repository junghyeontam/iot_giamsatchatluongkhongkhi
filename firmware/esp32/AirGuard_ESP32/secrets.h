#pragma once

// NEVER commit secrets.h (excluded by .gitignore per Section 3 of spec.md).

#define WIFI_SSID       "TT78-P304"
#define WIFI_PASS       "tingtong78t"

// Device identity & token
#define DEVICE_ID       "esp32-01"
#define DEVICE_TOKEN    "U0f_PVSV337H0z6rFYhjks7MburyGN5AXhcwJnTy-Q8"

// Mosquitto broker credentials (username = DEVICE_ID per mqtt/acl.txt)
#define MQTT_USER       DEVICE_ID
#define MQTT_PASS       "123456789"
