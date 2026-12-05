# Đặc tả kỹ thuật v1.1: AirGuard IoT

*Hệ thống giám sát và cảnh báo chất lượng không khí trong nhà, chạy hoàn toàn trong mạng LAN, có cảnh báo Telegram.*

*Nguồn sự thật duy nhất cho topic MQTT, payload, schema SQL Server, API, quy tắc cảnh báo và danh sách kiểm thử. Nhóm trưởng giữ bản này. Mọi thay đổi phải thống nhất trong nhóm trước khi sửa code.*

---

## 1. Phạm vi

**Trong phạm vi:**
- ESP32 đọc MQ135 và DHT11, điều khiển relay quạt và còi, hiển thị OLED.
- Chế độ Auto và Manual, chọn qua phần mềm, lưu trên thiết bị.
- MQTT broker Mosquitto trong LAN.
- Backend tự xây dựng: thu thập, xử lý, lưu SQL Server, REST API, WebSocket.
- Dashboard web hiển thị realtime, biểu đồ, cảnh báo, điều khiển.
- Cảnh báo qua Telegram.

**Ngoài phạm vi (ghi vào Chương 5 của báo cáo):**
- Đưa hệ thống lên cloud.
- Nhiều tenant, phân quyền chi tiết.
- OTA cập nhật firmware.
- TLS cho MQTT và HTTPS cho toàn hệ thống.
- Cảm biến PM2.5 để đo AQI thực.
- Ứng dụng di động riêng.

---

## 2. Cấu trúc repo

```
airguard-iot/
├─ firmware/esp32/
│  ├─ src/            main.ino, sensors.cpp, control.cpp, mqtt_client.cpp, config_store.cpp
│  ├─ include/        config.h, secrets.h (không commit)
│  └─ README.txt
├─ backend/
│  ├─ src/            ingest/, processing/, commands/, api/, realtime/, notify/, data/
│  ├─ tests/
│  └─ .env (không commit)
├─ dashboard/         HTML, CSS, JS tĩnh
├─ db/
│  ├─ 001_schema.sql
│  └─ 002_telegram.sql
├─ mqtt/
│  ├─ mosquitto.conf
│  └─ acl.txt
├─ docs/
│  ├─ spec.md
│  ├─ hardware.md
│  └─ test_report.md
└─ .gitignore
```

---

## 3. Cấu hình và bí mật

| Biến | Nơi đặt | Ghi chú |
|---|---|---|
| `WIFI_SSID`, `WIFI_PASS` | `secrets.h` | Không commit |
| `DEVICE_ID`, `DEVICE_TOKEN` | `secrets.h` | Mỗi ESP32 một token riêng |
| `MQTT_HOST`, `MQTT_PORT` (1883) | `config.h` | IP máy chạy Mosquitto trong LAN |
| `AIRGUARD_DB_CONN` | `.env` hoặc biến môi trường | Chuỗi kết nối SQL Server |
| `TG_BOT_TOKEN`, `TG_CHAT_ID` | `.env` | Bot Telegram và nhóm chat |
| `JWT_SECRET` | `.env` | Ký token đăng nhập dashboard |

Quy tắc: mọi bí mật nằm ngoài mã nguồn. `.gitignore` loại trừ `secrets.h`, `.env`, `appsettings.*.json`. Repo chỉ chứa file mẫu `*.example` không có giá trị thật.

---

## 4. Phần cứng

### 4.1 Chân GPIO ESP32

| Linh kiện | Chân ESP32 | Ghi chú |
|---|---|---|
| MQ135 (AO) | GPIO34 | ADC1, qua mạch chia áp xuống dưới 3.3V |
| DHT11 (DATA) | GPIO4 | Điện trở kéo lên 10kΩ |
| Relay quạt (IN) | GPIO26 | Active HIGH, đổi logic nếu relay active LOW |
| Còi (qua transistor hoặc MOSFET) | GPIO27 | Có diode flyback nếu tải là cuộn cảm |
| OLED SSD1306 SDA / SCL | GPIO21 / GPIO22 | I2C, địa chỉ 0x3C |

Lưu ý: chỉ dùng ADC1 (GPIO32–39) khi có Wi-Fi, vì ADC2 không đọc được khi Wi-Fi hoạt động.

### 4.2 Nguồn điện

