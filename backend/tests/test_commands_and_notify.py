"""Tests for command retry/timeout, ack handling, and Telegram worker queue (T06, T07, T10)."""

from datetime import datetime
import time

from src.data import repository as repo
from src.ingest.schemas import AckPayload
from src.notify.telegram_worker import TelegramWorker
from src.notify.templates import format_alert_message


def test_command_ack_updates_device_state_t06_t07(env):
    res = env.app.state.commands.send_command(env.device_id, mode="manual", fan=True)
    cmd_id = res["commandId"]

    env.app.state.commands.handle_ack(
        env.device_id, AckPayload(id=cmd_id, status="ok", mode="manual", fan=True)
    )

    cmd = env.db.run_once(lambda s: repo.get_command(s, cmd_id))
    dev = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert cmd.status == "acked"
    assert dev.mode == "manual"
    assert dev.fan_on is True


def test_command_retries_once_and_times_out(env):
    env.published.clear()
    res = env.app.state.commands.send_command(env.device_id, mode="manual", fan=False)
    cmd_id = res["commandId"]

    # Wait past timeout (0.12s in test fixture)
    time.sleep(0.25)

    # Published twice: initial + 1 retry
    cmd_publishes = [p for p in env.published if p[0] == f"airguard/{env.device_id}/cmd"]
    assert len(cmd_publishes) == 2

    cmd = env.db.run_once(lambda s: repo.get_command(s, cmd_id))
    assert cmd.status == "timeout"


def test_telegram_worker_retries_and_recovers_t10(env):
    env.db.run_once(lambda s: repo.enqueue_notification(s, "Test alert", device_id=env.device_id))

    should_fail = [True]
    sent_messages: list[str] = []

    def flaky_sender(_token: str, _chat_id: str, text: str) -> None:
        if should_fail[0]:
            raise ConnectionError("Simulated internet outage")
        sent_messages.append(text)

    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="fake-token",
        chat_id="12345",
        sender=flaky_sender,
    )

    # First attempt fails -> stays pending with attempts=1, health telegram=down
    assert worker.process_once() == 0
    assert env.health.snapshot()["telegram"] == "down"
    pending = env.db.run_once(lambda s: repo.fetch_pending_notifications(s))
    assert len(pending) == 1 and pending[0].attempts == 1

    # Internet restored -> sends and marks sent
    should_fail[0] = False
    assert worker.process_once() == 1
    assert env.health.snapshot()["telegram"] == "up"
    assert sent_messages == ["Test alert"]
    assert env.db.run_once(lambda s: repo.fetch_pending_notifications(s)) == []


def test_telegram_worker_marks_failed_after_5_attempts(env):
    nid = env.db.run_once(
        lambda s: repo.enqueue_notification(s, "Will fail", device_id=env.device_id).id
    )

    def always_fail(_token: str, _chat_id: str, _text: str) -> None:
        raise TimeoutError("HTTP 5s timeout")

    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="fake-token",
        chat_id="12345",
        sender=always_fail,
    )

    for _ in range(5):
        worker.process_once()

    row = env.db.run_once(lambda s: s.get(repo.Notification, nid))
    assert row.attempts == 5
    assert row.status == "failed"


def test_telegram_alert_template_matches_spec():
    msg = format_alert_message(
        device_name="Phong lab",
        location="Tang 3",
        level="danger",
        gas_value=432,
        triggered_at_utc=datetime(2026, 12, 3, 7, 5, 32),
    )
    expected = (
        "⚠️ CẢNH BÁO KHÔNG KHÍ (MQ-135)\n"
        "Thiết bị: Phong lab (Tang 3)\n"
        "Mức: DANGER\n"
        "MQ-135 (Khí/Khói): 432\n"
        "Thời gian: 14:05:32 03/12/2026"
    )
    assert msg == expected

    msg_mq2 = format_alert_message(
        device_name="Phong lab",
        location="Tang 3",
        level="danger",
        gas_value=120,
        triggered_at_utc=datetime(2026, 12, 3, 7, 5, 32),
        mq2_value=580,
        sensor_type="mq2",
    )
    assert "MQ-2" in msg_mq2
    assert "MQ-2 (Khí gas): 580" in msg_mq2


