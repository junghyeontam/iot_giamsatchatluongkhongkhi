# AirGuard IoT — Hệ thống Giám sát Chất lượng Không khí & Cảnh báo Khí độc Thời gian thực

Hệ thống IoT hoàn chỉnh giám sát chất lượng không khí (**MQ-135**), phát hiện rò rỉ khí gas/khói (**MQ-2**), nhiệt độ và độ ẩm (**DHT11**) dựa trên **ESP32**, giao tiếp qua **MQTT (Eclipse Mosquitto)**, xử lý và lưu trữ bằng **FastAPI + SQL Server**, giao diện quản trị **Web Dashboard thời gian thực (WebSocket)** và **Telegram Bot tương tác 2 chiều**.

---

## 1. Tính năng nổi bật

- **Đo đạc đa cảm biến & lọc nhiễu trên ESP32:**
  - Lọc trung vị 10 mẫu (Median Filter) cho MQ-135 và MQ-2, kết hợp bù nhiệt độ/độ ẩm từ DHT11.
  - Hiển thị trực tiếp thông số & trạng thái trên màn hình **OLED SSD1306 128×64**.
- **Điều khiển tự động thông minh (Hysteresis + Chạy bù quạt 5 giây):**
  - Khoảng trễ xả **Hysteresis** (`GAS_CLEAR_OFFSET = 20`, tự co an toàn theo biên độ ngưỡng) chống đóng cắt relay liên tục.
  - **Quạt hút (Relay)** tự bật khi MQ-135 hoặc MQ-2 đạt mức `WARNING`/`DANGER`, và tiếp tục **chạy bù 5 giây** sau khi khí tụt về mức an toàn (`NORMAL`) rồi mới tự tắt.
  - **Còi thụ động (Passive Buzzer)** phát âm thanh tần số cao (`3200 Hz` qua `tone()`) khi khí gas đạt mức `DANGER` hoặc Nhiệt độ/Độ ẩm vượt ngưỡng.
  - Hỗ trợ chuyển chế độ **AUTO / MANUAL** và điều khiển bật/tắt quạt, còi từ xa (có đồng bộ phản hồi `ACK`).
- **Backend FastAPI + SQL Server + WebSocket:**
  - Lưu trữ lịch sử telemetry, vòng đời cảnh báo (debounce 3 mẫu an toàn mới đóng, nhắc lại mỗi 10 phút khi còn `DANGER`), lịch sử lệnh điều khiển và đồng bộ phiên bản cấu hình (`config_version`).
  - Phát hiện thiết bị mất kết nối (`Offline`) sau 30 giây không có bản tin.
  - Đẩy dữ liệu thời gian thực ra trình duyệt qua WebSocket (`telemetry`, `status`, `alert`, `command`, `config`, `system`).
- **Web Dashboard & Telegram Bot 2 chiều:**
  - Biểu đồ thời gian thực (Trực tiếp liên tục & lọc 5 phút – 24 giờ), tùy chỉnh ngưỡng động từ xa, xuất báo cáo CSV, quản lý thiết bị.
  - Telegram Bot gửi cảnh báo tức thì và cho phép điều khiển trực tiếp qua menu `/panel` hoặc lệnh nhanh (`/status`, `/auto`, `/fan on|off`, `/buzzer on|off`, `/set mq135|mq2|temp|hum <warn> <danger>`).

---

## 2. Cấu trúc thư mục

```text
.
├── backend/                # FastAPI Backend, MQTT Worker, Telegram Worker, Unit Tests (pytest)
│   ├── src/                # Mã nguồn API, Processing Rules, SQLAlchemy ORM, Workers
│   ├── tests/              # 34 bài kiểm thử tự động (pytest)
│   ├── .env.example        # Mẫu cấu hình biến môi trường (copy thành .env)
│   └── requirements.txt    # Danh sách thư viện Python
├── dashboard/              # Giao diện Web Dashboard (HTML/CSS/Vanilla JS + Chart.js)
├── db/                     # Script SQL khởi tạo & migration cho SQL Server (001 → 005)
├── firmware/esp32/         # Mã nguồn Firmware ESP32 (Arduino IDE / PlatformIO)
│   ├── include/            # config.h, secrets.h.example, sensors.h, control.h, mqtt_client.h, config_store.h
│   └── src/                # main.ino, sensors.cpp, control.cpp, mqtt_client.cpp, config_store.cpp
├── mqtt/                   # Cấu hình Mosquitto Broker (mosquitto.conf, acl.txt)
├── tools/                  # Công cụ mô phỏng ESP32 (simulate_esp32.py) không cần mạch thật
├── wokwi/                  # Cấu hình mô phỏng mạch trên Wokwi
├── docs/                   # Tài liệu đặc tả kỹ thuật, sơ đồ phần cứng, kết quả kiểm thử
├── docker-compose.yml      # Chạy Mosquitto MQTT Broker bằng Docker
└── start_airguard.ps1      # Script khởi động nhanh toàn bộ hệ thống trên Windows
```