- Relay và quạt dùng nguồn riêng, chung GND với ESP32.
- Không nối trực tiếp nguồn quạt vào chân ESP32.
- Có cầu chì hoặc aptomat trên đường cấp nguồn cho quạt.
- Ưu tiên nguồn DC 5V hoặc 12V. Không dùng 220V trong đồ án trừ khi có vỏ cách điện và công tắc riêng.

### 4.3 Bố trí mạch và vỏ hộp

**Bố trí mạch:**
- Mạch cố định trên tấm đế (gỗ, mica hoặc PCB). Không để linh kiện treo trên dây.
- Dây nối có quy ước màu: đỏ là nguồn +, đen là GND, các màu khác là tín hiệu.
- Dây được bó hoặc cố định bằng kẹp, không hở chạm nhau.
- Mối nối chắc chắn (hàn hoặc đầu nối).

**Vỏ hộp:**
- MQ135 cần luồng khí đi qua. Vỏ phải có lỗ thông khí ở phía cảm biến. Hộp kín làm kết quả sai.
- Lỗ thông khí không đặt đối diện trực tiếp với quạt, vì gió mạnh làm kết quả dao động.
- DHT11 đặt cách ESP32, relay và nguồn nhiệt ít nhất 5 cm.
- Có ngăn riêng cho mạch điện và nguồn. Cửa vỏ mở được để bảo trì.
- Vật liệu: mica, nhựa in 3D hoặc hộp nhựa đục lỗ.

**Mô hình minh họa tối thiểu:** một hộp chứa mạch, quạt và còi gắn ra ngoài, OLED ở mặt trước.

---

## 5. Hằng số firmware (`config.h`)

| Tham số | Giá trị mặc định | Ghi chú |
|---|---|---|
| `TELEMETRY_INTERVAL_MS` | 5000 | Chu kỳ gửi telemetry |
| `SENSOR_SAMPLE_COUNT` | 10 | Số mẫu MQ135 để lấy median |
| `DHT_MIN_INTERVAL_MS` | 2000 | DHT11 không đọc nhanh hơn mức này |
| `GAS_WARN` | 300 | Mặc định, bị ghi đè bởi `config` từ server |
| `GAS_DANGER` | 400 | Mặc định, bị ghi đè bởi `config` từ server |
| `GAS_CLEAR_OFFSET` | 50 | Hysteresis khi hạ mức |
| `WIFI_RETRY_MAX_MS` | 30000 | Backoff tối đa khi kết nối lại Wi-Fi |
| `MQTT_RETRY_MAX_MS` | 30000 | Backoff tối đa khi kết nối lại MQTT |
| `WARMUP_MS` | 180000 | Làm nóng MQ135 (đặt 24 giờ khi đo chính thức) |
| `CONFIG_WAIT_MS` | 5000 | Thời gian chờ retained `config` sau khi kết nối |

Giá trị `GAS_WARN` và `GAS_DANGER` là tạm. Phải hiệu chuẩn sau khi đo thực tế (T15) và đồng bộ với bảng `Devices`.

---

## 6. Firmware: hành vi

### 6.1 Khởi động

1. Kết nối Wi-Fi, đồng bộ NTP.
2. Đọc từ NVS: `mode`, `fan`, `warn`, `danger`, `cfgVersion`. Nếu NVS chưa có, dùng mặc định: `mode=auto`, `fan=false`, ngưỡng theo `config.h`, `cfgVersion=0`.
3. Kết nối MQTT với LWT, publish `status` online (retained).
4. Subscribe `cmd` và `config`.
5. Chờ tối đa `CONFIG_WAIT_MS` để nhận retained `config`. Nếu nhận được và hợp lệ, áp dụng và lưu NVS.
6. Chạy warm-up `WARMUP_MS`. Trong thời gian này, hiển thị "Đang khởi động" trên OLED và không bật quạt ở chế độ Auto.

### 6.2 Vòng đọc cảm biến (mỗi `TELEMETRY_INTERVAL_MS`)

1. Đọc MQ135 `SENSOR_SAMPLE_COUNT` mẫu, lấy median, bù theo nhiệt độ và độ ẩm.
2. Đọc DHT11. Nếu chưa đủ `DHT_MIN_INTERVAL_MS` kể từ lần đọc trước, dùng giá trị cũ.
3. Tính mức `NORMAL`, `WARNING` hoặc `DANGER` có hysteresis (mục 6.3).
4. Áp dụng logic điều khiển (mục 6.4).
5. Cập nhật OLED.
6. Publish `telemetry`. Nếu MQTT không kết nối, bỏ qua, không lưu hàng đợi.