def test_telegram_bot_commands_and_chat_id_guard(env):
    replies: list[tuple[str, str]] = []
    updates = [
        {"update_id": 10, "message": {"chat": {"id": "999999"}, "text": "/status"}},  # unauthorized
        {"update_id": 11, "message": {"chat": {"id": "12345"}, "text": "/status"}},
        {"update_id": 12, "message": {"chat": {"id": "12345"}, "text": "/devices"}},
        {"update_id": 13, "message": {"chat": {"id": "12345"}, "text": "/test"}},
    ]

    worker = TelegramWorker(
        db=env.db,
        health=env.app.state.health,
        bot_token="bot-token",
        chat_id="12345",
        sender=lambda _tok, cid, msg: replies.append((cid, msg)),
        poller=lambda _tok, _off: updates,
    )
    handled = worker.poll_commands_once()
    assert handled == 3
    assert len(replies) == 3
    assert "TRẠNG THÁI HỆ THỐNG" in replies[0][1]
    assert "Thiết bị: 1/1 Online" in replies[0][1]
    assert "DANH SÁCH THIẾT BỊ" in replies[1][1]
    assert "esp32-01" in replies[1][1]
    assert "Bot hoạt động bình thường" in replies[2][1]


def test_danger_threshold_sends_5_telegram_notifications(env):
    import json

    sent_messages: list[str] = []
    payload = {
        "ts": 1733040000,
        "gas": 450,
        "mq2": 120,
        "temp": 29.0,
        "hum": 65,
        "mode": "auto",
        "fan": True,
        "level": "danger",
        "token": env.device_token,
    }
    accepted = env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", json.dumps(payload).encode("utf-8")
    )
    assert accepted is True

    pending = env.db.run_once(lambda s: repo.fetch_pending_notifications(s))
    assert len(pending) == 5
    for idx, notif in enumerate(pending, start=1):
        assert f"({idx}/5)" in notif.message

    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="bot-token",
        chat_id="12345",
        sender=lambda _tok, _cid, msg: sent_messages.append(msg),
    )
    assert worker.process_once() == 5
    assert len(sent_messages) == 5
    assert env.db.run_once(lambda s: repo.fetch_pending_notifications(s)) == []


