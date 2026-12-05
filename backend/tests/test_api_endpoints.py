"""Integration tests for all REST API endpoints, JWT/RBAC, error codes, and WebSocket."""

import threading
import time

from src.data import repository as repo
from src.data.models import utcnow
from src.ingest.schemas import ConfigAckPayload


def test_login_and_auth_401(env):
    # Unauthenticated request -> 401
    assert env.client.get("/api/devices").status_code == 401

    # Bad password -> 401
    bad = env.client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    # Good login -> 200 with JWT
    ok = env.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["role"] == "admin"
    assert body["access_token"]


def test_system_health(env):
    resp = env.client.get("/api/system/health", headers=env.viewer_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["db"] == "up"
    assert set(data.keys()) == {"mqtt", "db", "telegram"}


def test_rbac_viewer_cannot_mutate_t13(env):
    # Viewer can read
    assert env.client.get("/api/devices", headers=env.viewer_headers).status_code == 200
    assert env.client.get(f"/api/devices/{env.device_id}", headers=env.viewer_headers).status_code == 200
    assert env.client.get(f"/api/devices/{env.device_id}/config", headers=env.viewer_headers).status_code == 200

    # Viewer cannot create device, send command (T13), or update thresholds -> 403
    assert (
        env.client.post(
            "/api/devices",
            headers=env.viewer_headers,
            json={"deviceId": "esp32-02", "name": "Phong 2"},
        ).status_code
        == 403
    )
    assert (
        env.client.post(
            f"/api/devices/{env.device_id}/commands",
            headers=env.viewer_headers,
            json={"mode": "manual"},
        ).status_code
        == 403
    )
    assert (
        env.client.put(
            f"/api/devices/{env.device_id}/thresholds",
            headers=env.viewer_headers,
            json={"warn": 250, "danger": 350},
        ).status_code
        == 403
    )


def test_create_device_returns_token_once_and_conflict_409(env):
    resp = env.client.post(
        "/api/devices",
        headers=env.admin_headers,
        json={"deviceId": "esp32-02", "name": "Phong ngu", "location": "Tang 2"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["deviceId"] == "esp32-02"
    assert len(body["token"]) > 20

    # Duplicate deviceId -> 409
    dup = env.client.post(
        "/api/devices",
        headers=env.admin_headers,
        json={"deviceId": "esp32-02", "name": "Trung ten"},
    )
    assert dup.status_code == 409


def test_thresholds_400_202_and_200_t18_t19_t20(env):
    # T20: warn >= danger -> 400
    bad = env.client.put(
        f"/api/devices/{env.device_id}/thresholds",
        headers=env.admin_headers,
        json={"warn": 400, "danger": 400},
    )
    assert bad.status_code == 400

    # T19: no config_ack within timeout -> 202 with configStatus="pending"
    pending = env.client.put(
        f"/api/devices/{env.device_id}/thresholds",
        headers=env.admin_headers,
        json={"warn": 280, "danger": 380},
    )
    assert pending.status_code == 202
    assert pending.json()["configStatus"] == "pending"
    assert pending.json()["configVersion"] == 2
    # Published with retain=True
    topic, payload, qos, retain = env.published[-1]
    assert topic == f"airguard/{env.device_id}/config"
    assert payload == {
        "warn": 280,
        "danger": 380,
        "mq2Warn": 300,
        "mq2Danger": 500,
        "tempWarn": 35.0,
        "tempDanger": 45.0,
        "humWarn": 85.0,
        "humDanger": 95.0,
        "v": 2,
    }
    assert qos == 1 and retain is True

    # T18: config_ack arrives in time -> 200 with configStatus="applied"
    def _send_ack():
        time.sleep(0.03)
        env.app.state.commands.handle_config_ack(
            env.device_id, ConfigAckPayload(v=3, status="ok", warn=260, danger=360)
        )

    t = threading.Thread(target=_send_ack)
    t.start()
    applied = env.client.put(
        f"/api/devices/{env.device_id}/thresholds",
        headers=env.admin_headers,
        json={"warn": 260, "danger": 360},
    )
    t.join()
    assert applied.status_code == 200
    assert applied.json()["configStatus"] == "applied"
    assert applied.json()["configVersion"] == 3


def test_commands_404_409_503_and_200_t14(env):
    # 404 unknown device
    assert (
        env.client.post(
            "/api/devices/unknown-dev/commands",
            headers=env.admin_headers,
            json={"mode": "manual"},
        ).status_code
        == 404
    )

    # 409 conflict: fan=True while device is still in auto mode
    assert (
        env.client.post(
            f"/api/devices/{env.device_id}/commands",
            headers=env.admin_headers,
            json={"fan": True},
        ).status_code
        == 409
    )

    # 200 valid command switching to manual + fan on
    ok = env.client.post(
        f"/api/devices/{env.device_id}/commands",
        headers=env.admin_headers,
        json={"mode": "manual", "fan": True},
    )
    assert ok.status_code == 200
    cmd_id = ok.json()["commandId"]
    get_cmd = env.client.get(
        f"/api/devices/{env.device_id}/commands/{cmd_id}", headers=env.viewer_headers
    )
    assert get_cmd.status_code == 200
    assert get_cmd.json()["status"] == "sent"

    # T14: offline device -> 503
    def _set_offline(session):
        dev = repo.get_device(session, env.device_id)
        dev.is_online = False

    env.db.run_once(_set_offline)
    offline_resp = env.client.post(
        f"/api/devices/{env.device_id}/commands",
        headers=env.admin_headers,
        json={"mode": "auto"},
    )
    assert offline_resp.status_code == 503


def test_alerts_list_and_ack(env):
    alert_id = env.db.run_once(
        lambda s: repo.create_alert(s, env.device_id, "danger", 450, utcnow()).id
    )
    open_list = env.client.get("/api/alerts?open=true", headers=env.viewer_headers)
    assert open_list.status_code == 200
    assert len(open_list.json()) == 1

    ack1 = env.client.post(f"/api/alerts/{alert_id}/ack", headers=env.admin_headers)
    assert ack1.status_code == 200
    assert ack1.json()["acknowledgedAt"] is not None

    # Second ack -> 409 conflict
    ack2 = env.client.post(f"/api/alerts/{alert_id}/ack", headers=env.admin_headers)
    assert ack2.status_code == 409


def test_websocket_auth_and_initial_system_event(env):
    with env.client.websocket_connect(f"/ws?token={env.viewer_token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "system"
        assert "db" in msg


def test_delete_device_rbac_404_and_cascade(env):
    # Viewer cannot delete
    assert env.client.delete(f"/api/devices/{env.device_id}", headers=env.viewer_headers).status_code == 403
    # Unknown device -> 404
    assert env.client.delete("/api/devices/no-such-device", headers=env.admin_headers).status_code == 404
    # Admin deletes existing device (with child alert)
    env.db.run_once(lambda s: repo.create_alert(s, env.device_id, "warning", 320, utcnow()))
    resp = env.client.delete(f"/api/devices/{env.device_id}", headers=env.admin_headers)
    assert resp.status_code == 200
    assert resp.json() == {"deleted": True, "deviceId": env.device_id}
    assert env.client.get(f"/api/devices/{env.device_id}", headers=env.admin_headers).status_code == 404
