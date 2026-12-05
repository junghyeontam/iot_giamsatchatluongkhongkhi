# Mô hình mô phỏng Wokwi — AirGuard IoT (v1.2) — Breadboard + Custom DC Fan

Thư mục `wokwi/` chứa toàn bộ sơ đồ mạch cắm trên **Breadboard 830 lỗ**, chip **Quạt hút DC 5V tự custom (có cánh quạt quay thật theo thời gian thực)** và firmware mô phỏng cho dự án **AirGuard IoT v1.2** — đúng 100% phần cứng dự án (**không có LED phụ, không có nút bấm/công tắc thừa**).

---

## 1. Danh sách file trong thư mục `wokwi/`

| File | Mục đích |
|---|---|
| `diagram.json` | Sơ đồ mạch hoàn chỉnh đấu nối qua **Breadboard 830 lỗ (`wokwi-breadboard`)**: ESP32, MQ-2, MQ-135, DHT22 (+ R 10k pull-up cắm trực tiếp breadboard), Buzzer (cắm trực tiếp breadboard), OLED SSD1306, Relay 1 kênh (nguồn 5V riêng, chung GND), và **Custom DC Exhaust Fan (`chip-dc-fan`)**. |
| `dc-fan.chip.json` | Định nghĩa chân (`VCC`, `GND`) và màn hình Framebuffer `96×112` của chip **Quạt hút DC tự custom**. |
| `dc-fan.chip.c` | Mã nguồn C (Wokwi Custom Chip API) phân tích mạch điện 2 dây của quạt DC (kiểm tra kín mạch `VCC=HIGH` & `GND=LOW`), mô phỏng quán tính tăng tốc (`0 → 2400 RPM`) / giảm tốc (`2400 → 0 RPM`) và vẽ hoạt ảnh **5 cánh quạt quay mượt thời gian thực** + thanh hiển thị RPM. |
| `sketch.ino` | Firmware mô phỏng gộp 1 file khớp 100% logic `firmware/esp32/` (median 10 mẫu, bù nhiệt/ẩm, hysteresis 4 kênh, post-purge quạt 5 giây, giao diện OLED SSD1306, lưu NVS `Preferences`, Wi-Fi `Wokwi-GUEST`, lệnh Serial Monitor). |
| `libraries.txt` | Danh sách 5 thư viện Arduino dùng trên Wokwi Web. |
| `wokwi.toml` | File cấu hình **Wokwi for VS Code** (đã khai báo `[[chip]] name = 'dc-fan'`). |
| `platformio.ini` | File cấu hình **PlatformIO** để build trong VS Code. |

---

## 2. Phân tích nguyên lý mạch & đấu nối trên Breadboard (`bb1`)

### 2.1 Phân bổ đường ray nguồn trên Breadboard 830 lỗ (`wokwi-breadboard`)
- **Ray trên (`tp` cam / `tn` đen)**: Đường **+3.3V** (từ `esp:3V3`) và **GND chung** — cấp cho **OLED SSD1306**, **DHT22** và **điện trở kéo lên 10kΩ**.
- **Ray dưới (`bp` đỏ / `bn` đen)**: Đường **+5V** (từ `esp:5V`) và **GND chung** (nối cầu trực tiếp với `tn` ở hai đầu breadboard) — cấp cho **MQ-2** và **MQ-135**.
- **Khối nguồn riêng cho Relay & Quạt (`vcc_fan`)**: Tách biệt hoàn toàn khỏi nguồn +5V của ESP32 theo đúng quy định an toàn trong `docs/hardware.md` Mục 2, nhưng **nối chung GND** vào ray `bb1:bn` trên breadboard.

### 2.2 Bảng đấu nối chi tiết (khớp `firmware/esp32/include/config.h`)

