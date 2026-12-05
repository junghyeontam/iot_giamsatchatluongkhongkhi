"""Asynchronous Telegram notification worker backed by dbo.Notifications (Section 8.8)."""

import logging
import threading
from typing import Any, Callable, Optional

import requests
from sqlalchemy.exc import OperationalError

from ..commands.service import (
    CommandConflictError,
    CommandService,
    DeviceNotFoundError,
    DeviceOfflineError,
    InvalidThresholdsError,
)
from ..data import repository as repo
from ..data.db import Database
from ..data.models import utcnow
from ..health import SystemHealth
from .templates import format_vn_time

logger = logging.getLogger(__name__)

MAX_TELEGRAM_ATTEMPTS = 5
TELEGRAM_HTTP_TIMEOUT_S = 5

BOT_COMMANDS = [
    {"command": "panel", "description": "Mở bảng nút bấm điều khiển quạt, còi, chế độ"},
    {"command": "status", "description": "Xem trạng thái hệ thống & số thiết bị"},
    {"command": "devices", "description": "Xem chi tiết thiết bị & chỉ số cảm biến"},
    {"command": "alerts", "description": "Xem danh sách cảnh báo đang mở"},
    {"command": "mode", "description": "Chuyển chế độ Auto / Manual"},
    {"command": "fan", "description": "Bật / tắt quạt ở chế độ Manual"},
    {"command": "buzzer", "description": "Bật / tắt còi ở chế độ Manual"},
    {"command": "silence", "description": "Chuyển Manual & tắt ngay còi + quạt"},
    {"command": "set", "description": "Đổi ngưỡng từng cảm biến (mq135/mq2/temp/hum)"},
    {"command": "test", "description": "Kiểm tra kết nối bot Telegram"},
    {"command": "help", "description": "Xem hướng dẫn danh sách lệnh"},
]

_SENSOR_SHORTHANDS = {
    "mq135": ("warn", "danger", False),
    "gas": ("warn", "danger", False),
    "mq2": ("mq2_warn", "mq2_danger", False),
    "temp": ("temp_warn", "temp_danger", True),
    "nhiet": ("temp_warn", "temp_danger", True),
    "hum": ("hum_warn", "hum_danger", True),
    "am": ("hum_warn", "hum_danger", True),
}

_THRESHOLD_KEY_ALIASES = {
    "warn": "warn",
    "mq135warn": "warn",
    "gaswarn": "warn",
    "danger": "danger",
    "mq135danger": "danger",
    "gasdanger": "danger",
    "mq2warn": "mq2_warn",
    "mq2danger": "mq2_danger",
    "tempwarn": "temp_warn",
    "twarn": "temp_warn",
    "tempdanger": "temp_danger",
    "tdanger": "temp_danger",
    "humwarn": "hum_warn",
    "hwarn": "hum_warn",
    "humdanger": "hum_danger",
    "hdanger": "hum_danger",
}

_FLOAT_THRESHOLD_FIELDS = {"temp_warn", "temp_danger", "hum_warn", "hum_danger"}


def register_bot_commands(bot_token: str) -> None:
    """Register '/' autocomplete command menu in Telegram via setMyCommands."""
    url = f"https://api.telegram.org/bot{bot_token}/setMyCommands"
    resp = requests.post(
        url,
        json={"commands": BOT_COMMANDS},
        timeout=TELEGRAM_HTTP_TIMEOUT_S,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Telegram setMyCommands HTTP {resp.status_code}: {resp.text[:200]}")


def default_telegram_sender(bot_token: str, chat_id: str, message: str) -> None:
    """Send a Telegram message via Bot API with strict 5-second timeout (Section 8.8)."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": chat_id, "text": message},
        timeout=TELEGRAM_HTTP_TIMEOUT_S,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Telegram HTTP {resp.status_code}: {resp.text[:200]}")


def send_telegram_with_keyboard(
    bot_token: str,
    chat_id: str,
    message: str,
    reply_markup: dict[str, Any],
) -> None:
    """Send a Telegram message with an inline keyboard."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": chat_id, "text": message, "reply_markup": reply_markup},
        timeout=TELEGRAM_HTTP_TIMEOUT_S,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Telegram HTTP {resp.status_code}: {resp.text[:200]}")


def answer_callback_query(bot_token: str, callback_query_id: str, text: str = "") -> None:
    """Acknowledge an inline keyboard button press so Telegram stops the spinner."""
    url = f"https://api.telegram.org/bot{bot_token}/answerCallbackQuery"
    payload: dict[str, Any] = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text[:180]
    try:
        requests.post(url, json=payload, timeout=TELEGRAM_HTTP_TIMEOUT_S)
    except Exception:
        pass


