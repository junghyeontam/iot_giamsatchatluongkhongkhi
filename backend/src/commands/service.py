"""Command control (cmd/ack) and threshold configuration (config/config_ack) service.

Implements Sections 8.5 and 8.6 of spec.md.
"""

from dataclasses import dataclass
import json
import logging
import threading
from typing import Any, Callable, Optional

from ..data import repository as repo
from ..data.db import Database
from ..data.models import utcnow
from ..ingest.schemas import AckPayload, ConfigAckPayload

logger = logging.getLogger(__name__)


class DeviceNotFoundError(Exception):
    pass


class DeviceOfflineError(Exception):
    pass


class CommandConflictError(Exception):
    pass


class InvalidThresholdsError(Exception):
    pass


@dataclass
class ConfigUpdateResult:
    device_id: str
    warn: int
    danger: int
    mq2_warn: int
    mq2_danger: int
    temp_warn: float
    temp_danger: float
    hum_warn: float
    hum_danger: float
    config_version: int
    config_applied_version: Optional[int]
    config_status: str  # "applied" | "pending"


class CommandService:
    """Manages cmd dispatch/retry/timeout and retained threshold config synchronization."""

    def __init__(
        self,
        db: Database,
        publish: Callable[[str, dict[str, Any], int, bool], bool],
        broadcast: Optional[Callable[[dict], None]] = None,
        cmd_retry_seconds: float = 5.0,
        cmd_timeout_seconds: float = 10.0,
        config_wait_seconds: float = 5.0,
    ) -> None:
        self.db = db
        self._publish = publish
        self._broadcast = broadcast or (lambda _evt: None)
        self.cmd_retry_seconds = cmd_retry_seconds
        self.cmd_timeout_seconds = cmd_timeout_seconds
        self.config_wait_seconds = config_wait_seconds

        self._lock = threading.Lock()
        self._pending_cmd_events: dict[str, threading.Event] = {}
        self._pending_cfg_events: dict[tuple[str, int], tuple[threading.Event, list[str]]] = {}

    def set_broadcast(self, fn: Callable[[dict], None]) -> None:
        self._broadcast = fn

    def _emit(self, event: dict) -> None:
        try:
            self._broadcast(event)
        except Exception:
            logger.exception("WebSocket broadcast error for event=%s", event.get("type"))

    def send_command(
        self,
        device_id: str,
        mode: Optional[str] = None,
        fan: Optional[bool] = None,
        buzzer: Optional[bool] = None,
        issued_by: Optional[int] = None,
    ) -> dict[str, Any]:
        """Create Commands row, publish MQTT cmd, retry once at 5s, timeout at 10s (Section 8.5)."""
        if mode is None and fan is None and buzzer is None:
            raise ValueError("At least one of 'mode', 'fan', or 'buzzer' must be provided")

        payload_body: dict[str, Any] = {}
        if mode is not None:
            payload_body["mode"] = mode
        if fan is not None:
            payload_body["fan"] = fan
        if buzzer is not None:
            payload_body["buzzer"] = buzzer

        def _create_tx(session):
            device = repo.get_device(session, device_id)
            if device is None:
                raise DeviceNotFoundError(f"Device '{device_id}' not found")
            if not device.is_online:
                raise DeviceOfflineError(f"Device '{device_id}' is offline")

            effective_mode = mode if mode is not None else device.mode
            if (fan is not None or buzzer is not None) and effective_mode == "auto":
                raise CommandConflictError(
                    "Cannot control fan or buzzer directly while device is in 'auto' mode"
                )

            cmd = repo.create_command(
                session=session,
                device_id=device_id,
                payload_json=json.dumps(payload_body),
                issued_by=issued_by,
                status="pending",
            )
            return cmd.id

        cmd_id = self.db.run_once(_create_tx)

        mqtt_payload = {"id": cmd_id, **payload_body}
        topic = f"airguard/{device_id}/cmd"

        ack_event = threading.Event()
        with self._lock:
            self._pending_cmd_events[cmd_id] = ack_event

        published = self._publish(topic, mqtt_payload, 1, False)
        now = utcnow()
        new_status = "sent" if published else "failed"

        def _mark_sent(session):
            cmd = repo.get_command(session, cmd_id)
            if cmd is not None and cmd.status == "pending":
                cmd.status = new_status
                if published:
                    cmd.sent_at = now

        self.db.run_once(_mark_sent)
        self._emit(
            {
                "type": "command",
                "deviceId": device_id,
                "commandId": cmd_id,
                "status": new_status,
            }
        )

        if published:
            watcher = threading.Thread(
                target=self._watch_command_ack,
                args=(device_id, cmd_id, topic, mqtt_payload, ack_event),
                name=f"cmd-watch-{cmd_id[:8]}",
                daemon=True,
            )
            watcher.start()
        else:
            with self._lock:
                self._pending_cmd_events.pop(cmd_id, None)

        return {"commandId": cmd_id, "status": new_status}

    def _watch_command_ack(
        self,
        device_id: str,
        cmd_id: str,
        topic: str,
        mqtt_payload: dict[str, Any],
        ack_event: threading.Event,
    ) -> None:
        try:
            # Wait up to 5 seconds before retrying once
            if ack_event.wait(self.cmd_retry_seconds):
                return

            logger.info("No ack for command %s after %.1fs; retrying once", cmd_id, self.cmd_retry_seconds)
            self._publish(topic, mqtt_payload, 1, False)

            remaining = max(0.0, self.cmd_timeout_seconds - self.cmd_retry_seconds)
            if ack_event.wait(remaining):
                return

            def _mark_timeout(session):
                cmd = repo.get_command(session, cmd_id)
                if cmd is not None and cmd.status in ("pending", "sent"):
                    cmd.status = "timeout"
                    return True
                return False

            timed_out = self.db.run_once(_mark_timeout)
            if timed_out:
                logger.warning("Command %s timed out after %.1fs", cmd_id, self.cmd_timeout_seconds)
                self._emit(
                    {
                        "type": "command",
                        "deviceId": device_id,
                        "commandId": cmd_id,
                        "status": "timeout",
                    }
                )
        except Exception:
            logger.exception("Error watching ack for command %s", cmd_id)
        finally:
            with self._lock:
                self._pending_cmd_events.pop(cmd_id, None)

    def handle_ack(self, device_id: str, payload: AckPayload) -> None:
        """Process MQTT ack message from device (Section 8.5)."""
        with self._lock:
            ev = self._pending_cmd_events.pop(payload.id, None)
        if ev is not None:
            ev.set()

        now = utcnow()
        events_to_emit: list[dict] = []

        def _tx(session):
            cmd = repo.get_command(session, payload.id, device_id=device_id)
            if cmd is None:
                logger.warning("Received ack for unknown command id=%s device=%s", payload.id, device_id)
                return

            cmd.ack_payload = json.dumps(payload.model_dump(exclude={"token"}))
            cmd.acked_at = now
            cmd.status = "failed" if payload.status == "error" else "acked"

            device = repo.get_device(session, device_id)
            if device is not None:
                device.last_seen_at = now
                device.is_online = True
                if payload.status == "ok":
                    if payload.mode is not None:
                        device.mode = payload.mode
                    if payload.fan is not None:
                        device.fan_on = payload.fan
                    if payload.buzzer is not None:
                        device.buzzer_on = payload.buzzer
                events_to_emit.append(
                    {
                        "type": "status",
                        "deviceId": device_id,
                        "isOnline": device.is_online,
                        "mode": device.mode,
                        "fanOn": device.fan_on,
                        "buzzerOn": device.buzzer_on,
                    }
                )

            events_to_emit.append(
                {
                    "type": "command",
                    "deviceId": device_id,
                    "commandId": cmd.id,
                    "status": cmd.status,
                }
            )

        self.db.execute_with_retry(_tx)
        for evt in events_to_emit:
            self._emit(evt)

    def update_thresholds(
        self,
        device_id: str,
        warn: int,
        danger: int,
        mq2_warn: Optional[int] = None,
        mq2_danger: Optional[int] = None,
        temp_warn: Optional[float] = None,
        temp_danger: Optional[float] = None,
        hum_warn: Optional[float] = None,
        hum_danger: Optional[float] = None,
    ) -> ConfigUpdateResult:
        """Update warn/danger (MQ-135, MQ-2, DHT11), bump ConfigVersion, publish retained config."""
        if not (0 < warn < danger):
            raise InvalidThresholdsError("MQ-135 thresholds must satisfy 0 < warn < danger")
        if (mq2_warn is None) != (mq2_danger is None):
            raise InvalidThresholdsError("Provide both mq2Warn and mq2Danger together")
        if mq2_warn is not None and mq2_danger is not None and not (0 < mq2_warn < mq2_danger):
            raise InvalidThresholdsError("MQ-2 thresholds must satisfy 0 < mq2Warn < mq2Danger")
        if (temp_warn is None) != (temp_danger is None):
            raise InvalidThresholdsError("Provide both tempWarn and tempDanger together")
        if temp_warn is not None and temp_danger is not None and not (0 < temp_warn < temp_danger <= 100):
            raise InvalidThresholdsError("DHT11 temp thresholds must satisfy 0 < tempWarn < tempDanger <= 100")
        if (hum_warn is None) != (hum_danger is None):
            raise InvalidThresholdsError("Provide both humWarn and humDanger together")
        if hum_warn is not None and hum_danger is not None and not (0 < hum_warn < hum_danger <= 100):
            raise InvalidThresholdsError("DHT11 humidity thresholds must satisfy 0 < humWarn < humDanger <= 100")

        def _update_tx(session):
            device = repo.get_device(session, device_id)
            if device is None:
                raise DeviceNotFoundError(f"Device '{device_id}' not found")
            repo.update_device_thresholds(
                session,
                device,
                warn,
                danger,
                mq2_warn,
                mq2_danger,
                temp_warn,
                temp_danger,
                hum_warn,
                hum_danger,
            )
            return (
                device.config_version,
                device.config_applied_version,
                device.mq2_warn_level,
                device.mq2_danger_level,
                float(device.temp_warn_level),
                float(device.temp_danger_level),
                float(device.hum_warn_level),
                float(device.hum_danger_level),
            )

        (
            new_version,
            prev_applied,
            eff_mq2_warn,
            eff_mq2_danger,
            eff_temp_warn,
            eff_temp_danger,
            eff_hum_warn,
            eff_hum_danger,
        ) = self.db.run_once(_update_tx)

        wait_event = threading.Event()
        ack_statuses: list[str] = []
        key = (device_id, new_version)
        with self._lock:
            self._pending_cfg_events[key] = (wait_event, ack_statuses)

        topic = f"airguard/{device_id}/config"
        payload = {
            "warn": warn,
            "danger": danger,
            "mq2Warn": eff_mq2_warn,
            "mq2Danger": eff_mq2_danger,
            "tempWarn": eff_temp_warn,
            "tempDanger": eff_temp_danger,
            "humWarn": eff_hum_warn,
            "humDanger": eff_hum_danger,
            "v": new_version,
        }
        published = self._publish(topic, payload, 1, True)

        acked = wait_event.wait(self.config_wait_seconds) if published else False
        with self._lock:
            self._pending_cfg_events.pop(key, None)

        if acked and ack_statuses and ack_statuses[-1] == "ok":
            return ConfigUpdateResult(
                device_id=device_id,
                warn=warn,
                danger=danger,
                mq2_warn=eff_mq2_warn,
                mq2_danger=eff_mq2_danger,
                temp_warn=eff_temp_warn,
                temp_danger=eff_temp_danger,
                hum_warn=eff_hum_warn,
                hum_danger=eff_hum_danger,
                config_version=new_version,
                config_applied_version=new_version,
                config_status="applied",
            )

        # Not acked within 5s -> caller returns HTTP 202 with configStatus="pending"
        self._emit(
            {
                "type": "config",
                "deviceId": device_id,
                "warn": warn,
                "danger": danger,
                "mq2Warn": eff_mq2_warn,
                "mq2Danger": eff_mq2_danger,
                "tempWarn": eff_temp_warn,
                "tempDanger": eff_temp_danger,
                "humWarn": eff_hum_warn,
                "humDanger": eff_hum_danger,
                "configVersion": new_version,
                "appliedVersion": prev_applied,
                "status": "pending",
            }
        )
        return ConfigUpdateResult(
            device_id=device_id,
            warn=warn,
            danger=danger,
            mq2_warn=eff_mq2_warn,
            mq2_danger=eff_mq2_danger,
            temp_warn=eff_temp_warn,
            temp_danger=eff_temp_danger,
            hum_warn=eff_hum_warn,
            hum_danger=eff_hum_danger,
            config_version=new_version,
            config_applied_version=prev_applied,
            config_status="pending",
        )

    def handle_config_ack(self, device_id: str, payload: ConfigAckPayload) -> None:
        """Process MQTT config_ack from device (Sections 6.6 & 8.6)."""
        now = utcnow()
        event_to_emit: Optional[dict] = None

        if payload.status == "ok":
            def _tx(session):
                nonlocal event_to_emit
                device = repo.update_device_applied_version(session, device_id, payload.v)
                if device is None:
                    logger.warning("config_ack for unknown device=%s", device_id)
                    return
                device.last_seen_at = now
                device.is_online = True
                status_str = (
                    "applied"
                    if device.config_applied_version == device.config_version
                    else "pending"
                )
                event_to_emit = {
                    "type": "config",
                    "deviceId": device_id,
                    "warn": device.warn_level,
                    "danger": device.danger_level,
                    "mq2Warn": device.mq2_warn_level,
                    "mq2Danger": device.mq2_danger_level,
                    "tempWarn": float(device.temp_warn_level),
                    "tempDanger": float(device.temp_danger_level),
                    "humWarn": float(device.hum_warn_level),
                    "humDanger": float(device.hum_danger_level),
                    "configVersion": device.config_version,
                    "appliedVersion": device.config_applied_version,
                    "status": status_str,
                }

            self.db.execute_with_retry(_tx)
        else:
            logger.warning(
                "Device %s rejected config v=%d with status=%s",
                device_id,
                payload.v,
                payload.status,
            )

        with self._lock:
            waiter = self._pending_cfg_events.get((device_id, payload.v))
            if waiter is not None:
                wait_ev, statuses = waiter
                statuses.append(payload.status)
                wait_ev.set()

        if event_to_emit is not None:
            self._emit(event_to_emit)