| Linh kiện | ID trên Wokwi | Kết nối trên Breadboard (`bb1`) | Chân ESP32 | Màu dây |
|---|---|---|---|---|
| **MQ-2** (rò rỉ gas) | `mq2` (`wokwi-gas-sensor`) | `AOUT` → cột `6t.a` (`6t.e` → ESP32), `VCC` → `bp.3` (+5V), `GND` → `tn.4` | **GPIO34** (`ADC1`) | Xanh lá (`green`) |
| **MQ-135** (khí/khói) | `mq135` (`wokwi-gas-sensor`) | `AOUT` → cột `10t.a` (`10t.e` → ESP32), `VCC` → `bp.6` (+5V), `GND` → `tn.7` | **GPIO35** (`ADC1`) | Xanh ngọc (`cyan`) |
| **Còi báo động** | `buzzer` (`wokwi-buzzer`) | Cắm trực tiếp vào **`16b.f`** (`-` → `bn.13`) và **`17b.f`** (`+` → ESP32) | **GPIO27** | Hồng tím (`magenta`) |
| **OLED SSD1306** | `oled` (`board-ssd1306`) | Cắm 4 dây vào 4 cột liền kề **`33t..36t`** (`GND/3V3/SCL/SDA`) | **GPIO21** (SDA) / **GPIO22** (SCL) | Xanh dương / Tím |
| **DHT11 → DHT22** | `dht11` (`wokwi-dht22`) | Cắm trực tiếp vào **`50t.a..53t.a`** (`VCC=50`, `SDA=51`, `GND=53`) | **GPIO4** (`51t.e` → ESP32) | Vàng (`gold`) |
| **Điện trở kéo lên 10kΩ** | `r_dht_pullup` (`10000Ω`) | Cắm trực tiếp nối **`51t.d`** (`SDA`) sang **`57t.d`** (`57t.b` → `tp.47` +3.3V) | Nối kéo lên 3.3V cho GPIO4 | Cam (`orange`) |
| **Relay quạt hút 1 kênh** | `relay_fan` (`wokwi-relay-module`) | `IN` qua cột **`59b.f`** (`59b.j` → ESP32), `GND` → `bn.49`, `VCC` & `COM` → nguồn riêng `vcc_fan` | **GPIO26** (Active-HIGH) | Xanh lá đậm (`limegreen`) |
| **Quạt hút DC 5V (Custom)** | `fan1` (`chip-dc-fan`) | `VCC` ← **`relay_fan:NO`**, `GND` → **`bb1:bn.50`** (chung GND) | Đóng/ngắt qua tiếp điểm Relay `NO` | Đỏ (`red`) / Đen (`black`) |

---

## 3. Phân tích thiết kế chip Quạt hút DC tự custom (`dc-fan.chip.c`)

1. **Nguyên lý mạch điện kín (2 dây `VCC`, `GND`)**:
   - Chân **`VCC`** dùng `INPUT_PULLDOWN`: khi tiếp điểm thường mở (`NO`) của Relay ngắt (hở mạch), `VCC` tự về `LOW` → quạt ngừng cấp điện. Khi GPIO26 xuất `HIGH`, cuộn hút Relay đóng `COM → NO`, cấp `+5V` từ nguồn riêng `vcc_fan` vào `fan1:VCC` (`HIGH`).
   - Chân **`GND`** dùng `INPUT_PULLUP`: quạt chỉ quay khi **đồng thời** `VCC == HIGH` **và** `GND == LOW` (khép kín vòng dòng điện về mass chung). Nếu hở dây mass khi có nguồn `VCC`, màn hình quạt sẽ hiển thị cảnh báo **`ERR: NO GND!`**.
2. **Động lực học & hoạt ảnh Framebuffer `96×112`**:
   - Mô phỏng quán tính cơ học thực tế: khi Relay đóng, tốc độ tăng mượt `0 → 2400 RPM` (~0.5 giây); khi Relay ngắt (sau khi hết 5 giây Post-Purge), cánh quạt quay chậm dần theo quán tính `2400 → 0 RPM` (~0.8 giây).
   - 5 cánh quạt khí động học quay mượt ở 20 FPS, viền vỏ chuyển xanh lá khi chạy (`ON  2400 RPM`) và xám khi dừng (`OFF    0 RPM`), đồng thời ghi log trạng thái ra **Chips Console**.