### 6.3 Mức và hysteresis

- Lên `WARNING` khi `gas >= warn`.
- Lên `DANGER` khi `gas >= danger`.
- Xuống `WARNING` từ `DANGER` khi `gas < danger - GAS_CLEAR_OFFSET`.
- Xuống `NORMAL` từ `WARNING` khi `gas < warn - GAS_CLEAR_OFFSET`.

### 6.4 Logic điều khiển

| Mức | Còi | Quạt khi Auto | Quạt khi Manual |
|---|---|---|---|
| NORMAL | Tắt | Tắt | Theo lệnh gần nhất |
| WARNING | Tắt | Bật | Theo lệnh gần nhất |
| DANGER | Bật | Bật | **Bật** |

**Quy tắc an toàn:** ở mức `DANGER`, quạt và còi luôn bật, bất kể chế độ. Lệnh Manual không tắt được cảnh báo nguy hiểm.

### 6.5 Xử lý lệnh `cmd`

- Nhận `{"id","mode","fan"}`. Các trường có thể thiếu.
- Nếu có `mode`: cập nhật và ghi NVS.
- Nếu có `fan`:
  - Đang Manual: cập nhật, ghi NVS.
  - Đang Auto: bỏ qua, ack với `"status":"ignored"`.
- Gửi `ack` gồm trạng thái sau khi áp dụng.
- Nếu payload không đọc được: ack `"status":"error"`.

### 6.6 Xử lý cấu hình `config`

- Nhận `{"warn","danger","v"}`. `v` là số phiên bản cấu hình.
- Kiểm tra `0 < warn < danger`. Nếu sai: bỏ qua, publish `config_ack` với `status:"invalid"`.
- Nếu `v <= cfgVersion` đang lưu: bỏ qua, publish `config_ack` với `status:"stale"`. Điều này tránh ghi đè bằng cấu hình cũ khi có message trễ.
- Nếu `v > cfgVersion`: cập nhật `warn`, `danger`, `cfgVersion`, ghi NVS, publish `config_ack` với `status:"ok"`.

### 6.7 Mất kết nối

- Wi-Fi hoặc MQTT rớt: tiếp tục chạy logic cục bộ với ngưỡng và chế độ đang lưu.
- Không quay về giá trị mặc định khi mất mạng.
- Kết nối lại theo backoff tăng dần đến `WIFI_RETRY_MAX_MS` hoặc `MQTT_RETRY_MAX_MS`.
- Khi kết nối lại thành công: publish `status` online.

---

## 7. Giao thức MQTT

Tiền tố: `airguard/{deviceId}/`. Broker: Mosquitto, port 1883, chỉ trong LAN.

| Topic | Chiều | QoS | Retain | Payload |
|---|---|---|---|---|
| `telemetry` | thiết bị → server | 0 | Không | `{"ts":1733040000,"gas":245,"temp":28.5,"hum":67,"mode":"auto","fan":false,"level":"normal"}` |
| `status` | thiết bị → server | 1 | Có | `{"online":true,"fw":"1.1.0"}` |
| `status` (LWT) | broker → server | 1 | Có | `{"online":false}` |
| `cmd` | server → thiết bị | 1 | Không | `{"id":"c-0001","mode":"manual","fan":true}` |
| `ack` | thiết bị → server | 1 | Không | `{"id":"c-0001","status":"ok","mode":"manual","fan":true}` |
| `config` | server → thiết bị | 1 | **Có** | `{"warn":300,"danger":400,"v":3}` |
| `config_ack` | thiết bị → server | 1 | Không | `{"v":3,"status":"ok","warn":300,"danger":400}` |

**Giá trị `status` trong `ack`:** `ok`, `ignored`, `error`.
**Giá trị `status` trong `config_ack`:** `ok`, `invalid`, `stale`.
**Trường `ts`:** Unix seconds theo NTP. Nếu chưa đồng bộ NTP, gửi `ts: 0`, backend dùng thời gian nhận.

