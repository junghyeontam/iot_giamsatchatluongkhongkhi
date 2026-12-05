# Mô hình mô phỏng Wokwi — AirGuard IoT (v1.2)

Thư mục `wokwi/` chứa đầy đủ sơ đồ mạch và mã nguồn mô phỏng hệ thống **AirGuard IoT** trên nền tảng **Wokwi**, khớp 100% chân GPIO, quy ước màu dây và logic điều khiển với `docs/hardware.md` và `firmware/esp32/`.

---

## 1. Danh sách file trong thư mục

| File | Mục đích |
|---|---|
| `diagram.json` | Sơ đồ mạch Wokwi hoàn chỉnh (ESP32, MQ-2, MQ-135, DHT22/DHT11 + R 10k pull-up, OLED SSD1306, Relay 1 kênh + nguồn 5V riêng + công tắc bảo vệ + tải quạt, Buzzer + LED cảnh báo, chú thích đầy đủ). |
| `sketch.ino` | Firmware mô phỏng gộp 1 file chạy ngay trên Wokwi (giữ nguyên toàn bộ logic median 10 mẫu, bù nhiệt/ẩm, hysteresis 4 kênh, post-purge quạt 5s, giao diện OLED SSD1306, NVS `Preferences`, Wi-Fi `Wokwi-GUEST`, tùy chọn MQTT và bộ lệnh Serial Monitor). |
| `libraries.txt` | Danh sách thư viện Arduino để dán vào tab `libraries.txt` trên Wokwi Web. |
| `wokwi.toml` | File cấu hình cho tiện ích **Wokwi for VS Code**. |
| `platformio.ini` | File cấu hình **PlatformIO** nếu muốn biên dịch và chạy trực tiếp trong VS Code. |

---

## 2. Sơ đồ đấu nối chân GPIO (khớp `firmware/esp32/include/config.h`)

| Linh kiện | ID trên Wokwi | Chân ESP32 | Màu dây | Ghi chú kỹ thuật |
|---|---|---|---|---|
| **MQ-2** (rò rỉ gas) | `mq2` (`wokwi-gas-sensor`) | **GPIO34** (`ADC1`) | Xanh lá (`green`) | Nguồn 5V (`red`), chung GND (`black`). Mạch thật cần cầu chia áp R1=10kΩ / R2=20kΩ xuống ≤ 3.3V. |
| **MQ-135** (khí/khói) | `mq135` (`wokwi-gas-sensor`) | **GPIO35** (`ADC1`) | Xanh ngọc (`cyan`) | Nguồn 5V (`red`), chung GND (`black`). Mạch thật cần cầu chia áp R1=10kΩ / R2=20kΩ xuống ≤ 3.3V. |
| **DHT11** (nhiệt/ẩm) | `dht11` (`wokwi-dht22`) | **GPIO4** | Vàng (`gold`) | Nguồn 3.3V (`orange`), có điện trở kéo lên `r_dht_pullup` **10kΩ** nối lên 3.3V. |
| **OLED SSD1306** (128×64) | `oled` (`board-ssd1306`) | **GPIO21** (SDA) / **GPIO22** (SCL) | Xanh dương / Tím | Chuẩn I2C, địa chỉ `0x3C`, nguồn 3.3V (`orange`). |
| **Relay quạt hút** | `relay_fan` (`wokwi-relay-module`) | **GPIO26** (`IN`) | Xanh lá đậm (`limegreen`) | Active-HIGH (`transistor: "npn"`). Cấp nguồn **5V riêng** (`vcc_fan`), nối **chung GND** với ESP32. |
| **Công tắc/CB nguồn quạt** | `sw_fan_pwr` (`wokwi-slide-switch`) | Mắc nối tiếp `vcc_fan` → `COM` | Đỏ (`red`) | Mô phỏng aptomat/cầu chì bảo vệ nhánh nguồn quạt theo `docs/hardware.md`. Gạt trái = đóng nguồn (mặc định), gạt phải = ngắt nguồn quạt. |
| **Tải quạt hút** | `led_fan_on` (NO) & `led_fan_idle` (NC) | Qua tiếp điểm `NO`/`NC` + R 220Ω | Xanh lá / Vàng | LED xanh (`FAN ON`) sáng khi quạt chạy; LED vàng (`FAN OFF`) sáng khi quạt dừng. |
| **Còi báo động + LED** | `buzzer` + `led_alarm` + `r_alarm` (220Ω) | **GPIO27** | Hồng tím (`magenta`) | Phát âm thanh còi 2 tần số qua `tone()` đồng thời bật LED đỏ `ALARM`. Mạch thật kích qua NPN 2N2222 + diode 1N4148. |

---

## 3. Khác biệt có chủ đích giữa mô phỏng Wokwi và mạch thực tế

