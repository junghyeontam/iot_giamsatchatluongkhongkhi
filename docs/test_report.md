# Báo cáo kiểm thử — AirGuard IoT (v1.1)

- **Ngày cập nhật:** 2026-12-01
- **Tham chiếu:** Mục 13 của [spec.md](spec.md)

## 1. Kết quả kiểm thử đã thực hiện tự động trên máy dev

| Hạng mục | Công cụ / Cách chạy | Kết quả | Ghi chú |
|---|---|---|---|
| Database Schema & Migration (`001`, `002`, `003`) | `sqlcmd -S localhost -E -C -b -d AirGuard` | **PASS** | 6 bảng, 14 CHECK constraint, 12 index (`PK_Telemetry` clustered `(DeviceId, RecordedAt, Id)`, `IX_Alerts_Open` filtered, `IX_Commands_Pending`, `IX_Notifications_Pending` filtered), 3 cột v1.1 (`ConfigVersion`, `ConfigAppliedVersion`, `NotifiedAt`). Chạy lại `003` idempotent. |
| Kiểm tra cú pháp Python Backend | `py_compile` trên toàn bộ `backend/` | **PASS** | 31/31 file `.py` hợp lệ, không lỗi cú pháp. |
| Unit test logic thuần (hysteresis, debounce 3 mẫu, nhắc danger 10 phút, offline 30s, buffer 1000 bản ghi, SHA-256 token, mẫu tin Telegram) | Chạy trực tiếp `tests/test_processing_rules.py`, `src/ingest/auth.py`, `src/notify/templates.py` | **PASS** | 8/8 bài kiểm tra đạt. |
| Kiểm tra cú pháp JS Dashboard | `node --check dashboard/app.js` | **PASS** | Không lỗi cú pháp. |
| Integration & Unit test `pytest` đầy đủ (`test_api_endpoints.py`, `test_ingest_auth_schema.py`, `test_commands_and_notify.py`, `test_processing_rules.py`) | `cd backend && .\.venv\Scripts\pytest.exe -v` (Python 3.11.7) | **PASS** | **24/24 passed** trong 8.02s (phủ hysteresis, debounce 3 mẫu, nhắc danger 10 phút, offline 30s, buffer 1000 bản ghi, SHA-256 token, LWT, JWT/RBAC, mã lỗi 202/400/401/403/404/409/503, WebSocket `/ws`, retry/timeout lệnh, Telegram worker). |
| Kết nối Backend → SQL Server local (`AirGuard`) | SQLAlchemy 2.0 + `pyodbc` + `ODBC Driver 18 for SQL Server` | **PASS** | `db.ping() == True`, `health["db"] == "up"`, truy vấn bảng `dbo.Devices` thành công. |

## 2. Bảng theo dõi kịch bản kiểm thử T01–T23

