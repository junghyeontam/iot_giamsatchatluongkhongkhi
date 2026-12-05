"""MQTT ingest worker: subscribes airguard/+/#, validates JSON & SHA-256 token, routes messages."""

import json
import logging
import threading
from typing import Any, Callable, Optional

import paho.mqtt.client as mqtt
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from ..data import repository as repo
from ..data.db import Database
from ..health import SystemHealth
from .auth import verify_device_token
from .schemas import AckPayload, ConfigAckPayload, StatusPayload, TelemetryPayload

logger = logging.getLogger(__name__)

MQTT_TOPIC_PREFIX = "airguard"
SUBSCRIPTION_TOPIC = f"{MQTT_TOPIC_PREFIX}/+/#"


def parse_topic(topic: str) -> Optional[tuple[str, str]]:
    """Parse 'airguard/{deviceId}/{subtopic}' into (device_id, subtopic)."""
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != MQTT_TOPIC_PREFIX or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


class MqttIngestWorker:
    """Manages Mosquitto connection with 1..30s reconnect backoff and routes validated messages."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        db: Database,
        health: SystemHealth,
        on_telemetry: Callable[[str, TelemetryPayload], None],
        on_status: Callable[[str, StatusPayload], None],
        on_ack: Callable[[str, AckPayload], None],
        on_config_ack: Callable[[str, ConfigAckPayload], None],
    ) -> None:
        self.host = host
        self.port = port
        self.db = db
        self.health = health
        self._on_telemetry = on_telemetry
        self._on_status = on_status
        self._on_ack = on_ack
        self._on_config_ack = on_config_ack

        # In-memory cache of device_id -> token_hash so auth still works during brief DB outages
        self._token_cache_lock = threading.Lock()
        self._token_cache: dict[str, str] = {}

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="airguard-backend",
            clean_session=True,
        )
        if username:
            self._client.username_pw_set(username, password)

        # Spec Section 8.7: reconnect backoff from 1s up to 30s
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._handle_connect
        self._client.on_disconnect = self._handle_disconnect
        self._client.on_message = self._handle_message

        self._stop_event = threading.Event()
        self._connect_thread: Optional[threading.Thread] = None

    def invalidate_token_cache(self, device_id: Optional[str] = None) -> None:
        with self._token_cache_lock:
            if device_id is None:
                self._token_cache.clear()
            else:
                self._token_cache.pop(device_id, None)

    def _get_device_token_hash(self, device_id: str) -> Optional[str]:
        try:
            def _tx(session):
                dev = repo.get_device(session, device_id)
                return dev.token_hash if dev is not None else None

            token_hash = self.db.run_once(_tx)
            if token_hash is not None:
                with self._token_cache_lock:
                    self._token_cache[device_id] = token_hash
            return token_hash
        except OperationalError:
            with self._token_cache_lock:
                return self._token_cache.get(device_id)

    def start(self) -> None:
        self._stop_event.clear()
        self._client.loop_start()
        self._connect_thread = threading.Thread(
            target=self._initial_connect_loop, name="mqtt-connect", daemon=True
        )
        self._connect_thread.start()

    def _initial_connect_loop(self) -> None:
        delay = 1
        while not self._stop_event.is_set():
            try:
                self._client.connect(self.host, self.port, keepalive=30)
                return
            except OSError as exc:
                self.health.set_mqtt("down")
                logger.warning(
                    "Mosquitto connect failed (%s:%d): %s; retrying in %ds",
                    self.host,
                    self.port,
                    exc,
                    delay,
                )
                self._stop_event.wait(delay)
                delay = min(delay * 2, 30)

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._client.disconnect()
        except Exception:
            pass
        self._client.loop_stop()
        self.health.set_mqtt("down")

    def publish_json(self, topic: str, payload: dict[str, Any], qos: int = 1, retain: bool = False) -> bool:
        if not self._client.is_connected():
            logger.warning("Cannot publish to %s: Mosquitto disconnected", topic)
            return False
        info = self._client.publish(topic, json.dumps(payload), qos=qos, retain=retain)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def _handle_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code == 0:
            self.health.set_mqtt("up")
            # Spec Section 8.7: re-subscribe on every reconnect
            client.subscribe(SUBSCRIPTION_TOPIC, qos=1)
            logger.info("Connected to Mosquitto %s:%d and subscribed to %s", self.host, self.port, SUBSCRIPTION_TOPIC)
        else:
            self.health.set_mqtt("down")
            logger.error("Mosquitto connection rejected: reason_code=%s", reason_code)

    def _handle_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self.health.set_mqtt("down")
        logger.warning("Disconnected from Mosquitto (reason_code=%s)", reason_code)

    def _handle_message(self, client, userdata, msg) -> None:
        self.process_raw_message(msg.topic, msg.payload)

    def process_raw_message(self, topic: str, raw_payload: bytes) -> bool:
        """Parse, authenticate, validate, and dispatch a single MQTT message (testable directly)."""
        parsed = parse_topic(topic)
        if parsed is None:
            return False
        device_id, subtopic = parsed

        # Ignore server-to-device outbound topics echoed back by wildcard subscription
        if subtopic in ("cmd", "config"):
            return False
        if subtopic not in ("telemetry", "status", "ack", "config_ack"):
            logger.debug("Ignoring unknown subtopic=%s for device=%s", subtopic, device_id)
            return False

        try:
            data = json.loads(raw_payload.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Payload must be a JSON object")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Invalid JSON on %s: %s", topic, exc)
            return False

        # Validate schema first
        try:
            if subtopic == "telemetry":
                model = TelemetryPayload.model_validate(data)
            elif subtopic == "status":
                model = StatusPayload.model_validate(data)
            elif subtopic == "ack":
                model = AckPayload.model_validate(data)
            else:
                model = ConfigAckPayload.model_validate(data)
        except ValidationError as exc:
            logger.warning("Schema validation failed on %s: %s", topic, exc)
            return False

        # Verify device exists & SHA-256 token matches (Section 8.2)
        expected_hash = self._get_device_token_hash(device_id)
        if expected_hash is None:
            logger.warning("Rejected MQTT message from unknown device=%s on %s", device_id, topic)
            return False

        # Broker-originated LWT {"online": false} carries no token; all other messages require valid token
        is_broker_lwt = subtopic == "status" and isinstance(model, StatusPayload) and (model.online is False) and (model.token is None)
        if not is_broker_lwt:
            if not verify_device_token(model.token, expected_hash):
                logger.warning("Rejected MQTT message with invalid token for device=%s on %s", device_id, topic)
                return False

        if subtopic == "telemetry":
            self._on_telemetry(device_id, model)  # type: ignore[arg-type]
        elif subtopic == "status":
            self._on_status(device_id, model)  # type: ignore[arg-type]
        elif subtopic == "ack":
            self._on_ack(device_id, model)  # type: ignore[arg-type]
        elif subtopic == "config_ack":
            self._on_config_ack(device_id, model)  # type: ignore[arg-type]
        return True