def test_telegram_set_thresholds_commands_and_validation(env):
    import threading
    from src.ingest.schemas import ConfigAckPayload

    replies: list[tuple[str, str]] = []
    sent_index = [0]

    def fake_poller(_tok, _off):
        return []

    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="bot-token",
        chat_id="12345",
        command_service=env.app.state.commands,
        sender=lambda _tok, cid, msg: replies.append((cid, msg)),
        poller=fake_poller,
    )

    # 1. /set without args -> shows current thresholds & usage
    worker._poller = lambda _tok, _off: [
        {"update_id": 100, "message": {"chat": {"id": "12345"}, "text": "/set"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "300/400" in replies[-1][1]

    # 2. Invalid thresholds (warn >= danger) -> rejected, DB unchanged
    worker._poller = lambda _tok, _off: [
        {"update_id": 101, "message": {"chat": {"id": "12345"}, "text": "/set warn=450 danger=400"}},
        {"update_id": 102, "message": {"chat": {"id": "12345"}, "text": "/set unknown=123"}},
        {"update_id": 103, "message": {"chat": {"id": "12345"}, "text": "/set warn=0 danger=300"}},
        {"update_id": 104, "message": {"chat": {"id": "99999"}, "text": "/set warn=200 danger=300"}},
    ]
    assert worker.poll_commands_once() == 3  # 104 ignored (unauthorized chat_id)
    assert "không hợp lệ" in replies[1][1]
    assert "Không hỗ trợ" in replies[2][1]
    assert "lớn hơn 0" in replies[3][1]
    dev_before = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert (dev_before.warn_level, dev_before.danger_level) == (300, 400)

    # 3. Valid key=value for MQ-135 while device acks -> applied immediately
    def ack_later(version: int):
        time.sleep(0.03)
        env.app.state.commands.handle_config_ack(
            env.device_id, ConfigAckPayload(v=version, status="ok")
        )

    t = threading.Thread(target=ack_later, args=(2,), daemon=True)
    t.start()
    worker._poller = lambda _tok, _off: [
        {"update_id": 105, "message": {"chat": {"id": "12345"}, "text": "/set warn=260 danger=360"}}
    ]
    assert worker.poll_commands_once() == 1
    t.join(timeout=1)
    assert "Đã áp dụng lên ESP32 (v2)" in replies[-1][1]
    assert "MQ-135: Cảnh báo = 260 | Nguy hiểm = 360" in replies[-1][1]
    assert "MQ-2:   Cảnh báo = 300 | Nguy hiểm = 500" in replies[-1][1]

    # 4. Partial key=value for MQ-2 only -> preserves MQ-135 (260/360)
    env.published.clear()
    worker._poller = lambda _tok, _off: [
        {"update_id": 106, "message": {"chat": {"id": "12345"}, "text": "/set mq2_warn=220 mq2_danger=420"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "pending, v3" in replies[-1][1]
    assert "MQ-135: Cảnh báo = 260 | Nguy hiểm = 360" in replies[-1][1]
    assert "MQ-2:   Cảnh báo = 220 | Nguy hiểm = 420" in replies[-1][1]
    cfg_msgs = [p for p in env.published if p[0] == f"airguard/{env.device_id}/config"]
    assert len(cfg_msgs) == 1
    assert cfg_msgs[0][1] == {
        "warn": 260,
        "danger": 360,
        "mq2Warn": 220,
        "mq2Danger": 420,
        "tempWarn": 35.0,
        "tempDanger": 45.0,
        "humWarn": 85.0,
        "humDanger": 95.0,
        "v": 3,
    }
    assert cfg_msgs[0][3] is True  # retained

    # 5. Positional 4-arg syntax updates all 4 thresholds accurately
    worker._poller = lambda _tok, _off: [
        {"update_id": 107, "message": {"chat": {"id": "12345"}, "text": "/set 280 380 240 460"}}
    ]
    assert worker.poll_commands_once() == 1
    dev_after = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert (
        dev_after.warn_level,
        dev_after.danger_level,
        dev_after.mq2_warn_level,
        dev_after.mq2_danger_level,
        dev_after.config_version,
    ) == (280, 380, 240, 460, 4)
    assert sent_index[0] == 0


def test_telegram_mode_and_fan_commands(env):
    replies: list[tuple[str, str]] = []
    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="bot-token",
        chat_id="12345",
        command_service=env.app.state.commands,
        sender=lambda _tok, cid, msg: replies.append((cid, msg)),
        poller=lambda _tok, _off: [],
    )

    # Cannot toggle fan while in auto mode
    worker._poller = lambda _tok, _off: [
        {"update_id": 200, "message": {"chat": {"id": "12345"}, "text": "/fan on"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "AUTO" in replies[-1][1]

    # Switch to manual, then turn fan on
    env.published.clear()
    worker._poller = lambda _tok, _off: [
        {"update_id": 201, "message": {"chat": {"id": "12345"}, "text": "/mode manual"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "MANUAL" in replies[-1][1]
    cmd_msgs = [p for p in env.published if p[0] == f"airguard/{env.device_id}/cmd"]
    assert len(cmd_msgs) == 1 and cmd_msgs[0][1]["mode"] == "manual"
    cmd_id = cmd_msgs[0][1]["id"]
    env.app.state.commands.handle_ack(
        env.device_id, AckPayload(id=cmd_id, status="ok", mode="manual", fan=False)
    )

    env.published.clear()
    worker._poller = lambda _tok, _off: [
        {"update_id": 202, "message": {"chat": {"id": "12345"}, "text": "/fan on"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "BẬT quạt" in replies[-1][1]
    fan_msgs = [p for p in env.published if p[0] == f"airguard/{env.device_id}/cmd"]
    assert len(fan_msgs) == 1 and fan_msgs[0][1]["fan"] is True


def test_db_down_buffers_telemetry_without_blocking_and_ws_config_has_version(env):
    from src.ingest.schemas import TelemetryPayload

    ws_events: list[dict] = []
    env.app.state.processing.set_broadcast(ws_events.append)
    env.app.state.commands.set_broadcast(ws_events.append)

    # Simulate DB already down: handle_telemetry buffers in RAM immediately and still emits WS
    env.health.set_db("down")
    env.app.state.processing.handle_telemetry(
        env.device_id,
        TelemetryPayload(
            ts=1733040000,
            gas=265,
            mq2=110,
            temp=27.5,
            hum=62,
            mode="auto",
            fan=False,
            level="normal",
        ),
    )
    assert env.health.buffered_count() == 1
    assert any(e.get("type") == "telemetry" and e.get("gas") == 265 for e in ws_events)

    # Restore DB and verify config WS event includes configVersion
    env.health.set_db("up")
    ws_events.clear()
    res = env.app.state.commands.update_thresholds(env.device_id, 270, 370, 250, 450)
    assert res.config_status == "pending"
    cfg_evts = [e for e in ws_events if e.get("type") == "config"]
    assert len(cfg_evts) == 1
    assert cfg_evts[0]["configVersion"] == res.config_version


def test_dht11_thresholds_and_manual_buzzer_silence_controls(env):
    import json

    replies: list[tuple[str, str]] = []
    worker = TelegramWorker(
        db=env.db,
        health=env.health,
        bot_token="bot-token",
        chat_id="12345",
        command_service=env.app.state.commands,
        sender=lambda _tok, cid, msg: replies.append((cid, msg)),
        poller=lambda _tok, _off: [],
    )

    # 1. Update DHT11 thresholds via Telegram /set
    worker._poller = lambda _tok, _off: [
        {
            "update_id": 300,
            "message": {
                "chat": {"id": "12345"},
                "text": "/set temp_warn=32.5 temp_danger=40 hum_warn=75 hum_danger=90",
            },
        }
    ]
    assert worker.poll_commands_once() == 1
    dev = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert float(dev.temp_warn_level) == 32.5
    assert float(dev.temp_danger_level) == 40.0
    assert float(dev.hum_warn_level) == 75.0
    assert float(dev.hum_danger_level) == 90.0

    # 2. Telemetry with normal gas/mq2 but temp=41 >= 40 triggers DANGER alert (5x Telegram)
    payload = {
        "ts": 1733040000,
        "gas": 120,
        "mq2": 100,
        "temp": 41.0,
        "hum": 60.0,
        "mode": "auto",
        "fan": True,
        "buzzer": True,
        "level": "danger",
        "token": env.device_token,
    }
    assert env.app.state.mqtt.process_raw_message(
        f"airguard/{env.device_id}/telemetry", json.dumps(payload).encode("utf-8")
    )
    open_alert = env.db.run_once(lambda s: repo.get_open_alert(s, env.device_id))
    assert open_alert is not None
    assert open_alert.level == "danger"
    assert open_alert.sensor_type == "temp"
    pending = env.db.run_once(lambda s: repo.fetch_pending_notifications(s))
    assert len(pending) == 5

    # 3. /buzzer off blocked in auto, but /silence switches to manual and turns off fan + buzzer
    worker._poller = lambda _tok, _off: [
        {"update_id": 301, "message": {"chat": {"id": "12345"}, "text": "/buzzer off"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "AUTO" in replies[-1][1]

    env.published.clear()
    worker._poller = lambda _tok, _off: [
        {"update_id": 302, "message": {"chat": {"id": "12345"}, "text": "/silence"}}
    ]
    assert worker.poll_commands_once() == 1
    assert "MANUAL" in replies[-1][1]
    cmd_msgs = [p for p in env.published if p[0] == f"airguard/{env.device_id}/cmd"]
    assert len(cmd_msgs) == 1
    assert cmd_msgs[0][1]["mode"] == "manual"
    assert cmd_msgs[0][1]["fan"] is False
    assert cmd_msgs[0][1]["buzzer"] is False

    env.app.state.commands.handle_ack(
        env.device_id,
        AckPayload(id=cmd_msgs[0][1]["id"], status="ok", mode="manual", fan=False, buzzer=False),
    )
    dev_after = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert dev_after.mode == "manual"
    assert dev_after.fan_on is False
    assert dev_after.buzzer_on is False


def test_telegram_set_shorthand_and_inline_panel_callbacks(env):
    replies: list[tuple[str, str]] = []
    worker = TelegramWorker(
        db=env.db,
        health=env.app.state.health,
        bot_token="bot-token",
        chat_id="12345",
        command_service=env.app.state.commands,
        sender=lambda _tok, cid, msg: replies.append((cid, msg)),
        poller=lambda _tok, _off: [
            {"update_id": 401, "message": {"chat": {"id": "12345"}, "text": "/set mq2 270 480"}},
            {"update_id": 402, "message": {"chat": {"id": "12345"}, "text": "/set temp 34 44"}},
            {"update_id": 403, "message": {"chat": {"id": "12345"}, "text": "/set hum 80 92"}},
            {"update_id": 404, "message": {"chat": {"id": "12345"}, "text": "/panel"}},
            {
                "update_id": 405,
                "callback_query": {
                    "id": "cb-unauth",
                    "message": {"chat": {"id": "99999"}},
                    "data": f"ctl:silence:{env.device_id}",
                },
            },
            {
                "update_id": 406,
                "callback_query": {
                    "id": "cb-1",
                    "message": {"chat": {"id": "12345"}},
                    "data": f"ctl:silence:{env.device_id}",
                },
            },
        ],
    )
    assert worker.poll_commands_once() == 5  # 405 ignored (unauthorized)
    dev = env.db.run_once(lambda s: repo.get_device(s, env.device_id))
    assert (dev.mq2_warn_level, dev.mq2_danger_level) == (270, 480)
    assert (float(dev.temp_warn_level), float(dev.temp_danger_level)) == (34.0, 44.0)
    assert (float(dev.hum_warn_level), float(dev.hum_danger_level)) == (80.0, 92.0)
    assert "BẢNG ĐIỀU KHIỂN" in replies[3][1]
    assert "MANUAL" in replies[4][1]
    cmd_msgs = [p for p in env.published if p[0] == f"airguard/{env.device_id}/cmd"]
    assert cmd_msgs[-1][1]["mode"] == "manual"
    assert cmd_msgs[-1][1]["fan"] is False
    assert cmd_msgs[-1][1]["buzzer"] is False