**ACL (`mqtt/acl.txt`):**
- Thiết bị `{id}`: publish `airguard/{id}/telemetry`, `status`, `ack`, `config_ack`. Subscribe `airguard/{id}/cmd`, `config`.
- Backend: publish `cmd` và `config` của mọi thiết bị, subscribe `airguard/#`.

---

## 8. Backend

### 8.1 Module

| Module | Chức năng |
|---|---|
| `ingest` | Subscribe `airguard/+/#`, kiểm tra schema JSON, xác thực token, chuyển cho processing |
| `processing` | Ghi telemetry, cập nhật `LastSeenAt`, sinh và đóng alert, phát hiện offline |
| `commands` | Nhận yêu cầu từ API, ghi bảng `Commands`, publish `cmd` hoặc `config`, chờ ack |
| `realtime` | Quản lý WebSocket, đẩy sự kiện tới dashboard |
| `notify` | Hàng đợi Telegram, gửi và thử lại |
| `api` | REST endpoint, xác thực JWT, phân quyền |
| `data` | Truy cập SQL Server, không chứa logic nghiệp vụ |

### 8.2 Xác thực thiết bị

- Lấy token từ payload hoặc header MQTT theo chuẩn đã thống nhất trong `ingest`.
- So khớp SHA-256 của token với `Devices.TokenHash`.
- Không khớp: bỏ qua message, ghi log cảnh báo.

### 8.3 Quy tắc cảnh báo

- **Mức mới cao hơn mức đang mở:** đóng alert cũ (đặt `ClearedAt`), mở alert mới, thêm vào `Notifications`.
- **Hạ xuống NORMAL:** chỉ đóng alert khi `gas < WarnLevel - 50` liên tục 3 mẫu (chống nhiễu). Thêm thông báo "đã an toàn" vào `Notifications`.
- **Danger kéo dài:** nhắc lại tối đa mỗi 10 phút, dựa trên cột `NotifiedAt`.

### 8.4 Quy tắc offline

- Không nhận telemetry trong 30 giây, hoặc nhận LWT `online:false`: đặt `IsOnline=0`, thêm thông báo mất kết nối.
- Có telemetry trở lại: đặt `IsOnline=1`, thêm thông báo khôi phục.

### 8.5 Luồng lệnh điều khiển (`cmd`)

1. API ghi bản ghi `Commands` với trạng thái `pending`, publish `cmd`, cập nhật `sent`.
2. Nhận `ack` đúng `id`: cập nhật `acked`, cập nhật `Devices.Mode` và `Devices.FanOn` theo nội dung ack.
3. Không có `ack` sau 5 giây: gửi lại một lần.
4. Không có `ack` sau 10 giây tổng cộng: đặt `timeout`, báo lỗi qua WebSocket.

### 8.6 Luồng cấu hình ngưỡng (`config`)

1. Kiểm tra `0 < warn < danger`. Sai thì trả 400.
2. Cập nhật `Devices.WarnLevel`, `Devices.DangerLevel`, tăng `Devices.ConfigVersion` lên 1.
3. Publish `config` retained với `v = ConfigVersion`.
4. Chờ `config_ack` có `v` khớp trong 5 giây. Khi nhận được, cập nhật `Devices.ConfigAppliedVersion`.
5. Không có ack: trả 202 với `configStatus: "pending"`. Khi thiết bị kết nối lại, broker tự gửi retained `config`, nên ngưỡng luôn được đồng bộ.

### 8.7 Kết nối lại của backend

- **Mosquitto:** dùng client tự kết nối lại, backoff từ 1 đến 30 giây. Subscribe lại các topic khi kết nối lại.
- **SQL Server:** khi lỗi, thử lại tối đa 5 lần với backoff 1, 2, 4, 8, 16 giây. Nếu vẫn lỗi: ghi log và đặt trạng thái `db=down`. Telemetry đến trong lúc này được giữ trong bộ nhớ tối đa 1000 bản ghi, vượt quá thì bỏ bản cũ nhất và ghi log.
- **Telegram:** xem mục 8.8.

### 8.8 Telegram

- Xử lý bất đồng bộ qua bảng `Notifications`. Worker lấy bản ghi `pending`, gửi, cập nhật `sent` hoặc tăng `Attempts`.
- Tối đa 5 lần thử, sau đó đặt `failed`.
- Timeout HTTP 5 giây. Lỗi mạng không được làm treo luồng MQTT.