def default_telegram_poller(bot_token: str, offset: Optional[int]) -> list[dict[str, Any]]:
    """Short-poll Telegram getUpdates for incoming bot commands and inline button callbacks."""
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    params: dict[str, Any] = {"timeout": 0, "allowed_updates": ["message", "callback_query"]}
    if offset is not None:
        params["offset"] = offset
    resp = requests.get(url, params=params, timeout=TELEGRAM_HTTP_TIMEOUT_S)
    if resp.status_code != 200:
        raise RuntimeError(f"Telegram getUpdates HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    if not data.get("ok"):
        return []
    return data.get("result", [])


class TelegramWorker:
    """Polls pending Notifications and incoming bot commands on its own thread."""

    def __init__(
        self,
        db: Database,
        health: SystemHealth,
        bot_token: str,
        chat_id: str,
        poll_interval_seconds: float = 2.0,
        send_interval_seconds: float = 0.0,
        command_service: Optional[CommandService] = None,
        sender: Optional[Callable[[str, str, str], None]] = None,
        poller: Optional[Callable[[str, Optional[int]], list[dict[str, Any]]]] = None,
    ) -> None:
        self.db = db
        self.health = health
        self.bot_token = bot_token
        self.chat_id = str(chat_id) if chat_id else ""
        self.poll_interval = poll_interval_seconds
        self.send_interval = max(0.0, send_interval_seconds)
        self.command_service = command_service
        self._sender = sender or default_telegram_sender
        self._poller = poller or default_telegram_poller
        self._update_offset: Optional[int] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def start(self) -> None:
        self._stop_event.clear()
        if self.is_configured:
            self.health.set_telegram("up")
            if self._poller is default_telegram_poller:
                try:
                    register_bot_commands(self.bot_token)
                except Exception as exc:
                    logger.warning("Failed to register Telegram command menu: %s", exc)
        else:
            self.health.set_telegram("pending")
            logger.info("Telegram credentials not set; Notifications will remain pending")
        self._thread = threading.Thread(
            target=self._run_loop, name="telegram-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.process_once()
                self.poll_commands_once()
            except Exception:
                logger.exception("Unexpected error in Telegram worker loop")
            self._stop_event.wait(self.poll_interval)

    @staticmethod
    def _parse_int_value(raw: str, label: str) -> int:
        try:
            val = int(raw)
        except ValueError as exc:
            raise ValueError(f"Giá trị '{label}' phải là số nguyên dương (nhận được '{raw}').") from exc
        if val <= 0:
            raise ValueError(f"Giá trị '{label}' phải lớn hơn 0 (nhận được {val}).")
        return val

    @staticmethod
    def _parse_float_value(raw: str, label: str) -> float:
        import math

        try:
            val = float(raw)
        except ValueError as exc:
            raise ValueError(f"Giá trị '{label}' phải là số dương (nhận được '{raw}').") from exc
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Giá trị '{label}' phải lớn hơn 0 (nhận được {val}).")
        return round(val, 2)

    def _format_set_usage(self, devices: list[Any]) -> str:
        lines = ["⚙️ CÁCH ĐIỀU CHỈNH NGƯỠNG CẢNH BÁO (/set):"]
        if devices:
            lines.append("Ngưỡng hiện tại:")
            for d in devices:
                lines.append(
                    f"• {d.device_id}: MQ-135 ({d.warn_level}/{d.danger_level}) | "
                    f"MQ-2 ({d.mq2_warn_level}/{d.mq2_danger_level}) | "
                    f"Nhiệt ({float(d.temp_warn_level):g}/{float(d.temp_danger_level):g}°C) | "
                    f"Ẩm ({float(d.hum_warn_level):g}/{float(d.hum_danger_level):g}%) [v{d.config_version}]"
                )
        lines.extend(
            [
                "",
                "Cú pháp nhanh theo từng cảm biến (dễ dùng nhất):",
                "• /set mq135 310 380  (đổi MQ-135 warn/danger)",
                "• /set mq2 300 500    (đổi MQ-2 warn/danger)",
                "• /set temp 35 45     (đổi Nhiệt độ °C warn/danger)",
                "• /set hum 85 95      (đổi Độ ẩm % warn/danger)",
                "",
                "Cú pháp key=value (đổi nhiều hoặc 1 thông số bất kỳ):",
                "• /set warn=280 danger=380",
                "• /set mq2_warn=250 mq2_danger=450",
                "• /set temp_warn=35 temp_danger=45 hum_warn=85 hum_danger=95",
                "• /set esp32-01 temp_danger=42 (chỉ định thiết bị)",
            ]
        )
        return "\n".join(lines)

    def _handle_set_command(self, args: list[str]) -> str:
        if self.command_service is None:
            return "❌ Chức năng điều chỉnh ngưỡng chưa được kết nối với hệ thống lệnh."

        try:
            devices = self.db.run_once(repo.list_devices)
        except OperationalError:
            return "❌ Không truy vấn được cơ sở dữ liệu."

        if not devices:
            return "📭 Chưa có thiết bị nào trong hệ thống."

        if not args:
            return self._format_set_usage(devices)

        device_map = {d.device_id: d for d in devices}
        target_device = None
        updates: dict[str, Any] = {}

        try:
            has_kv = any("=" in tok for tok in args)
            if has_kv:
                idx = 0
                if "=" not in args[0]:
                    candidate_id = args[0]
                    if candidate_id not in device_map:
                        avail = ", ".join(device_map.keys())
                        return f"❌ Không tìm thấy thiết bị '{candidate_id}'. Thiết bị hiện có: {avail}"
                    target_device = device_map[candidate_id]
                    idx = 1

                if idx >= len(args):
                    return self._format_set_usage(devices)

                for tok in args[idx:]:
                    if "=" not in tok:
                        return (
                            f"❌ Sai cú pháp tại '{tok}'. Khi dùng key=value, mọi thông số sau deviceId "
                            "phải có dạng tên=giá_trị (VD: /set warn=280 danger=380)."
                        )
                    raw_key, raw_val = tok.split("=", 1)
                    norm_key = raw_key.strip().lower().replace("_", "").replace("-", "")
                    field = _THRESHOLD_KEY_ALIASES.get(norm_key)
                    if field is None:
                        return (
                            f"❌ Không hỗ trợ thông số '{raw_key}'. "
                            "Hợp lệ: warn, danger, mq2_warn, mq2_danger, temp_warn, temp_danger, hum_warn, hum_danger."
                        )
                    if field in updates:
                        return f"❌ Thông số '{raw_key}' bị lặp lại trong cùng một lệnh."
                    if field in _FLOAT_THRESHOLD_FIELDS:
                        updates[field] = self._parse_float_value(raw_val.strip(), raw_key)
                    else:
                        updates[field] = self._parse_int_value(raw_val.strip(), raw_key)
            else:
                # Check per-sensor shorthand: /set [deviceId] <mq135|mq2|temp|hum> <warn> <danger>
                shorthand_args = args
                if len(args) == 4 and args[0] in device_map and args[1].lower() in _SENSOR_SHORTHANDS:
                    target_device = device_map[args[0]]
                    shorthand_args = args[1:]

                if len(shorthand_args) == 3 and shorthand_args[0].lower() in _SENSOR_SHORTHANDS:
                    sensor_key = shorthand_args[0].lower()
                    warn_field, danger_field, is_float = _SENSOR_SHORTHANDS[sensor_key]
                    if is_float:
                        updates[warn_field] = self._parse_float_value(shorthand_args[1], f"{sensor_key} warn")
                        updates[danger_field] = self._parse_float_value(shorthand_args[2], f"{sensor_key} danger")
                    else:
                        updates[warn_field] = self._parse_int_value(shorthand_args[1], f"{sensor_key} warn")
                        updates[danger_field] = self._parse_int_value(shorthand_args[2], f"{sensor_key} danger")
                elif len(args) in (2, 4):
                    nums = [self._parse_int_value(t, f"tham số #{i+1}") for i, t in enumerate(args)]
                    updates["warn"] = nums[0]
                    updates["danger"] = nums[1]
                    if len(nums) == 4:
                        updates["mq2_warn"] = nums[2]
                        updates["mq2_danger"] = nums[3]
                elif len(args) in (3, 5):
                    candidate_id = args[0]
                    if candidate_id not in device_map:
                        avail = ", ".join(device_map.keys())
                        return f"❌ Không tìm thấy thiết bị '{candidate_id}'. Thiết bị hiện có: {avail}"
                    target_device = device_map[candidate_id]
                    nums = [self._parse_int_value(t, f"tham số #{i+1}") for i, t in enumerate(args[1:])]
                    updates["warn"] = nums[0]
                    updates["danger"] = nums[1]
                    if len(nums) == 4:
                        updates["mq2_warn"] = nums[2]
                        updates["mq2_danger"] = nums[3]
                else:
                    return self._format_set_usage(devices)
        except ValueError as exc:
            return f"❌ {exc}"

        if target_device is None:
            if len(devices) == 1:
                target_device = devices[0]
            else:
                avail = ", ".join(device_map.keys())
                return f"❌ Hệ thống có nhiều thiết bị ({avail}). Vui lòng chỉ định deviceId, VD: /set {devices[0].device_id} warn=280 danger=380"

        new_warn = int(updates.get("warn", target_device.warn_level))
        new_danger = int(updates.get("danger", target_device.danger_level))
        new_mq2_warn = int(updates.get("mq2_warn", target_device.mq2_warn_level))
        new_mq2_danger = int(updates.get("mq2_danger", target_device.mq2_danger_level))
        new_temp_warn = float(updates.get("temp_warn", float(target_device.temp_warn_level)))
        new_temp_danger = float(updates.get("temp_danger", float(target_device.temp_danger_level)))
        new_hum_warn = float(updates.get("hum_warn", float(target_device.hum_warn_level)))
        new_hum_danger = float(updates.get("hum_danger", float(target_device.hum_danger_level)))

        try:
            result = self.command_service.update_thresholds(
                device_id=target_device.device_id,
                warn=new_warn,
                danger=new_danger,
                mq2_warn=new_mq2_warn,
                mq2_danger=new_mq2_danger,
                temp_warn=new_temp_warn,
                temp_danger=new_temp_danger,
                hum_warn=new_hum_warn,
                hum_danger=new_hum_danger,
            )
        except InvalidThresholdsError as exc:
            return (
                f"❌ Thông số không hợp lệ: {exc}\n"
                f"(MQ-135: {new_warn}/{new_danger}, MQ-2: {new_mq2_warn}/{new_mq2_danger}, "
                f"Nhiệt: {new_temp_warn:g}/{new_temp_danger:g}°C, Ẩm: {new_hum_warn:g}/{new_hum_danger:g}%)"
            )
        except DeviceNotFoundError as exc:
            return f"❌ {exc}"
        except OperationalError:
            return "❌ Lỗi cơ sở dữ liệu khi cập nhật ngưỡng."

        sync_line = (
            f"✅ Đã áp dụng lên ESP32 (v{result.config_version})"
            if result.config_status == "applied"
            else f"⏳ Đã lưu & gửi MQTT retained (pending, v{result.config_version} — ESP32 sẽ tự đồng bộ khi online)"
        )
        return (
            f"🎛️ CẬP NHẬT NGƯỠNG THÀNH CÔNG — {target_device.name} ({result.device_id})\n"
            f"{sync_line}\n"
            f"• MQ-135: Cảnh báo = {result.warn} | Nguy hiểm = {result.danger}\n"
            f"• MQ-2:   Cảnh báo = {result.mq2_warn} | Nguy hiểm = {result.mq2_danger}\n"
            f"• Nhiệt độ (DHT11): Cảnh báo = {result.temp_warn:g}°C | Nguy hiểm = {result.temp_danger:g}°C\n"
            f"• Độ ẩm (DHT11):    Cảnh báo = {result.hum_warn:g}% | Nguy hiểm = {result.hum_danger:g}%"
        )

    def _resolve_device_for_command(
        self, args: list[str], usage_hint: str
    ) -> tuple[Optional[Any], list[str], Optional[str]]:
        """Resolve target device from optional leading deviceId or single-device default."""
        try:
            devices = self.db.run_once(repo.list_devices)
        except OperationalError:
            return None, args, "❌ Không truy vấn được cơ sở dữ liệu."

        if not devices:
            return None, args, "📭 Chưa có thiết bị nào trong hệ thống."

        device_map = {d.device_id: d for d in devices}
        if args and args[0] in device_map:
            return device_map[args[0]], args[1:], None

        if len(devices) == 1:
            return devices[0], args, None

        avail = ", ".join(device_map.keys())
        return None, args, f"❌ Hệ thống có nhiều thiết bị ({avail}). Vui lòng chỉ định deviceId, VD: {usage_hint}"

    def _handle_mode_command(self, args: list[str]) -> str:
        if self.command_service is None:
            return "❌ Chức năng điều khiển chưa được kết nối với hệ thống lệnh."

        target_device, rem, err = self._resolve_device_for_command(args, "/mode esp32-01 auto")
        if err is not None:
            return err
        assert target_device is not None

        if len(rem) != 1 or rem[0].lower() not in ("auto", "manual"):
            return (
                "⚙️ Cách chuyển chế độ:\n"
                "• /mode auto\n"
                "• /mode manual\n"
                f"• /mode {target_device.device_id} <auto|manual>"
            )

        requested_mode = rem[0].lower()
        try:
            res = self.command_service.send_command(target_device.device_id, mode=requested_mode, fan=None)
        except DeviceOfflineError:
            return f"🔌 Thiết bị {target_device.device_id} đang offline, không thể gửi lệnh."
        except DeviceNotFoundError as exc:
            return f"❌ {exc}"
        except OperationalError:
            return "❌ Lỗi cơ sở dữ liệu khi gửi lệnh."

        if res["status"] == "failed":
            return f"❌ Không thể gửi lệnh chuyển chế độ {requested_mode.upper()} (MQTT chưa kết nối)."
        return f"📡 Đã gửi lệnh chuyển {target_device.name} ({target_device.device_id}) sang chế độ {requested_mode.upper()}."

    def _handle_fan_command(self, args: list[str]) -> str:
        if self.command_service is None:
            return "❌ Chức năng điều khiển chưa được kết nối với hệ thống lệnh."

        target_device, rem, err = self._resolve_device_for_command(args, "/fan esp32-01 on")
        if err is not None:
            return err
        assert target_device is not None

        if len(rem) != 1:
            return (
                "🌀 Cách điều khiển quạt (chỉ dùng ở chế độ Manual):\n"
                "• /fan on (hoặc /fan bat)\n"
                "• /fan off (hoặc /fan tat)\n"
                f"• /fan {target_device.device_id} <on|off>"
            )

        val = rem[0].lower()
        if val in ("on", "1", "true", "bat", "bật"):
            fan_state = True
        elif val in ("off", "0", "false", "tat", "tắt"):
            fan_state = False
        else:
            return "❌ Giá trị quạt không hợp lệ. Dùng /fan on hoặc /fan off."

        try:
            res = self.command_service.send_command(target_device.device_id, mode=None, fan=fan_state)
        except CommandConflictError:
            return (
                f"⚠️ Thiết bị {target_device.device_id} đang ở chế độ AUTO nên khóa điều khiển quạt thủ công.\n"
                "Gửi /mode manual trước rồi thử lại."
            )
        except DeviceOfflineError:
            return f"🔌 Thiết bị {target_device.device_id} đang offline, không thể gửi lệnh."
        except DeviceNotFoundError as exc:
            return f"❌ {exc}"
        except OperationalError:
            return "❌ Lỗi cơ sở dữ liệu khi gửi lệnh."

        if res["status"] == "failed":
            return "❌ Không thể gửi lệnh quạt (MQTT chưa kết nối)."
        action_text = "BẬT" if fan_state else "TẮT"
        return f"🌀 Đã gửi lệnh {action_text} quạt cho {target_device.name} ({target_device.device_id})."

    def _handle_buzzer_command(self, args: list[str]) -> str:
        if self.command_service is None:
            return "❌ Chức năng điều khiển chưa được kết nối với hệ thống lệnh."

        target_device, rem, err = self._resolve_device_for_command(args, "/buzzer esp32-01 off")
        if err is not None:
            return err
        assert target_device is not None

        if len(rem) != 1:
            return (
                "🔔 Cách điều khiển còi báo (dùng ở chế độ Manual):\n"
                "• /buzzer on (hoặc /buzzer bat)\n"
                "• /buzzer off (hoặc /buzzer tat)\n"
                "• Hoặc gõ /silence để chuyển sang Manual và tắt ngay cả còi lẫn quạt."
            )

        val = rem[0].lower()
        if val in ("on", "1", "true", "bat", "bật"):
            buzzer_state = True
        elif val in ("off", "0", "false", "tat", "tắt"):
            buzzer_state = False
        else:
            return "❌ Giá trị còi không hợp lệ. Dùng /buzzer on hoặc /buzzer off."

        try:
            res = self.command_service.send_command(
                target_device.device_id, mode=None, fan=None, buzzer=buzzer_state
            )
        except CommandConflictError:
            return (
                f"⚠️ Thiết bị {target_device.device_id} đang ở chế độ AUTO nên khóa bật/tắt còi riêng lẻ.\n"
                "Gửi /silence (tắt ngay còi & quạt) hoặc /mode manual trước rồi thử lại."
            )
        except DeviceOfflineError:
            return f"🔌 Thiết bị {target_device.device_id} đang offline, không thể gửi lệnh."
        except DeviceNotFoundError as exc:
            return f"❌ {exc}"
        except OperationalError:
            return "❌ Lỗi cơ sở dữ liệu khi gửi lệnh."

        if res["status"] == "failed":
            return "❌ Không thể gửi lệnh còi (MQTT chưa kết nối)."
        action_text = "BẬT" if buzzer_state else "TẮT"
        return f"🔔 Đã gửi lệnh {action_text} còi cho {target_device.name} ({target_device.device_id})."

    def _handle_silence_command(self, args: list[str]) -> str:
        if self.command_service is None:
            return "❌ Chức năng điều khiển chưa được kết nối với hệ thống lệnh."

        target_device, _rem, err = self._resolve_device_for_command(args, "/silence esp32-01")
        if err is not None:
            return err
        assert target_device is not None

        try:
            res = self.command_service.send_command(
                target_device.device_id, mode="manual", fan=False, buzzer=False
            )
        except DeviceOfflineError:
            return f"🔌 Thiết bị {target_device.device_id} đang offline, không thể gửi lệnh."
        except DeviceNotFoundError as exc:
            return f"❌ {exc}"
        except OperationalError:
            return "❌ Lỗi cơ sở dữ liệu khi gửi lệnh."

        if res["status"] == "failed":
            return "❌ Không thể gửi lệnh tắt còi & quạt (MQTT chưa kết nối)."
        return (
            f"🔇 Đã chuyển {target_device.name} ({target_device.device_id}) sang MANUAL "
            "và gửi lệnh TẮT cả còi lẫn quạt."
        )

    def _build_command_reply(self, text: str) -> Optional[str]:
        parts = text.strip().split()
        cmd = parts[0].split("@")[0].lower() if parts else ""
        args = parts[1:]
        if not cmd.startswith("/"):
            return None

        if cmd in ("/start", "/help"):
            return (
                "🤖 AirGuard IoT — Danh sách lệnh:\n"
                "/panel — Mở bảng nút bấm điều khiển nhanh (Auto/Manual/Quạt/Còi)\n"
                "/status — Trạng thái hệ thống & số thiết bị\n"
                "/devices — Chi tiết thiết bị, ngưỡng & chỉ số cảm biến\n"
                "/alerts — Các cảnh báo đang mở\n"
                "/mode <auto|manual> — Chuyển chế độ tự động / thủ công\n"
                "/fan <on|off> — Bật / tắt quạt (khi ở Manual)\n"
                "/buzzer <on|off> — Bật / tắt còi (khi ở Manual)\n"
                "/silence — Chuyển Manual & tắt ngay cả còi lẫn quạt\n"
                "/set — Đổi ngưỡng từng cảm biến (VD: /set mq2 300 500, /set temp 35 45)\n"
                "/test — Kiểm tra kết nối bot Telegram"
            )

        if cmd == "/mode":
            return self._handle_mode_command(args)

        if cmd == "/fan":
            return self._handle_fan_command(args)

        if cmd == "/buzzer":
            return self._handle_buzzer_command(args)

        if cmd in ("/silence", "/tat"):
            return self._handle_silence_command(args)

        if cmd in ("/set", "/threshold", "/thresholds"):
            return self._handle_set_command(args)

        if cmd == "/test":
            return f"✅ AirGuard IoT: Bot hoạt động bình thường ({format_vn_time(utcnow())})"

        if cmd == "/status":
            snap = self.health.snapshot()

            def _tx(session):
                devices = repo.list_devices(session)
                online = sum(1 for d in devices if d.is_online)
                open_alerts = len(repo.list_alerts(session, only_open=True))
                return len(devices), online, open_alerts

            try:
                total, online, open_alerts = self.db.run_once(_tx)
                dev_line = f"Thiết bị: {online}/{total} Online | Cảnh báo mở: {open_alerts}"
            except OperationalError:
                dev_line = "Thiết bị: không truy vấn được DB"

            return (
                "📊 TRẠNG THÁI HỆ THỐNG\n"
                f"DB: {snap['db']} | MQTT: {snap['mqtt']} | Telegram: {snap['telegram']}\n"
                f"{dev_line}"
            )

        if cmd == "/devices":
            def _tx(session):
                devices = repo.list_devices(session)
                return [(d, repo.get_latest_telemetry(session, d.device_id)) for d in devices]

            try:
                items = self.db.run_once(_tx)
            except OperationalError:
                return "❌ Không truy vấn được cơ sở dữ liệu."

            if not items:
                return "📭 Chưa có thiết bị nào trong hệ thống."

            lines = ["📡 DANH SÁCH THIẾT BỊ:"]
            for d, latest in items:
                status_icon = "🟢 Online" if d.is_online else "🔴 Offline"
                fan_str = "Bật" if d.fan_on else "Tắt"
                buz_str = "Bật" if d.buzzer_on else "Tắt"
                if latest is not None:
                    mq2_str = str(latest.mq2_value) if latest.mq2_value is not None else "-"
                    temp_str = f"{float(latest.temp):.1f}°C" if latest.temp is not None else "-"
                    hum_str = f"{float(latest.hum):.0f}%" if latest.hum is not None else "-"
                    metrics = (
                        f"MQ-135: {latest.gas_value} | MQ-2: {mq2_str} | "
                        f"T/H: {temp_str}/{hum_str} | Mức: {latest.level.upper()}"
                    )
                else:
                    metrics = "Chưa có dữ liệu cảm biến"
                lines.append(
                    f"• {d.name} ({d.device_id}): {status_icon}\n"
                    f"  Mode: {d.mode.upper()} | Quạt: {fan_str} | Còi: {buz_str}\n"
                    f"  Ngưỡng MQ-135: {d.warn_level}/{d.danger_level} | "
                    f"MQ-2: {d.mq2_warn_level}/{d.mq2_danger_level} | "
                    f"Nhiệt: {float(d.temp_warn_level):g}/{float(d.temp_danger_level):g}°C | "
                    f"Ẩm: {float(d.hum_warn_level):g}/{float(d.hum_danger_level):g}% (v{d.config_version})\n"
                    f"  {metrics}"
                )
            return "\n".join(lines)

        if cmd == "/alerts":
            try:
                alerts = self.db.run_once(lambda s: repo.list_alerts(s, only_open=True, limit=10))
            except OperationalError:
                return "❌ Không truy vấn được cơ sở dữ liệu."

            if not alerts:
                return "✅ Hiện không có cảnh báo nào đang mở."

            lines = [f"⚠️ CẢNH BÁO ĐANG MỞ ({len(alerts)}):"]
            for a in alerts:
                mq2_str = str(a.mq2_value) if a.mq2_value is not None else "-"
                lines.append(
                    f"• #{a.id} [{a.level.upper()}] {a.device_id} ({a.sensor_type}): "
                    f"MQ-135={a.gas_value}, MQ-2={mq2_str} ({format_vn_time(a.triggered_at)})"
                )
            return "\n".join(lines)

        return "❓ Lệnh không hợp lệ. Gõ /help để xem danh sách lệnh."

    def _build_control_panel(self, args: list[str]) -> tuple[str, Optional[dict[str, Any]]]:
        """Build an interactive inline-keyboard control panel for a device."""
        target_device, _rem, err = self._resolve_device_for_command(args, "/panel esp32-01")
        if err is not None:
            return err, None
        assert target_device is not None

        did = target_device.device_id
        status_icon = "🟢 Online" if target_device.is_online else "🔴 Offline"
        fan_str = "BẬT" if target_device.fan_on else "TẮT"
        buz_str = "BẬT" if target_device.buzzer_on else "TẮT"
        text = (
            f"🎛️ BẢNG ĐIỀU KHIỂN — {target_device.name} ({did})\n"
            f"Trạng thái: {status_icon} | Chế độ: {target_device.mode.upper()}\n"
            f"Quạt: {fan_str} | Còi: {buz_str}\n"
            f"Ngưỡng: MQ-135 ({target_device.warn_level}/{target_device.danger_level}) | "
            f"MQ-2 ({target_device.mq2_warn_level}/{target_device.mq2_danger_level}) | "
            f"Nhiệt ({float(target_device.temp_warn_level):g}/{float(target_device.temp_danger_level):g}°C) | "
            f"Ẩm ({float(target_device.hum_warn_level):g}/{float(target_device.hum_danger_level):g}%)\n\n"
            "Bấm nút bên dưới để điều khiển trực tiếp:"
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "🤖 Chế độ AUTO", "callback_data": f"ctl:mode:auto:{did}"},
                    {"text": "✋ Chế độ MANUAL", "callback_data": f"ctl:mode:manual:{did}"},
                ],
                [
                    {"text": "🌀 Bật Quạt", "callback_data": f"ctl:fan:on:{did}"},
                    {"text": "⛔ Tắt Quạt", "callback_data": f"ctl:fan:off:{did}"},
                ],
                [
                    {"text": "🔔 Bật Còi", "callback_data": f"ctl:buzzer:on:{did}"},
                    {"text": "🔇 Tắt Còi", "callback_data": f"ctl:buzzer:off:{did}"},
                ],
                [
                    {"text": "🛑 Tắt ngay Còi & Quạt (Manual)", "callback_data": f"ctl:silence:{did}"},
                ],
                [
                    {"text": "🔄 Làm mới trạng thái", "callback_data": f"ctl:refresh:{did}"},
                ],
            ]
        }
        return text, keyboard

    def _handle_callback_data(self, data: str) -> str:
        parts = data.split(":")
        if len(parts) < 3 or parts[0] != "ctl":
            return "❓ Thao tác không hợp lệ."
        action = parts[1]
        if action == "mode" and len(parts) == 4:
            return self._handle_mode_command([parts[3], parts[2]])
        if action == "fan" and len(parts) == 4:
            return self._handle_fan_command([parts[3], parts[2]])
        if action == "buzzer" and len(parts) == 4:
            return self._handle_buzzer_command([parts[3], parts[2]])
        if action == "silence" and len(parts) == 3:
            return self._handle_silence_command([parts[2]])
        if action == "refresh" and len(parts) == 3:
            return self._build_command_reply("/devices") or ""
        return "❓ Thao tác không hợp lệ."

    def poll_commands_once(self) -> int:
        """Poll incoming Telegram updates and reply to authorized chat_id commands/callbacks."""
        if not self.is_configured:
            return 0

        try:
            updates = self._poller(self.bot_token, self._update_offset)
        except Exception as exc:
            logger.debug("Telegram getUpdates failed: %s", exc)
            return 0

        handled = 0
        for upd in updates:
            upd_id = upd.get("update_id")
            if isinstance(upd_id, int):
                self._update_offset = upd_id + 1

            cb = upd.get("callback_query")
            if isinstance(cb, dict):
                cb_id = str(cb.get("id", ""))
                cb_msg = cb.get("message") or {}
                cb_chat_id = str((cb_msg.get("chat") or {}).get("id", ""))
                cb_data = str(cb.get("data") or "")
                if cb_chat_id != self.chat_id or not cb_data:
                    continue
                reply = self._handle_callback_data(cb_data)
                if self._sender is default_telegram_sender and cb_id:
                    answer_callback_query(self.bot_token, cb_id, "Đã nhận lệnh")
                if reply:
                    try:
                        self._sender(self.bot_token, self.chat_id, reply)
                        handled += 1
                    except Exception as exc:
                        logger.warning("Failed to reply Telegram callback '%s': %s", cb_data, exc)
                continue

            msg = upd.get("message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            text = msg.get("text") or ""
            if chat_id != self.chat_id or not text:
                continue

            parts = text.strip().split()
            cmd = parts[0].split("@")[0].lower() if parts else ""
            if cmd in ("/panel", "/menu"):
                panel_text, keyboard = self._build_control_panel(parts[1:])
                try:
                    if keyboard is not None and self._sender is default_telegram_sender:
                        send_telegram_with_keyboard(self.bot_token, self.chat_id, panel_text, keyboard)
                    else:
                        self._sender(self.bot_token, self.chat_id, panel_text)
                    handled += 1
                except Exception as exc:
                    logger.warning("Failed to send Telegram control panel: %s", exc)
                continue

            reply = self._build_command_reply(text)
            if reply is None:
                continue

            try:
                self._sender(self.bot_token, self.chat_id, reply)
                handled += 1
            except Exception as exc:
                logger.warning("Failed to reply Telegram command '%s': %s", text, exc)

        if updates and self._poller is default_telegram_poller and self._update_offset is not None:
            try:
                self._poller(self.bot_token, self._update_offset)
            except Exception:
                pass

        return handled

    def process_once(self) -> int:
        """Process one batch of pending notifications. Returns number sent successfully."""
        if not self.is_configured:
            self.health.set_telegram("pending")
            return 0

        try:
            pending = self.db.run_once(lambda s: repo.fetch_pending_notifications(s, limit=20))
        except OperationalError:
            return 0

        if not pending:
            return 0

        sent_count = 0
        for idx, notif in enumerate(pending):
            if self._stop_event.is_set():
                break
            if idx > 0 and self.send_interval > 0:
                self._stop_event.wait(self.send_interval)
                if self._stop_event.is_set():
                    break
            try:
                self._sender(self.bot_token, self.chat_id, notif.message)
                now = utcnow()

                def _mark_sent(session, nid=notif.id, ts=now):
                    row = session.get(type(notif), nid)
                    if row is not None:
                        row.status = "sent"
                        row.sent_at = ts
                        row.last_error = None

                self.db.run_once(_mark_sent)
                self.health.set_telegram("up")
                sent_count += 1
            except Exception as exc:
                err_text = str(exc)[:480]
                logger.warning(
                    "Telegram send failed for notification id=%d (attempt %d/%d): %s",
                    notif.id,
                    notif.attempts + 1,
                    MAX_TELEGRAM_ATTEMPTS,
                    err_text,
                )

                def _mark_retry_or_fail(session, nid=notif.id, err=err_text):
                    row = session.get(type(notif), nid)
                    if row is None:
                        return
                    row.attempts += 1
                    row.last_error = err
                    if row.attempts >= MAX_TELEGRAM_ATTEMPTS:
                        row.status = "failed"

                try:
                    self.db.run_once(_mark_retry_or_fail)
                except OperationalError:
                    pass
                self.health.set_telegram("down")

        return sent_count