| ID | Kịch bản | Trạng thái | Ngày | Số liệu đo | Ghi chú |
|---|---|---|---|---|---|
| T01 | ESP32 gửi telemetry vào DB trong 1s | Chưa chạy trên phần cứng | — | — | Đã có test tích hợp trong `backend/tests/test_ingest_auth_schema.py`; cần chạy với ESP32 + Mosquitto thật. |
| T02 | Dashboard realtime < 1s | Chưa chạy thực tế | — | — | Cần mở 2 tab trình duyệt cùng kết nối backend live. |
| T03 | Vượt WARNING -> alert, quạt bật, Telegram < 5s | Đã verify logic (unit) / Chưa test phần cứng | 2026-12-01 | — | Logic hysteresis + tạo alert/notification pass unit test; cần test trên mạch thật + bot Telegram. |
| T04 | Vượt DANGER -> còi + quạt bật, nhắc mỗi 10 phút | Đã verify logic (unit) / Chưa test phần cứng | 2026-12-01 | — | Hàm `evaluate_alert_transition` pass test nhắc lại đúng mốc 10 phút; cần đo thực tế trên phần cứng. |
| T05 | Manual tắt quạt + DANGER -> còi và quạt vẫn bật | Chưa test phần cứng | — | — | Đã cài quy tắc an toàn trong `firmware/esp32/src/control.cpp`; cần xác nhận trên mạch thật. |
| T06 | Chuyển Auto -> Manual từ dashboard, ack < 5s | Chưa chạy E2E | — | — | Đã có test `test_command_ack_updates_device_state_t06_t07`; cần chạy với ESP32 thật. |
| T07 | Gửi lệnh bật/tắt quạt ở Manual | Chưa chạy E2E | — | — | Cần đo thời gian từ lúc bấm đến khi quạt quay trên phần cứng. |
| T08 | Tắt điện ESP32 bật lại ở Manual -> khôi phục NVS | Chưa test phần cứng | — | — | Cần chụp Serial log `[NVS] Loaded` sau khi rút/cắm nguồn ESP32. |
| T09 | Mất Wi-Fi rồi khôi phục -> tự kết nối lại | Chưa test phần cứng | — | — | Cần tắt/bật AP Wi-Fi và đo thời gian kết nối lại. |
| T10 | Tắt Internet backend khi có alert -> vào hàng đợi, gửi bù | **PASS (pytest)** / Chưa test rút mạng thật | 2026-12-01 | `attempts=1` → gửi bù `sent` | `test_telegram_worker_retries_and_recovers_t10` + `test_telegram_worker_marks_failed_after_5_attempts` PASS. |
| T11 | Tắt ESP32 -> sau 30s đánh dấu offline + Telegram | **PASS (pytest)** / Chưa test phần cứng | 2026-12-01 | >30s → offline + LWT | `test_ingest_lwt_marks_device_offline_and_notifies_t11` và `test_offline_sweep_marks_stale_device_offline` PASS. |
| T12 | Token sai -> từ chối + ghi log | **PASS (pytest)** / Chưa chạy Mosquitto live | 2026-12-01 | Rejected | `test_ingest_rejects_invalid_token_t12` PASS. |
| T13 | Viewer gửi lệnh -> HTTP 403 | **PASS (pytest)** | 2026-12-01 | HTTP 403 | `test_rbac_viewer_cannot_mutate_t13` PASS cho `POST /devices`, `POST /commands`, `PUT /thresholds`. |
| T14 | Gửi lệnh khi thiết bị offline -> HTTP 503 | **PASS (pytest)** | 2026-12-01 | HTTP 503 | `test_commands_404_409_503_and_200_t14` PASS. |
| T15 | **Đo MQ135 lặp 20 lần cùng điều kiện (bắt buộc cho Chương 4)** | Chưa có phần cứng | — | TB = ..., ĐLC = ... | **Bắt buộc đo thực tế trên MQ135 sau warm-up và điền số liệu thật.** |
| T16 | **So DHT11 với nhiệt kế chuẩn ở 5 mốc nhiệt độ (bắt buộc cho Chương 4)** | Chưa có phần cứng | — | Bảng 5 mốc sai số (±2°C) | **Bắt buộc đo thực tế trên DHT11 và điền bảng sai số thật.** |
| T17 | Chạy liên tục 30 phút trước buổi bảo vệ | Chưa chạy | — | Số bản ghi / số lần reconnect | Chạy kiểm tra độ ổn định trước khi bảo vệ. |
| T18 | Đổi ngưỡng khi thiết bị online -> ack < 5s, `applied` | **PASS (pytest)** / Chưa test ESP32 thật | 2026-12-01 | HTTP 200, `applied` | `test_thresholds_400_202_and_200_t18_t19_t20` PASS. |
| T19 | Đổi ngưỡng khi offline -> HTTP 202 `pending`, bật lại nhận retained `config` | **PASS (pytest)** / Chưa test ESP32 thật | 2026-12-01 | HTTP 202, `pending`, `retain=True` | `test_thresholds_400_202_and_200_t18_t19_t20` PASS. |
| T20 | Gửi `config` có `warn >= danger` -> backend trả 400, thiết bị từ chối | **PASS (pytest)** | 2026-12-01 | HTTP 400 | `test_thresholds_400_202_and_200_t18_t19_t20` PASS; firmware cũng kiểm tra `0 < warn < danger`. |
| T21 | Gửi `config` có `v` cũ -> thiết bị trả `stale`, không ghi đè | Chưa test phần cứng | — | — | Firmware `mqtt_client.cpp` kiểm tra `v <= cfgVersion` và gửi `status:"stale"`. |
| T22 | Dừng SQL Server rồi bật lại -> retry backoff + ghi bù bộ nhớ | Đã verify buffer 1000 bản ghi (unit) / Chưa test live SQL stop-start | 2026-12-01 | — | Chạy `Stop-Service MSSQLSERVER` rồi `Start-Service MSSQLSERVER` khi backend đang chạy. |
| T23 | Dừng Mosquitto rồi bật lại -> backend & ESP32 tự nối lại | Chưa test live | — | — | Thử dừng/bật dịch vụ Mosquitto và đo thời gian khôi phục. |
