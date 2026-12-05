"""Tests for MQTT ingest: SHA-256 token verification, JSON schema, telemetry save, LWT (T01, T11, T12)."""

from datetime import timedelta
import json

from src.data import repository as repo
from src.data.models import utcnow


def test_ingest_valid_telemetry_saves_and_triggers_alert(env):
    payload = {
        "ts": 1733040000,
        "gas": 320,
        "temp": 28.5,
        "hum": 67,
        "mode": "auto",
        "fan": True,
        "level": "warning",
        "token": env.device_token,
    }
    accepted = env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", json.dumps(payload).encode("utf-8")
    )
    assert accepted is True

    latest = env.db.run_once(lambda s: repo.get_latest_telemetry(s, env.device_id))
    assert latest is not None
    assert latest.gas_value == 320
    assert latest.level == "warning"

    open_alert = env.db.run_once(lambda s: repo.get_open_alert(s, env.device_id))
    assert open_alert is not None
    assert open_alert.level == "warning"

    pending_notifs = env.db.run_once(lambda s: repo.fetch_pending_notifications(s))
    assert len(pending_notifs) == 1
    assert "CẢNH BÁO KHÔNG KHÍ" in pending_notifs[0].message


def test_ingest_rejects_invalid_token_t12(env):
    payload = {
        "ts": 1733040000,
        "gas": 250,
        "temp": 28.0,
        "hum": 60,
        "mode": "auto",
        "fan": False,
        "level": "normal",
        "token": "wrong-token",
    }
    accepted = env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", json.dumps(payload).encode("utf-8")
    )
    assert accepted is False
    latest = env.db.run_once(lambda s: repo.get_latest_telemetry(s, env.device_id))
    assert latest is None


def test_ingest_rejects_bad_json_and_schema(env):
    assert env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", b"not-json"
    ) is False

    bad_schema = {"gas": -10, "ts": 0, "token": env.device_token}
    assert env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", json.dumps(bad_schema).encode("utf-8")
    ) is False


def test_ingest_lwt_marks_device_offline_and_notifies_t11(env):
    # Broker LWT has no token and online=false
    accepted = env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/status", json.dumps({"online": False}).encode("utf-8")
    )
    assert accepted is True

    dev = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert dev is not None and dev.is_online is False

    notifs = env.db.run_once(lambda s: repo.fetch_pending_notifications(s))
    assert any("mất kết nối" in n.message for n in notifs)


def test_offline_sweep_marks_stale_device_offline(env):
    stale_time = utcnow() - timedelta(seconds=35)

    def _make_stale(session):
        dev = repo.get_device(session, env.device_id)
        dev.is_online = True
        dev.last_seen_at = stale_time

    env.db.run_once(_make_stale)
    marked = env.app.state.processing.check_offline_devices()
    assert env.device_id in marked

    dev = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert dev.is_online is False
