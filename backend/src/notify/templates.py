"""Telegram message formatting templates (Section 8.8 of spec.md)."""

from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))


def format_vn_time(dt_utc: datetime) -> str:
    """Format a UTC datetime as HH:mm:ss dd/MM/yyyy in Vietnam time (UTC+7)."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    vn_dt = dt_utc.astimezone(VN_TZ)
    return vn_dt.strftime("%H:%M:%S %d/%m/%Y")


def format_alert_message(
    device_name: str,
    location: str | None,
    level: str,
    gas_value: int,
    triggered_at_utc: datetime,
    mq2_value: int | None = None,
    sensor_type: str = "mq135",
    temp_value: float | None = None,
    hum_value: float | None = None,
) -> str:
    loc = location or "Chưa đặt vị trí"
    if sensor_type == "mq2":
        header = "🔥 CẢNH BÁO RÒ RỈ KHÍ GAS (MQ-2)"
    elif sensor_type == "temp":
        header = "🌡️ CẢNH BÁO NHIỆT ĐỘ CAO (DHT11)"
    elif sensor_type == "hum":
        header = "💧 CẢNH BÁO ĐỘ ẨM CAO (DHT11)"
    elif sensor_type == "both":
        header = "🚨 CẢNH BÁO KHÍ GAS & KHÓI (MQ-135 + MQ-2)"
    elif sensor_type == "multi":
        header = "🚨 CẢNH BÁO ĐA CẢM BIẾN (KHÍ / NHIỆT / ẨM)"
    else:
        header = "⚠️ CẢNH BÁO KHÔNG KHÍ (MQ-135)"

    lines = [
        header,
        f"Thiết bị: {device_name} ({loc})",
        f"Mức: {level.upper()}",
        f"MQ-135 (Khí/Khói): {gas_value}",
    ]
    if mq2_value is not None:
        lines.append(f"MQ-2 (Khí gas): {mq2_value}")
    if temp_value is not None or hum_value is not None:
        t_str = f"{temp_value:.1f}°C" if temp_value is not None else "-"
        h_str = f"{hum_value:.0f}%" if hum_value is not None else "-"
        lines.append(f"DHT11 (Nhiệt độ/Độ ẩm): {t_str} / {h_str}")
    lines.append(f"Thời gian: {format_vn_time(triggered_at_utc)}")
    return "\n".join(lines)


def format_cleared_message(device_name: str, location: str | None) -> str:
    loc = location or "Chưa đặt vị trí"
    return f"✅ Đã an toàn trở lại\nThiết bị: {device_name} ({loc})"


def format_offline_message(device_name: str) -> str:
    return f"🔌 Thiết bị {device_name} mất kết nối"


def format_online_message(device_name: str) -> str:
    return f"🟢 Thiết bị {device_name} đã kết nối lại"
