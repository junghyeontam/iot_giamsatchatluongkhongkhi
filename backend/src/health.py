"""Shared runtime system health state & telemetry memory buffer (Section 8.7)."""

from collections import deque
from dataclasses import dataclass
import logging
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

TELEMETRY_BUFFER_MAX = 1000


@dataclass
class BufferedTelemetry:
    device_id: str
    recorded_at: Any
    gas_value: int
    temp: Optional[float]
    hum: Optional[float]
    level: str
    mq2_value: Optional[int] = None


class SystemHealth:
    """Tracks up/down/pending status of mqtt, db, telegram and buffers telemetry during DB outages."""

    def __init__(self, on_change: Optional[Callable[[dict], None]] = None) -> None:
        self._lock = threading.Lock()
        self._mqtt = "down"
        self._db = "down"
        self._telegram = "pending"
        self._on_change = on_change
        self._telemetry_buffer: deque[BufferedTelemetry] = deque()

    def set_change_callback(self, callback: Callable[[dict], None]) -> None:
        with self._lock:
            self._on_change = callback

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return {
                "mqtt": self._mqtt,
                "db": self._db,
                "telegram": self._telegram,
            }

    def _update(self, attr: str, value: str) -> None:
        changed = False
        cb = None
        snap = None
        with self._lock:
            if getattr(self, attr) != value:
                setattr(self, attr, value)
                changed = True
                cb = self._on_change
                snap = {
                    "mqtt": self._mqtt,
                    "db": self._db,
                    "telegram": self._telegram,
                }
        if changed and cb is not None and snap is not None:
            try:
                cb(snap)
            except Exception:
                logger.exception("Error invoking system health callback")

    def set_mqtt(self, status: str) -> None:
        self._update("_mqtt", status)

    def set_db(self, status: str) -> None:
        self._update("_db", status)

    def set_telegram(self, status: str) -> None:
        self._update("_telegram", status)

    def buffer_telemetry(self, item: BufferedTelemetry) -> None:
        """Keep at most 1000 telemetry records in memory while DB is down (Section 8.7)."""
        with self._lock:
            if len(self._telemetry_buffer) >= TELEMETRY_BUFFER_MAX:
                dropped = self._telemetry_buffer.popleft()
                logger.warning(
                    "Telemetry memory buffer full (%d); dropped oldest sample for device=%s at %s",
                    TELEMETRY_BUFFER_MAX,
                    dropped.device_id,
                    dropped.recorded_at,
                )
            self._telemetry_buffer.append(item)

    def pop_buffered_telemetry(self) -> list[BufferedTelemetry]:
        with self._lock:
            items = list(self._telemetry_buffer)
            self._telemetry_buffer.clear()
            return items

    def requeue_front(self, items: list[BufferedTelemetry]) -> None:
        """Restore items to the front if a flush fails mid-way."""
        with self._lock:
            for item in reversed(items):
                if len(self._telemetry_buffer) < TELEMETRY_BUFFER_MAX:
                    self._telemetry_buffer.appendleft(item)

    def buffered_count(self) -> int:
        with self._lock:
            return len(self._telemetry_buffer)
