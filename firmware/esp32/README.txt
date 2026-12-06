AirGuard IoT - Firmware ESP32 (v1.2.0 — MQ-135 + MQ-2 + DHT11)
===============================================================

Thu vien can cai dat (Arduino IDE Library Manager hoac PlatformIO):
- PubSubClient (Nick O'Leary)
- ArduinoJson (v7)
- Adafruit SSD1306 + Adafruit GFX Library
- DHT sensor library (Adafruit)
- Preferences (tich hop san trong ESP32 Arduino Core)
- WiFi + time.h (tich hop san trong ESP32 Arduino Core)

So do chan GPIO mac dinh (include/config.h):
- MQ-2   (ro ri gas):  GPIO34 (ADC1, qua mach chia ap <= 3.3V)
- MQ-135 (khi & khoi): GPIO35 (ADC1, qua mach chia ap <= 3.3V)
- DHT11  (nhiet/am):   GPIO4
- Relay quat hut:      GPIO26
- Coi bao dong:        GPIO27
- OLED SSD1306 (I2C):  SDA=GPIO21, SCL=GPIO22 (dia chi 0x3C)

Thiet lap truoc khi nap code (Arduino IDE):
1. Mo truc tiep file: AirGuard_ESP32/AirGuard_ESP32.ino bang Arduino IDE 2.x.
2. Kiem tra file AirGuard_ESP32/secrets.h (hoac sao chep tu secrets.h.example) va dien:
   WIFI_SSID, WIFI_PASS, DEVICE_ID, DEVICE_TOKEN, MQTT_PASS.
3. Sua MQTT_HOST trong AirGuard_ESP32/config.h thanh dia chi IP LAN cua may chay Mosquitto.
4. Neu module relay kich muc thap (Active LOW), doi RELAY_ACTIVE_LOW thanh 1 trong config.h.
5. Chon Board: ESP32 Dev Module, chon dung cong COM, bam Upload.

Luu y an toan phan cung (xem them docs/hardware.md):
- Ca MQ-135 va MQ-2 phai noi qua mach chia ap xuong <= 3.3V vao ADC1 (GPIO34, GPIO35).
- Nguon quat va relay tach rieng voi nguon ESP32, chung GND, co cau chi bao ve.
- Khong de MQ-135/MQ-2 trong hop kin hoac doi dien truc tiep voi luong gio quat.