---

## 4. Hướng dẫn chạy trên Wokwi Web (`wokwi.com`)

Vì sơ đồ dùng **Custom Chip** cho Quạt hút (`dc-fan`), bạn chỉ cần làm đúng 5 bước sau (~1 phút):

1. Truy cập https://wokwi.com/projects/new/esp32.
2. **Tạo Custom Chip cho Quạt hút**:
   - Nhấn phím **`F1`** → gõ **`Add Custom Chip`** (hoặc bấm nút **`+`** màu xanh trên sơ đồ → cuộn xuống cuối chọn **`Custom Chip`**).
   - Nhập tên chip chính xác là **`dc-fan`**, chọn ngôn ngữ **`C`** → nhấn **Create Chip**.
   - Wokwi sẽ tạo 2 tab mới là **`dc-fan.chip.json`** và **`dc-fan.chip.c`**:
     - Dán toàn bộ nội dung `wokwi/dc-fan.chip.json` vào tab **`dc-fan.chip.json`**.
     - Dán toàn bộ nội dung `wokwi/dc-fan.chip.c` vào tab **`dc-fan.chip.c`**.
3. Mở tab **`diagram.json`** → xóa nội dung cũ → dán toàn bộ nội dung `wokwi/diagram.json`.
4. Mở tab **`sketch.ino`** → xóa nội dung cũ → dán toàn bộ nội dung `wokwi/sketch.ino`.
5. Mở **`Library Manager`** (hoặc tab **`libraries.txt`**) → thêm đủ 5 thư viện trong `wokwi/libraries.txt`:
   - `Adafruit SSD1306`
   - `Adafruit GFX Library`
   - `DHT sensor library for ESPx`
   - `PubSubClient`
   - `ArduinoJson`
6. Nhấn nút **Play (màu xanh)** để chạy mô phỏng!

### Chạy trong VS Code (PlatformIO + Wokwi CLI)
```powershell
cd wokwi
wokwi-cli chip compile dc-fan.chip.c -o dc-fan.chip.wasm
pio run
# Sau đó nhấn Ctrl+Shift+P -> "Wokwi: Start Simulator"
```

---

## 5. Kịch bản kiểm thử trực tiếp
1. **Bình thường (`NORMAL`)**: OLED hiện `OK | AUT`, Relay ngắt, **Quạt hút `fan1`** dừng (`OFF 0 RPM`), Buzzer tắt.
2. **Vượt ngưỡng `WARNING` (MQ-2 hoặc MQ-135 ≥ 300)**: Click vào cảm biến khí kéo thanh trượt lên ≥ 300 → OLED đảo nền cảnh báo, Relay đóng `COM → NO`, **Quạt hút `fan1` tăng tốc quay vù vù lên `2400 RPM` (`ON 2400 RPM`)**!
3. **Vượt ngưỡng `DANGER` (MQ-135 ≥ 400 hoặc MQ-2 ≥ 500)**: Quạt tiếp tục quay hết tốc độ + **Còi Buzzer** trên breadboard hú 2 âm cảnh báo.
4. **Hạ khí về an toàn (< 290)**: Còi tắt ngay, **Quạt hút vẫn tiếp tục quay thêm 5 giây (Post-Purge)** rồi Relay mới ngắt và cánh quạt giảm tốc dần theo quán tính về `0 RPM`.
5. **Điều khiển thủ công qua Serial Monitor**: Gõ `mode manual`, `fan on`, `fan off`, `buzzer on`, `buzzer off`, `mode auto`, `status`, `reset` ngay trong ô nhập của Serial Monitor.
