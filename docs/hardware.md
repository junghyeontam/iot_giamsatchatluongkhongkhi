# Tài liệu phần cứng & bố trí vỏ hộp — AirGuard IoT (v1.2)

Tham chiếu: Mục 4 của [spec.md](spec.md) và [config.h](../firmware/esp32/include/config.h).

## 1. Bảng đấu nối chân GPIO ESP32

| Linh kiện | Chân ESP32 | Lưu ý kỹ thuật |
|---|---|---|
| MQ2 (ngõ ra AO — rò rỉ gas) | **GPIO34** | Thuộc ADC1 (an toàn khi bật Wi-Fi). **Bắt buộc** qua mạch chia áp xuống ≤ 3.3V nếu cảm biến chạy 5V. |
| MQ135 (ngõ ra AO — khí/khói) | **GPIO35** | Thuộc ADC1 (an toàn khi bật Wi-Fi). **Bắt buộc** qua mạch chia áp xuống ≤ 3.3V (ví dụ R1 = 10kΩ, R2 = 20kΩ nếu MQ135 chạy 5V). |
| DHT11 (DATA) | **GPIO4** | Dùng điện trở kéo lên 10kΩ nối lên 3.3V. |
| Relay quạt (IN) | **GPIO26** | Mặc định Active HIGH; đổi `RELAY_ACTIVE_LOW` thành `1` trong `firmware/esp32/include/config.h` nếu module kích mức thấp. |
| Còi báo (Buzzer) | **GPIO27** | Điều khiển qua transistor (2N2222 / S8050) hoặc MOSFET; có diode flyback (1N4148 / 1N4007) nếu tải có tính cảm. |
| OLED SSD1306 (SDA / SCL) | **GPIO21 / GPIO22** | Chuẩn I2C, địa chỉ `0x3C`, nguồn 3.3V. |

> **Quan trọng:** Không dùng các chân ADC2 cho cảm biến analog vì ADC2 không đọc được khi ESP32 bật Wi-Fi.

## 2. Quy định an toàn nguồn điện

- Tách riêng nguồn cấp cho **quạt + cuộn hút relay** khỏi nguồn ESP32 (khuyến nghị nguồn DC 5V hoặc 12V để đảm bảo an toàn trong đồ án).
- Nối **chung GND** giữa nguồn ESP32 và nguồn relay/quạt.
- Không cấp nguồn trực tiếp của quạt vào chân 5V/3.3V hoặc chân GPIO của ESP32.
- Gắn **cầu chì hoặc aptomat mini** trên nhánh cấp nguồn cho quạt.
- Tránh dùng điện lưới 220V; nếu bắt buộc phải dùng thì phải có công tắc cắt nguồn riêng và vỏ cách điện kín.

## 3. Quy định bố trí mạch & vỏ hộp

### Bố trí mạch
- Cố định toàn bộ bo mạch, module relay, cảm biến trên tấm đế (mica, gỗ hoặc PCB); không để linh kiện treo tự do trên dây.
- Quy ước màu dây: **Đỏ** = nguồn dương (+), **Đen** = GND, **các màu khác** = dây tín hiệu.
- Bó gọn dây bằng ống co nhiệt / dây rút / kẹp dây; không để đầu dây hở có nguy cơ chập mạch.
- Mọi mối nối phải hàn chắc chắn hoặc dùng Domino/đầu nối chuyên dụng.

### Vỏ hộp & luồng khí
- Vật liệu: mica cắt laser, nhựa in 3D, hoặc hộp nhựa đục lỗ.
- **Khu vực MQ135 & MQ2:** bắt buộc có lỗ thông khí để không khí lưu thông tự nhiên qua cảm biến (hộp kín sẽ làm sai số đo).
- **Không đặt lỗ thông khí của MQ135 / MQ2 đối diện trực tiếp luồng gió quạt**, tránh dao động kết quả đo mạnh.
- **Cảm biến DHT11:** đặt cách xa ESP32, module relay và khối nguồn tối thiểu **5 cm** để tránh ảnh hưởng nhiệt tỏa ra.
- Bố trí ngăn riêng giữa khối nguồn và mạch điều khiển; có nắp/cửa mở được để bảo trì.
- **Mô hình tối thiểu khi bảo vệ:** 1 hộp chứa mạch gọn gàng, quạt và còi gắn ra ngoài, màn hình OLED lắp ở mặt trước dễ quan sát.
