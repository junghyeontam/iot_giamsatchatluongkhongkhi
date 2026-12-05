"""Processing service: telemetry ingestion, alerts, offline detection, and buffer flush."""

from datetime import datetime, timezone
import logging
import threading
from typing import Callable, Optional

from sqlalchemy.exc import OperationalError

from ..data import repository as repo
from ..data.db import Database
from ..data.models import utcnow
from ..health import BufferedTelemetry, SystemHealth
from ..ingest.schemas import StatusPayload, TelemetryPayload
from ..notify.templates import (
    format_alert_message,
    format_cleared_message,
    format_offline_message,
    format_online_message,
)
from .rules import evaluate_alert_transition, evaluate_combined_level, is_device_offline

logger = logging.getLogger(__name__)

DANGER_ALERT_REPEAT_COUNT = 5


def _iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ProcessingService:
    """Handles telemetry, status/LWT, alert lifecycle, offline sweeps, and DB recovery flush."""

    def __init__(
        self,
        db: Database,
        health: SystemHealth,
        broadcast: Optional[Callable[[dict], None]] = None,
        danger_repeat_count: int = DANGER_ALERT_REPEAT_COUNT,
    ) -> None:
        self.db = db
        self.health = health
        self._broadcast = broadcast or (lambda _event: None)
        self.danger_repeat_count = max(1, danger_repeat_count)
        self._lock = threading.Lock()
        self._clear_streaks: dict[str, int] = {}
        self._last_levels: dict[str, str] = {}

    def _enqueue_alert_notifications(
        self,
        session,
        *,
        device,
        alert_id: int,
        level: str,
        gas_value: int,
        mq2_value: Optional[int],
        sensor_type: str,
        triggered_at: datetime,
        temp_value: Optional[float] = None,
        hum_value: Optional[float] = None,
    ) -> None:
        """Enqueue 5 burst Telegram alerts for DANGER level, or 1 for WARNING."""
        base_message = format_alert_message(
            device.name,
            device.location,
            level,
            gas_value,
            triggered_at,
            mq2_value=mq2_value,
            sensor_type=sensor_type,
            temp_value=temp_value,
            hum_value=hum_value,
        )
        repeat_count = self.danger_repeat_count if level == "danger" else 1
        for idx in range(1, repeat_count + 1):
            message = (
                f"{base_message}\n🚨 Báo động nguy hiểm ({idx}/{repeat_count})"
                if repeat_count > 1
                else base_message
            )
            repo.enqueue_notification(
                session,
                message=message,
                alert_id=alert_id,
                device_id=device.device_id,
            )

    def set_broadcast(self, fn: Callable[[dict], None]) -> None:
        self._broadcast = fn

    def _emit(self, event: dict) -> None:
        try:
            self._broadcast(event)
        except Exception:
            logger.exception("WebSocket broadcast error for event=%s", event.get("type"))

    def _buffer_and_emit_telemetry(
        self, device_id: str, recorded_at: datetime, payload: TelemetryPayload
    ) -> None:
        """Buffer telemetry in memory during DB outage and push live WebSocket update."""
        self.health.buffer_telemetry(
            BufferedTelemetry(
                device_id=device_id,
                recorded_at=recorded_at,
                gas_value=payload.gas,
                mq2_value=payload.mq2,
                temp=payload.temp,
                hum=payload.hum,
                level=payload.level,
            )
        )
        self._emit(
            {
                "type": "telemetry",
                "deviceId": device_id,
                "ts": _iso_utc(recorded_at),
                "gas": payload.gas,
                "mq2": payload.mq2,
                "temp": payload.temp,
                "hum": payload.hum,
                "level": payload.level,
            }
        )

    def handle_telemetry(self, device_id: str, payload: TelemetryPayload) -> None:
        now = utcnow()
        recorded_at = (
            datetime.fromtimestamp(payload.ts, tz=timezone.utc).replace(tzinfo=None)
            if payload.ts > 0
            else now
        )

        # Avoid blocking the paho-mqtt network loop (30s keepalive) if DB is already down
        if self.health.snapshot()["db"] == "down":
            self._buffer_and_emit_telemetry(device_id, recorded_at, payload)
            return

        # Compute tentative level for buffer fallback if DB is down
        events_to_emit: list[dict] = []

        def _tx(session):
            device = repo.get_device(session, device_id)
            if device is None:
                logger.warning("Ignoring telemetry for unknown device=%s", device_id)
                return

            was_online = device.is_online
            had_seen_before = device.last_seen_at is not None

            with self._lock:
                prev_level = self._last_levels.get(device_id, "normal")
                streak = self._clear_streaks.get(device_id, 0)

            open_alert = repo.get_open_alert(session, device_id)
            open_level = open_alert.level if open_alert is not None else None
            effective_current = open_level or prev_level

            computed_level = evaluate_combined_level(
                current_level=effective_current,  # type: ignore[arg-type]
                gas=payload.gas,
                warn_level=device.warn_level,
                danger_level=device.danger_level,
                mq2=payload.mq2,
                mq2_warn=device.mq2_warn_level,
                mq2_danger=device.mq2_danger_level,
                temp=payload.temp,
                temp_warn=float(device.temp_warn_level),
                temp_danger=float(device.temp_danger_level),
                hum=payload.hum,
                hum_warn=float(device.hum_warn_level),
                hum_danger=float(device.hum_danger_level),
            )

            repo.insert_telemetry(
                session=session,
                device_id=device_id,
                recorded_at=recorded_at,
                gas_value=payload.gas,
                mq2_value=payload.mq2,
                temp=payload.temp,
                hum=payload.hum,
                level=computed_level,
            )

            state_changed = (
                (not was_online)
                or (device.mode != payload.mode)
                or (device.fan_on != payload.fan)
                or (device.buzzer_on != payload.buzzer)
            )
            device.last_seen_at = now
            device.mode = payload.mode
            device.fan_on = payload.fan
            device.buzzer_on = payload.buzzer
            device.is_online = True

            if state_changed:
                if not was_online and had_seen_before:
                    repo.enqueue_notification(
                        session,
                        message=format_online_message(device.name),
                        device_id=device_id,
                    )
                events_to_emit.append(
                    {
                        "type": "status",
                        "deviceId": device_id,
                        "isOnline": True,
                        "mode": device.mode,
                        "fanOn": device.fan_on,
                        "buzzerOn": device.buzzer_on,
                    }
                )

            # Evaluate alert transition (Section 8.3)
            decision = evaluate_alert_transition(
                open_alert_level=open_level,  # type: ignore[arg-type]
                gas=payload.gas,
                warn_level=device.warn_level,
                danger_level=device.danger_level,
                clear_streak=streak,
                now=now,
                last_notified_at=(open_alert.notified_at or open_alert.triggered_at)
                if open_alert is not None
                else None,
                mq2=payload.mq2,
                mq2_warn=device.mq2_warn_level,
                mq2_danger=device.mq2_danger_level,
                temp=payload.temp,
                temp_warn=float(device.temp_warn_level),
                temp_danger=float(device.temp_danger_level),
                hum=payload.hum,
                hum_warn=float(device.hum_warn_level),
                hum_danger=float(device.hum_danger_level),
            )

            with self._lock:
                self._clear_streaks[device_id] = decision.clear_streak
                self._last_levels[device_id] = decision.level

            if decision.action in ("open", "escalate"):
                if open_alert is not None:
                    open_alert.cleared_at = now
                new_alert = repo.create_alert(
                    session=session,
                    device_id=device_id,
                    level=decision.level,
                    gas_value=payload.gas,
                    triggered_at=now,
                    notified_at=now,
                    sensor_type=decision.sensor_type,
                    mq2_value=payload.mq2,
                )
                self._enqueue_alert_notifications(
                    session,
                    device=device,
                    alert_id=new_alert.id,
                    level=decision.level,
                    gas_value=payload.gas,
                    mq2_value=payload.mq2,
                    sensor_type=decision.sensor_type,
                    triggered_at=now,
                    temp_value=payload.temp,
                    hum_value=payload.hum,
                )
                events_to_emit.append(
                    {
                        "type": "alert",
                        "deviceId": device_id,
                        "alertId": new_alert.id,
                        "level": new_alert.level,
                        "sensorType": new_alert.sensor_type,
                        "gas": new_alert.gas_value,
                        "mq2": new_alert.mq2_value,
                        "state": "open",
                    }
                )
            elif decision.action == "clear" and open_alert is not None:
                open_alert.cleared_at = now
                repo.enqueue_notification(
                    session=session,
                    message=format_cleared_message(device.name, device.location),
                    alert_id=open_alert.id,
                    device_id=device_id,
                )
                events_to_emit.append(
                    {
                        "type": "alert",
                        "deviceId": device_id,
                        "alertId": open_alert.id,
                        "level": open_alert.level,
                        "sensorType": open_alert.sensor_type,
                        "gas": payload.gas,
                        "mq2": payload.mq2,
                        "state": "cleared",
                    }
                )
            elif decision.action == "remind" and open_alert is not None:
                open_alert.notified_at = now
                self._enqueue_alert_notifications(
                    session,
                    device=device,
                    alert_id=open_alert.id,
                    level=open_alert.level,
                    gas_value=payload.gas,
                    mq2_value=payload.mq2,
                    sensor_type=decision.sensor_type,
                    triggered_at=now,
                    temp_value=payload.temp,
                    hum_value=payload.hum,
                )

            events_to_emit.insert(
                0,
                {
                    "type": "telemetry",
                    "deviceId": device_id,
                    "ts": _iso_utc(recorded_at),
                    "gas": payload.gas,
                    "mq2": payload.mq2,
                    "temp": payload.temp,
                    "hum": payload.hum,
                    "level": computed_level,
                },
            )

        try:
            self.db.execute_with_retry(_tx)
            for evt in events_to_emit:
                self._emit(evt)
        except OperationalError:
            # Section 8.7: buffer up to 1000 telemetry records while DB is unavailable
            self._buffer_and_emit_telemetry(device_id, recorded_at, payload)

    def handle_status(self, device_id: str, payload: StatusPayload) -> None:
        """Handle device status message including broker LWT online=false (Section 8.4)."""
        now = utcnow()
        event_to_emit: Optional[dict] = None

        def _tx(session):
            nonlocal event_to_emit
            device = repo.get_device(session, device_id)
            if device is None:
                logger.warning("Ignoring status for unknown device=%s", device_id)
                return

            was_online = device.is_online
            had_seen_before = device.last_seen_at is not None

            if payload.online:
                device.is_online = True
                device.last_seen_at = now
                if not was_online and had_seen_before:
                    repo.enqueue_notification(
                        session,
                        message=format_online_message(device.name),
                        device_id=device_id,
                    )
            else:
                device.is_online = False
                if was_online:
                    repo.enqueue_notification(
                        session,
                        message=format_offline_message(device.name),
                        device_id=device_id,
                    )

            event_to_emit = {
                "type": "status",
                "deviceId": device_id,
                "isOnline": device.is_online,
                "mode": device.mode,
                "fanOn": device.fan_on,
                "buzzerOn": device.buzzer_on,
            }

        try:
            self.db.execute_with_retry(_tx)
            if event_to_emit is not None:
                self._emit(event_to_emit)
        except OperationalError:
            logger.error("DB unavailable while handling status for device=%s", device_id)

    def check_offline_devices(self, now: Optional[datetime] = None) -> list[str]:
        """Mark devices offline if no telemetry/status for > 30s (Section 8.4)."""
        check_time = now or utcnow()
        marked_offline: list[str] = []
        events_to_emit: list[dict] = []

        def _tx(session):
            for device in repo.get_online_devices(session):
                if is_device_offline(device.last_seen_at, check_time):
                    device.is_online = False
                    marked_offline.append(device.device_id)
                    repo.enqueue_notification(
                        session,
                        message=format_offline_message(device.name),
                        device_id=device.device_id,
                    )
                    events_to_emit.append(
                        {
                            "type": "status",
                            "deviceId": device.device_id,
                            "isOnline": False,
                            "mode": device.mode,
                            "fanOn": device.fan_on,
                            "buzzerOn": device.buzzer_on,
                        }
                    )

        try:
            self.db.run_once(_tx)
            for evt in events_to_emit:
                self._emit(evt)
        except OperationalError:
            logger.debug("Skipping offline sweep while DB is down")

        return marked_offline

    def flush_buffered_telemetry(self) -> int:
        """Flush in-memory telemetry buffer to SQL Server once DB recovers (T22)."""
        items = self.health.pop_buffered_telemetry()
        if not items:
            return 0

        def _tx(session):
            for item in items:
                if repo.get_device(session, item.device_id) is None:
                    continue
                repo.insert_telemetry(
                    session=session,
                    device_id=item.device_id,
                    recorded_at=item.recorded_at,
                    gas_value=item.gas_value,
                    mq2_value=item.mq2_value,
                    temp=item.temp,
                    hum=item.hum,
                    level=item.level,
                )

        try:
            self.db.run_once(_tx)
            logger.info("Flushed %d buffered telemetry records to SQL Server", len(items))
            return len(items)
        except OperationalError:
            self.health.requeue_front(items)
            return 0