---

## 3. Sơ đồ đấu nối phần cứng (ESP32 Dev Module)

| Linh kiện | Chân linh kiện | Chân ESP32 | Ghi chú |
| :--- | :--- | :--- | :--- |
| **MQ-135** (Chất lượng không khí) | AO / VCC / GND | **GPIO35** / 5V / GND | Dùng ADC1 (tương thích Wi-Fi) |
| **MQ-2** (Khí gas / Khói) | AO / VCC / GND | **GPIO34** / 5V / GND | Dùng ADC1 (tương thích Wi-Fi) |
| **DHT11** (Nhiệt độ & Độ ẩm) | DATA / VCC / GND | **GPIO4** / 3.3V / GND | Chu kỳ đọc tối thiểu 2 giây |
| **OLED SSD1306** (I2C 128×64) | SDA / SCL / VCC / GND | **GPIO21** / **GPIO22** / 3.3V / GND | Địa chỉ I2C `0x3C` |
| **Module Relay Quạt hút** | IN / VCC / GND | **GPIO26** / 5V / GND | Chỉnh `RELAY_ACTIVE_LOW` trong `config.h` |
| **Còi thụ động (Passive Buzzer)** | I/O (+) / GND (-) | **GPIO27** / GND | Phát xung `tone()` tần số `3200 Hz` |

> Chi tiết sơ đồ mạch và lưu ý nguồn xem thêm tại `docs/hardware.md`.

---

## 4. Yêu cầu môi trường (Prerequisites)

- **Python 3.11+**
- **Microsoft SQL Server** (Express / Developer) + **ODBC Driver 18 for SQL Server**
- **Docker Desktop** (khuyên dùng để chạy Mosquitto MQTT Broker nhanh) hoặc cài **Eclipse Mosquitto** trực tiếp
- **Arduino IDE 2.x** (để nạp firmware xuống ESP32, đã cài gói board `esp32 by Espressif Systems`)

---

## 5. Hướng dẫn cài đặt & chạy hệ thống từng bước

### Bước 1: Clone mã nguồn

```bash
git clone https://github.com/junghyeontam/iot_giamsatchatluongkhongkhi.git
cd iot_giamsatchatluongkhongkhi
```

### Bước 2: Khởi tạo cơ sở dữ liệu SQL Server

Mở **SQL Server Management Studio (SSMS)** (hoặc dùng `sqlcmd`), tạo database tên `AirGuard` rồi chạy lần lượt 5 file SQL trong thư mục `db/` theo đúng thứ tự:

1. `db/001_schema.sql`
2. `db/002_telegram.sql`
3. `db/003_v1_1_migration.sql`
4. `db/004_mq2_migration.sql`
5. `db/005_dht_buzzer_migration.sql`

Hoặc chạy nhanh bằng PowerShell (`sqlcmd`, Windows Authentication):

```powershell
sqlcmd -S localhost -E -Q "IF DB_ID('AirGuard') IS NULL CREATE DATABASE AirGuard;"
Get-ChildItem db\*.sql | Sort-Object Name | ForEach-Object {
    sqlcmd -S localhost -E -d AirGuard -i $_.FullName
}
```

### Bước 3: Cấu hình và cài đặt Backend (Python FastAPI)

1. Tạo môi trường ảo và cài thư viện:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

2. Tạo file cấu hình `.env` từ file mẫu:

```powershell
Copy-Item .env.example .env
```

3. Mở `backend\.env` và điền thông tin phù hợp với máy bạn:
   - `AIRGUARD_DB_CONN`: chuỗi kết nối SQL Server (có sẵn mẫu cho cả SQL Login và Windows Authentication).
   - `MQTT_HOST=127.0.0.1`, `MQTT_PORT=1883`, `MQTT_USERNAME=backend`, `MQTT_PASSWORD=<mật_khẩu_mqtt_của_bạn>`.
   - `TG_BOT_TOKEN` và `TG_CHAT_ID`: lấy từ `@BotFather` và `@userinfobot` trên Telegram (có thể để trống nếu chưa cần Telegram).
   - `JWT_SECRET`: đặt một chuỗi ngẫu nhiên dài (ví dụ chạy `python -c "import secrets; print(secrets.token_hex(32))"`).

4. Tạo tài khoản quản trị cho Dashboard (ví dụ `admin` / `admin123`, hoặc bỏ `--password` để nhập mật khẩu bảo mật):

```powershell
.\.venv\Scripts\python.exe seed.py --username admin --role admin --password admin123
```

### Bước 4: Khởi động Mosquitto MQTT Broker & Backend

Cách nhanh nhất trên Windows (tự kiểm tra SQL Server, tự tạo file `mqtt/passwd` theo `MQTT_PASSWORD` trong `.env`, bật Mosquitto qua Docker và khởi chạy FastAPI):