**Mẫu tin nhắn:**

```
⚠️ CẢNH BÁO KHÔNG KHÍ
Thiết bị: {name} ({location})
Mức: {WARNING|DANGER}
Giá trị: {gas}
Thời gian: {HH:mm:ss dd/MM/yyyy}
```

**Các loại thông báo khác:**
- `✅ Đã an toàn trở lại`
- `🔌 Thiết bị {name} mất kết nối`
- `🟢 Thiết bị {name} đã kết nối lại`

---

## 9. REST API

**Xác thực:** JWT, header `Authorization: Bearer <token>`, hết hạn sau 8 giờ.
**Phân quyền:** `viewer` chỉ đọc. `admin` được thực hiện các thao tác ghi.

| Method | Đường dẫn | Quyền | Mô tả |
|---|---|---|---|
| POST | `/api/auth/login` | Công khai | Trả về JWT |
| GET | `/api/system/health` | Viewer+ | Trạng thái `mqtt`, `db`, `telegram` |
| GET | `/api/devices` | Viewer+ | Danh sách thiết bị và trạng thái |
| POST | `/api/devices` | Admin | Tạo thiết bị, trả token một lần |
| GET | `/api/devices/{id}` | Viewer+ | Chi tiết và giá trị mới nhất |
| GET | `/api/devices/{id}/config` | Viewer+ | Ngưỡng hiện hành và `ConfigAppliedVersion` |
| PUT | `/api/devices/{id}/thresholds` | Admin | Cập nhật `warn`, `danger` |
| GET | `/api/devices/{id}/telemetry?from&to&bucket` | Viewer+ | Lịch sử, gom theo `bucket` (phút) |
| POST | `/api/devices/{id}/commands` | Admin | Body `{"mode"?,"fan"?}`, trả `commandId` |
| GET | `/api/devices/{id}/commands/{cmdId}` | Viewer+ | Trạng thái lệnh |
| GET | `/api/alerts?open=true` | Viewer+ | Danh sách cảnh báo |
| POST | `/api/alerts/{id}/ack` | Admin | Xác nhận cảnh báo |

**Mã lỗi:**
- 202: đã gửi cấu hình nhưng thiết bị chưa xác nhận.
- 400: dữ liệu sai.
- 401: chưa đăng nhập.
- 403: không đủ quyền.
- 404: không tồn tại.
- 409: xung đột trạng thái.
- 503: thiết bị offline khi gửi lệnh.

**Mẫu response `GET /api/devices/{id}`:**

```json
{
  "deviceId": "esp32-01",
  "name": "Phòng lab",
  "isOnline": true,
  "mode": "auto",
  "fanOn": false,
  "thresholds": {"warn": 300, "danger": 400},
  "configAppliedVersion": 3,
  "latest": {"ts": "2026-12-03T07:05:32Z", "gas": 245, "temp": 28.5, "hum": 67, "level": "normal"}
}
```

**Mẫu response `PUT /api/devices/{id}/thresholds`:**

```json
{"warn": 300, "danger": 400, "configVersion": 4, "configStatus": "applied"}
```

`configStatus` nhận giá trị `applied` hoặc `pending`.

---

## 10. WebSocket

**Endpoint:** `/ws?token=<jwt>`. Chỉ dùng query string cho WebSocket.

**Sự kiện từ server:**

```json
{"type":"telemetry","deviceId":"esp32-01","ts":"...","gas":245,"temp":28.5,"hum":67,"level":"normal"}
{"type":"status","deviceId":"esp32-01","isOnline":true,"mode":"auto","fanOn":false}
{"type":"alert","deviceId":"esp32-01","alertId":18,"level":"danger","gas":432,"state":"open"}
{"type":"command","deviceId":"esp32-01","commandId":"...","status":"acked"}
{"type":"config","deviceId":"esp32-01","warn":300,"danger":400,"appliedVersion":3,"status":"applied"}
{"type":"system","mqtt":"up","db":"up","telegram":"up"}
```

Dashboard tự kết nối lại khi WebSocket đứt, và tải lại trạng thái qua REST sau khi kết nối lại.

---

## 11. Dashboard