1. **Cảm biến DHT11 → `wokwi-dht22`**: Wokwi chỉ cung cấp linh kiện `wokwi-dht22` (giao thức 16-bit), do đó `sketch.ino` dùng thư viện `DHTesp` ở chế độ `DHTesp::DHT22` để đọc nhiệt/ẩm chính xác trên ESP32.
2. **Cầu chia áp MQ-2 / MQ-135**: Wokwi không mô phỏng chia áp analog bằng mạng điện trở thụ động (`wokwi-resistor`), nên chân `AOUT` nối trực tiếp vào `GPIO34` / `GPIO35` để `analogRead()` hoạt động; đồng thời `sketch.ino` bật sẵn `WOKWI_SCALE_ADC = 1` (quy đổi dải `0..4095` về `0..800`) để bạn kéo thanh trượt cảm biến đi mượt qua đầy đủ 3 vùng `NORMAL (<300)` → `WARNING (300..399/499)` → `DANGER (≥400/500)`. Trên sơ đồ vẫn có ghi chú cầu chia áp `R1=10k / R2=20k` cho mạch thật.
3. **Quạt hút DC**: Wokwi chưa có linh kiện quạt DC gốc nên tải quạt sau tiếp điểm Relay `NO` được thể hiện trực quan bằng cặp đèn `FAN ON` (xanh lá, tiếp điểm `NO`) và `FAN OFF` (vàng, tiếp điểm `NC`) kèm nguồn riêng `vcc_fan` và công tắc bảo vệ `sw_fan_pwr`.
4. **Còi báo động (`wokwi-buzzer`)**: Wokwi mô phỏng piezo thụ động nên `sketch.ino` dùng `tone()` tạo âm còi báo động thực tế (thay vì `digitalWrite(HIGH)` chỉ tạo 1 tiếng tách) và mắc song song LED đỏ `ALARM` để quan sát ngay cả khi tắt loa.

---

## 4. Hướng dẫn chạy mô phỏng

### Cách A — Chạy nhanh trên trình duyệt (khuyên dùng, không cần cài đặt)

1. Truy cập https://wokwi.com/projects/new/esp32.
2. Mở tab **`diagram.json`** → xóa nội dung cũ → dán toàn bộ nội dung file `wokwi/diagram.json`.
3. Mở tab **`sketch.ino`** → xóa nội dung cũ → dán toàn bộ nội dung file `wokwi/sketch.ino`.
4. Mở tab **`Library Manager`** → bấm **`+`** và thêm 5 thư viện (hoặc tạo/dán vào tab **`libraries.txt`**):
   - `Adafruit SSD1306`
   - `Adafruit GFX Library`
   - `DHT sensor library for ESPx`
   - `PubSubClient`
   - `ArduinoJson`
5. Nhấn nút **Play (màu xanh)** để chạy mô phỏng!

### Cách B — Chạy ngay trong VS Code (PlatformIO + Wokwi for VS Code)

1. Cài 2 extension trong VS Code: **PlatformIO IDE** và **Wokwi Simulator**.
2. Mở thư mục `wokwi/` trong VS Code (hoặc chạy `pio run -d wokwi`).
3. Nhấn `Ctrl + Shift + P` → chọn **`Wokwi: Start Simulator`**.

---

## 5. Kịch bản kiểm thử trực tiếp trên Wokwi

1. **Trạng thái bình thường (`NORMAL`)**:
   - Ban đầu `MQ2 ~150`, `MQ135 ~180`, `T = 28°C`, `H = 62%`.
   - OLED hiển thị `OK | AUT`, đèn `FAN OFF` (vàng) sáng, `FAN ON` và `ALARM` tắt.
2. **Thử cảnh báo khí gas (`WARNING` → `DANGER` → `Post-Purge 5s`)**:
   - Click vào cảm biến **MQ-2** (hoặc **MQ-135**) trên sơ đồ và kéo thanh trượt `ppm` tăng dần:
     - Vượt **300 (`WARNING`)**: OLED đảo nền cảnh báo, Relay đóng tiếp điểm `NO`, đèn **`FAN ON` (xanh lá)** sáng.
     - Vượt **400 (MQ-135)** hoặc **500 (MQ-2) (`DANGER`)**: Còi hú + đèn **`ALARM` (đỏ)** sáng + quạt tiếp tục chạy.
     - Kéo thanh trượt về mức thấp (< 290): còi tắt ngay, nhưng **quạt vẫn chạy thêm 5 giây (Post-Purge)** rồi mới tự tắt!
3. **Thử cảnh báo nhiệt độ / độ ẩm (DHT)**:
   - Click vào cảm biến **DHT22** và kéo `Temperature ≥ 35°C` hoặc `Humidity ≥ 85%`: OLED báo `HIGH TEMP!` / `HIGH HUM!` và còi báo động kích hoạt (quạt không bật vì chỉ bật theo gas/khói đúng logic `control.cpp`).
4. **Thử điều khiển thủ công qua Serial Monitor (giả lập Dashboard)**:
   - Gõ các lệnh sau vào ô nhập ở dưới cùng **Serial Monitor**:
     ```text
     status
     mode manual
     fan on
     buzzer on
     fan off
     buzzer off
     mode auto
     thresh mq2 250 450
     reset
     ```
5. **Thử công tắc an toàn nguồn quạt (`sw_fan_pwr`)**:
   - Khi đèn `FAN ON` đang sáng, click gạt công tắc `sw_fan_pwr` sang phải → mạch tải quạt bị ngắt nguồn hoàn toàn trong khi ESP32 vẫn hoạt động bình thường.
