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

Thiet lap truoc khi nap code:
1. Sao chep include/secrets.h.example thanh include/secrets.h va dien:
   WIFI_SSID, WIFI_PASS, DEVICE_ID, DEVICE_TOKEN, MQTT_PASS.
   (KHONG commit include/secrets.h)
2. Sua MQTT_HOST trong include/config.h thanh dia chi IP LAN cua may chay Mosquitto.
3. Neu module relay kich muc thap (Active LOW), doi RELAY_ACTIVE_LOW thanh 1 trong include/config.h.
4. Bien dich va nap:
   - PlatformIO: cau hinh board = esp32dev, framework = arduino, dat include/ va src/ nhu cau truc repo.
   - Arduino IDE: sao chep cac file trong include/ vao cung thu muc voi src/main.ino (doi ten thu muc sketch thanh main) roi nap cho ESP32 Dev Module.

Luu y an toan phan cung (xem them docs/hardware.md):
- Ca MQ-135 va MQ-2 phai noi qua mach chia ap xuong <= 3.3V vao ADC1 (GPIO34, GPIO35).
- Nguon quat va relay tach rieng voi nguon ESP32, chung GND, co cau chi bao ve.
- Khong de MQ-135/MQ-2 trong hop kin hoac doi dien truc tiep voi luong gio quat.