| Trang | Nội dung |
|---|---|
| Đăng nhập | Form username, password |
| Tổng quan | Thẻ thiết bị: tên, online, mức, giá trị, trạng thái quạt |
| Chi tiết thiết bị | Biểu đồ realtime, công tắc Auto/Manual, nút quạt (khóa khi Auto), ô ngưỡng kèm `configStatus`, lịch sử theo khoảng thời gian |
| Cảnh báo | Danh sách mở và đã đóng, nút xác nhận |
| Lịch sử lệnh | Các lệnh đã gửi và trạng thái ack |

**Quy tắc giao diện:**
- Nút điều khiển chỉ bật khi đăng nhập với quyền `admin`.
- Khi chờ ack: hiển thị "Đang gửi" và khóa nút.
- Sau 5 giây không có ack: hiển thị "Thiết bị không phản hồi".
- Thanh trạng thái hệ thống ở đầu trang, hiển thị khi MQTT, DB hoặc Telegram lỗi.
- Biểu đồ dùng màu tương phản, tránh nền tối, vì báo cáo in đen trắng.

---

## 12. Cơ sở dữ liệu

Chạy `db/001_schema.sql`, sau đó `db/002_telegram.sql`. Các thay đổi v1.1 nằm trong migration sau:

```sql
-- Thêm cấu hình ngưỡng theo phiên bản
ALTER TABLE dbo.Devices ADD
    ConfigVersion         INT NOT NULL DEFAULT 1,
    ConfigAppliedVersion  INT NULL;

-- Thêm thời điểm nhắc lại thông báo danger
ALTER TABLE dbo.Alerts ADD NotifiedAt DATETIME2(3) NULL;

-- Chỉ mục cho lệnh đang chờ
CREATE INDEX IX_Commands_Pending ON dbo.Commands(DeviceId, Status);
```

### 12.1 Bảng chính

- `Users`: tài khoản, `PasswordHash` (bcrypt), `Role` (`admin` hoặc `viewer`).
- `Devices`: `DeviceId` (khóa chính), `TokenHash` (SHA-256), `Mode`, `FanOn`, `WarnLevel`, `DangerLevel`, `ConfigVersion`, `ConfigAppliedVersion`, `IsOnline`, `LastSeenAt`.
- `Telemetry`: `(DeviceId, RecordedAt, Id)` làm khóa clustered. Lưu `GasValue`, `Temp`, `Hum`.
- `Alerts`: `Level` (`warning` hoặc `danger`), `TriggeredAt`, `ClearedAt`, `AcknowledgedAt`, `AcknowledgedBy`, `NotifiedAt`. Có filtered index cho cảnh báo đang mở.
- `Commands`: `Id` (GUID), `Payload`, `Status` (`pending`, `sent`, `acked`, `failed`, `timeout`), thời gian gửi và ack.
- `Notifications`: `AlertId` (có thể `NULL` với thông báo offline), `Channel`, `Message`, `Status` (`pending`, `sent`, `failed`), `Attempts`, `SentAt`.

### 12.2 Quy ước

- Thời gian lưu UTC, kiểu `DATETIME2(3)`.
- Hiển thị theo múi giờ Việt Nam ở phía client.
- Tài khoản backend (`aqi_app`) có quyền `db_datareader` và `db_datawriter`, không dùng `sa`.

---

## 13. Kiểm thử và tiêu chí chấp nhận

