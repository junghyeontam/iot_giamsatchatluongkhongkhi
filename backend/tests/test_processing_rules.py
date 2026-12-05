"""Unit tests for hysteresis, alert transitions, debounce, 10-min reminder, and offline rules."""

from datetime import datetime, timedelta

from src.health import BufferedTelemetry, SystemHealth, TELEMETRY_BUFFER_MAX
from src.processing.rules import evaluate_alert_transition, evaluate_level, is_device_offline


def test_hysteresis_level_transitions():
    # Normal -> stays normal below warn (300)
    assert evaluate_level("normal", 299, 300, 400) == "normal"
    # Rise to warning at 300
    assert evaluate_level("normal", 300, 300, 400) == "warning"
    # Stay in warning inside hysteresis band [280, 399] (GAS_CLEAR_OFFSET = 20)
    assert evaluate_level("warning", 280, 300, 400) == "warning"
    assert evaluate_level("warning", 299, 300, 400) == "warning"
    # Drop to normal below warn - 20 (279)
    assert evaluate_level("warning", 279, 300, 400) == "normal"
    # Rise to danger at 400
    assert evaluate_level("warning", 400, 300, 400) == "danger"
    assert evaluate_level("normal", 420, 300, 400) == "danger"
    # Stay in danger inside hysteresis band [380, ...)
    assert evaluate_level("danger", 380, 300, 400) == "danger"
    # Drop from danger to warning below danger - 20 (379)
    assert evaluate_level("danger", 379, 300, 400) == "warning"
    # Drop straight from danger to normal if below warn - 20 (200)
    assert evaluate_level("danger", 200, 300, 400) == "normal"


def test_alert_open_and_escalate():
    now = datetime(2026, 12, 1, 10, 0, 0)
    d1 = evaluate_alert_transition(None, 310, 300, 400, 0, now, None)
    assert d1.action == "open"
    assert d1.level == "warning"
    assert d1.clear_streak == 0

    d2 = evaluate_alert_transition("warning", 410, 300, 400, 0, now, now)
    assert d2.action == "escalate"
    assert d2.level == "danger"
    assert d2.clear_streak == 0


def test_alert_clear_requires_three_consecutive_low_samples():
    now = datetime(2026, 12, 1, 10, 0, 0)
    # Sample 1 below 250 -> streak 1, do not clear yet
    d1 = evaluate_alert_transition("warning", 240, 300, 400, 0, now, now)
    assert d1.action == "none"
    assert d1.clear_streak == 1

    # Sample 2 below 250 -> streak 2, still do not clear
    d2 = evaluate_alert_transition("warning", 230, 300, 400, d1.clear_streak, now, now)
    assert d2.action == "none"
    assert d2.clear_streak == 2

    # Spike back to 295 resets streak to 0
    d_spike = evaluate_alert_transition("warning", 295, 300, 400, d2.clear_streak, now, now)
    assert d_spike.action == "none"
    assert d_spike.clear_streak == 0

    # Three consecutive low samples clear the alert
    s1 = evaluate_alert_transition("warning", 240, 300, 400, 0, now, now)
    s2 = evaluate_alert_transition("warning", 235, 300, 400, s1.clear_streak, now, now)
    s3 = evaluate_alert_transition("warning", 220, 300, 400, s2.clear_streak, now, now)
    assert s3.action == "clear"
    assert s3.level == "normal"
    assert s3.clear_streak == 0


def test_danger_reminder_every_ten_minutes():
    t0 = datetime(2026, 12, 1, 10, 0, 0)
    # 9 minutes later -> no reminder yet
    d_early = evaluate_alert_transition("danger", 430, 300, 400, 0, t0 + timedelta(minutes=9), t0)
    assert d_early.action == "none"

    # 10 minutes later -> trigger reminder (T04)
    d_due = evaluate_alert_transition("danger", 430, 300, 400, 0, t0 + timedelta(minutes=10), t0)
    assert d_due.action == "remind"
    assert d_due.level == "danger"


def test_offline_detection_after_30_seconds():
    t0 = datetime(2026, 12, 1, 10, 0, 0)
    assert is_device_offline(t0, t0 + timedelta(seconds=30)) is False
    assert is_device_offline(t0, t0 + timedelta(seconds=31)) is True
    assert is_device_offline(None, t0) is True


def test_memory_buffer_caps_at_1000_dropping_oldest():
    health = SystemHealth()
    t0 = datetime(2026, 12, 1, 10, 0, 0)
    for i in range(TELEMETRY_BUFFER_MAX + 5):
        health.buffer_telemetry(
            BufferedTelemetry("esp32-01", t0 + timedelta(seconds=i), i, 25.0, 60.0, "normal")
        )
    assert health.buffered_count() == TELEMETRY_BUFFER_MAX
    drained = health.pop_buffered_telemetry()
    assert len(drained) == TELEMETRY_BUFFER_MAX
    assert drained[0].gas_value == 5
    assert drained[-1].gas_value == TELEMETRY_BUFFER_MAX + 4


def test_mq2_gas_leak_triggers_danger_and_requires_both_safe_to_clear():
    now = datetime(2026, 12, 2, 12, 0, 0)
    # MQ-135 normal (150 < 300), but MQ-2 leaks (520 >= 500) -> danger from mq2
    d1 = evaluate_alert_transition(
        None, 150, 300, 400, 0, now, None, mq2=520, mq2_warn=300, mq2_danger=500
    )
    assert d1.action == "open"
    assert d1.level == "danger"
    assert d1.sensor_type == "mq2"

    # MQ-2 drops to 285 (not < 300 - 20 = 280) -> does NOT clear
    d_hold = evaluate_alert_transition(
        "danger", 150, 300, 400, 0, now, now, mq2=285, mq2_warn=300, mq2_danger=500
    )
    assert d_hold.action == "none"
    assert d_hold.clear_streak == 0

    # Both < warn - 50 for 3 consecutive samples -> clears
    s1 = evaluate_alert_transition(
        "danger", 150, 300, 400, 0, now, now, mq2=200, mq2_warn=300, mq2_danger=500
    )
    s2 = evaluate_alert_transition(
        "danger", 150, 300, 400, s1.clear_streak, now, now, mq2=200, mq2_warn=300, mq2_danger=500
    )
    s3 = evaluate_alert_transition(
        "danger", 150, 300, 400, s2.clear_streak, now, now, mq2=200, mq2_warn=300, mq2_danger=500
    )
    assert s3.action == "clear"
    assert s3.level == "normal"


def test_tight_mq2_thresholds_clear_without_sticking():
    # User case: MQ-2 = 62 with warn=90, danger=100 (gap=10 -> eff_offset=5, not 50)
    assert evaluate_level("danger", 62, 90, 100) == "normal"
    assert evaluate_level("danger", 96, 90, 100) == "danger"
    assert evaluate_level("danger", 94, 90, 100) == "warning"
    assert evaluate_level("warning", 84, 90, 100) == "normal"

    now = datetime(2026, 12, 5, 10, 30, 0)
    s1 = evaluate_alert_transition("danger", 35, 100, 1000, 0, now, now, mq2=62, mq2_warn=90, mq2_danger=100)
    s2 = evaluate_alert_transition("danger", 35, 100, 1000, s1.clear_streak, now, now, mq2=62, mq2_warn=90, mq2_danger=100)
    s3 = evaluate_alert_transition("danger", 35, 100, 1000, s2.clear_streak, now, now, mq2=62, mq2_warn=90, mq2_danger=100)
    assert s3.action == "clear"
    assert s3.level == "normal"