```powershell
cd ..
.\start_airguard.ps1
```

> **Lưu ý Firewall Windows:** Để ESP32 trong mạng LAN kết nối được tới Mosquitto (cổng `1883`) và Backend (cổng `8000`), hãy mở Inbound Rule TCP cho cổng **1883** và **8000** trong Windows Defender Firewall (mạng Private).

Sau khi khởi động thành công:
- Truy cập **Web Dashboard**: `http://localhost:8000`
- Đăng nhập bằng tài khoản vừa tạo (`admin` / `admin123`).
- Vào mục **Thiết bị** → nhấn **Thêm thiết bị** với ID `esp32-01` → **lưu lại `device_token`** hiển thị 1 lần để điền vào firmware ESP32.

### Bước 5: Nạp Firmware cho ESP32 bằng Arduino IDE

1. Tạo một thư mục sketch tên `AirGuard_ESP32` (ví dụ `D:\Arduino\AirGuard_ESP32`).
2. Copy thư mục `firmware/esp32/include/` và `firmware/esp32/src/` vào `AirGuard_ESP32/`.
3. Di chuyển file `src/main.ino` ra ngoài thư mục gốc `AirGuard_ESP32/`, đổi tên thành `AirGuard_ESP32.ino` và đổi 6 dòng `#include "../include/..."` đầu file thành `#include "include/..."`.
4. Trong `AirGuard_ESP32/include/`:
   - Copy `secrets.h.example` thành `secrets.h` rồi điền `WIFI_SSID`, `WIFI_PASS`, `DEVICE_ID` (`esp32-01`), `DEVICE_TOKEN` (lấy ở Bước 4) và `MQTT_PASS` (trùng `MQTT_PASSWORD`).
   - Mở `config.h`, sửa `MQTT_HOST` thành **địa chỉ IPv4 LAN của máy tính chạy Backend/Mosquitto** (kiểm tra bằng lệnh `ipconfig`).
5. Trong Arduino IDE, cài các thư viện qua **Library Manager**:
   - `PubSubClient`
   - `ArduinoJson` (v7)
   - `DHT sensor library` (Adafruit)
   - `Adafruit SSD1306` & `Adafruit GFX Library`
6. Chọn Board **ESP32 Dev Module**, chọn đúng cổng **COM** của mạch, bấm **Upload (→)**.

---

## 6. Chạy thử không cần phần cứng thật (Simulator)

Nếu chưa cắm mạch ESP32, bạn có thể dùng script giả lập để kiểm tra toàn bộ luồng MQTT → Backend → SQL Server → Web Dashboard → Telegram:

```powershell
cd backend
.\.venv\Scripts\python.exe ..\tools\simulate_esp32.py --device-id esp32-01 --token <DEVICE_TOKEN> --mqtt-pass <MQTT_PASSWORD>
```

---

## 7. Chạy kiểm thử tự động (Unit & Integration Tests)

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Kết quả chuẩn: **34/34 passed**.

---

## 8. Lệnh Telegram Bot hỗ trợ

- `/panel` — Mở bảng điều khiển nút bấm trực quan (Bật/Tắt quạt, Bật/Tắt còi, chuyển AUTO/MANUAL, xem trạng thái).
- `/status` — Xem thông số MQ-135, MQ-2, Nhiệt độ, Độ ẩm và trạng thái thiết bị hiện tại.
- `/auto` — Chuyển về chế độ tự động.
- `/fan on` | `/fan off` — Bật/tắt quạt hút thủ công.
- `/buzzer on` | `/buzzer off` — Bật/tắt còi thủ công.
- `/set mq135 <warn> <danger>` — Cập nhật ngưỡng MQ-135 (tương tự cho `mq2`, `temp`, `hum`).

---

## 9. Khắc phục sự cố nhanh

- **ESP32 không kết nối được MQTT:** Kiểm tra `MQTT_HOST` trong `config.h` đã đúng IPv4 LAN hiện tại của laptop chưa, cả laptop và ESP32 phải chung 1 mạng Wi-Fi, và Windows Firewall đã mở cổng TCP `1883`.
- **Dashboard báo `DB: DOWN`:** Kiểm tra dịch vụ `MSSQLSERVER` đang chạy, đã cài `ODBC Driver 18 for SQL Server`, và `AIRGUARD_DB_CONN` trong `backend\.env` chính xác.
- **Quạt bị đảo trạng thái (bật thành tắt):** Đổi `#define RELAY_ACTIVE_LOW` giữa `0` và `1` trong `firmware/esp32/include/config.h` cho khớp loại module Relay thực tế.
- **Chỉnh độ cao âm thanh còi thụ động:** Thay đổi `#define BUZZER_FREQ_HZ` (mặc định `3200` Hz) trong `firmware/esp32/include/config.h` rồi nạp lại.