| ID | Kịch bản | Kết quả mong đợi | Số liệu ghi vào báo cáo |
|---|---|---|---|
| T01 | ESP32 gửi telemetry | Dữ liệu vào `Telemetry` trong 1 giây | Độ trễ trung bình |
| T02 | Dashboard realtime | Hiển thị trong dưới 1 giây | Độ trễ đo bằng hai tab |
| T03 | Vượt WARNING | Tạo alert, quạt bật, Telegram nhận trong 5 giây | Thời gian phản ứng |
| T04 | Vượt DANGER | Còi bật, quạt bật, nhắc lại mỗi 10 phút | Số tin nhắn |
| T05 | Manual, tắt quạt, DANGER | Còi và quạt vẫn bật | Ảnh chụp, log |
| T06 | Chuyển Auto sang Manual từ dashboard | Ack trong 5 giây, UI cập nhật | Thời gian áp dụng |
| T07 | Gửi lệnh quạt | Quạt đổi trạng thái, ack `ok` | Thời gian từ bấm đến quạt chạy |
| T08 | Tắt điện ESP32 rồi bật lại ở Manual | Chế độ và trạng thái quạt được khôi phục | Ảnh log NVS |
| T09 | Mất Wi-Fi rồi khôi phục | Tự kết nối lại | Thời gian khôi phục |
| T10 | Tắt Internet máy backend khi có alert | Tin vào hàng đợi, gửi bù khi có mạng | Số tin pending và sent |
| T11 | Tắt ESP32 | Sau 30 giây đánh dấu offline, gửi thông báo | Thời gian phát hiện |
| T12 | Token sai | Message bị từ chối, có log | Ảnh log |
| T13 | Viewer gửi lệnh | HTTP 403 | Response |
| T14 | Lệnh khi thiết bị offline | HTTP 503 | Response |
| T15 | Đo MQ135 lặp 20 lần trong cùng điều kiện (không khí sạch, cùng nhiệt độ) | Tính được độ lệch chuẩn | Giá trị trung bình, độ lệch chuẩn |
| T16 | So DHT11 với nhiệt kế chuẩn ở 5 mốc nhiệt độ | Sai số tuyệt đối trong khoảng ±2°C | Bảng sai số |
| T17 | Chạy liên tục 30 phút trước buổi bảo vệ | Không treo, không mất telemetry không rõ lý do | Số bản ghi, số lần kết nối lại |
| T18 | Đổi ngưỡng từ dashboard khi thiết bị online | Ack trong 5 giây, `configStatus=applied` | Thời gian áp dụng |
| T19 | Đổi ngưỡng khi thiết bị offline, sau đó bật lại | Thiết bị nhận retained `config` khi kết nối lại | Thời gian đồng bộ |
| T20 | Gửi `config` với `warn >= danger` | Thiết bị từ chối, backend trả 400 | Response, log |
| T21 | Gửi `config` có `v` cũ | Thiết bị trả `stale`, không ghi đè | Log |
| T22 | Dừng SQL Server rồi bật lại | Backend thử lại theo backoff, dữ liệu bộ nhớ được ghi bù | Thời gian khôi phục, số bản ghi bù |
| T23 | Dừng Mosquitto rồi bật lại | Backend và thiết bị tự kết nối lại | Thời gian khôi phục |

**Định nghĩa hoàn thành:**
- **Firmware:** biên dịch không lỗi, chạy được T03–T09 trên phần cứng thật, không treo sau 1 giờ liên tục.
- **Backend:** pytest pass cho logic hysteresis, cảnh báo, offline, xác thực token và các mã lỗi API.
- **Dashboard:** chạy được T02, T06, T07, T18 và phân quyền admin/viewer.
- **Hồ sơ:** mọi kịch bản có kết quả thật được ghi trong `docs/test_report.md`, kèm ngày và số liệu. Nếu chưa thực hiện được, ghi rõ lý do.
- **Riêng T15 và T16:** phải có số liệu thật, vì là căn cứ cho mục sai số trong Chương 4 của báo cáo.

---

## 14. Quy ước phát triển

- Nhánh `main` ổn định. Mỗi tính năng một nhánh `feature/<tên>`, gộp qua pull request có một người khác duyệt.
- Commit ngắn gọn, mô tả việc đã làm, ví dụ `feat(firmware): lưu chế độ Manual vào NVS`.
- Không commit `secrets.h`, `.env`, `appsettings.*.json` có thông tin thật.
- Tên trong code dùng tiếng Anh. Comment có thể dùng tiếng Việt.
- Mọi thay đổi về topic, payload, bảng, API phải cập nhật file này trước khi merge.

---

## 15. Việc còn mở (chốt trước khi code)

1. Tên dự án chính thức và tiền tố MQTT (`airguard/` hoặc `aqi/`). Spec đang dùng `airguard/`.
2. Stack backend: ASP.NET Core hoặc Python FastAPI. Spec này chưa chốt.
3. Stack dashboard: HTML/JS tĩnh, React hoặc Vue.
4. Ngưỡng `GAS_WARN` và `GAS_DANGER` sau khi hiệu chuẩn MQ135 (T15).
5. Mốc nộp: 06/12 hay 08/12/2026, cần xác nhận với giảng viên.
6. Phân công tên từng thành viên trong bảng mô tả công việc.
7. Vật liệu vỏ hộp: mica, nhựa in 3D hoặc hộp nhựa có sẵn.
