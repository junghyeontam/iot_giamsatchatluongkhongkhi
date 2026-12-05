"""Pure business logic for air quality level, hysteresis, debounce, reminder, and offline rules.

Implements Sections 6.3, 8.3, and 8.4 of spec.md.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Optional

Level = Literal["normal", "warning", "danger"]
AlertAction = Literal["none", "open", "escalate", "clear", "remind"]

GAS_CLEAR_OFFSET = 20
TEMP_CLEAR_OFFSET = 2.0
HUM_CLEAR_OFFSET = 5.0
CLEAR_DEBOUNCE_SAMPLES = 3
DANGER_REMINDER_MINUTES = 10
OFFLINE_TIMEOUT_SECONDS = 30

_LEVEL_RANK = {"normal": 0, "warning": 1, "danger": 2}


def level_rank(level: Optional[str]) -> int:
    if not level:
        return 0
    return _LEVEL_RANK.get(level, 0)


def effective_clear_offset(
    warn_level: float,
    danger_level: float,
    clear_offset: float,
) -> float:
    """Clamp hysteresis clear offset so tight/low thresholds never trap alerts."""
    return max(0.0, min(clear_offset, warn_level * 0.25, (danger_level - warn_level) * 0.5))


def evaluate_level(
    current_level: Level,
    gas: float,
    warn_level: float,
    danger_level: float,
    clear_offset: float = GAS_CLEAR_OFFSET,
) -> Level:
    """Compute next level with bounded hysteresis (Section 6.3).

    - Rise to WARNING when value >= warn
    - Rise to DANGER when value >= danger
    - Drop from DANGER to WARNING when value < danger - eff_offset
    - Drop from WARNING to NORMAL when value < warn - eff_offset
    """
    eff_offset = effective_clear_offset(warn_level, danger_level, clear_offset)
    if gas >= danger_level:
        return "danger"

    if current_level == "danger":
        if gas < danger_level - eff_offset:
            if gas < warn_level - eff_offset:
                return "normal"
            return "warning"
        return "danger"

    if current_level == "warning":
        if gas < warn_level - eff_offset:
            return "normal"
        return "warning"

    # current_level == "normal"
    if gas >= warn_level:
        return "warning"
    return "normal"


@dataclass(frozen=True)
class AlertDecision:
    action: AlertAction
    level: Level
    clear_streak: int
    sensor_type: str = "mq135"


def evaluate_combined_level(
    current_level: Level,
    gas: int,
    warn_level: int,
    danger_level: int,
    mq2: Optional[int] = None,
    mq2_warn: Optional[int] = None,
    mq2_danger: Optional[int] = None,
    clear_offset: int = GAS_CLEAR_OFFSET,
    temp: Optional[float] = None,
    temp_warn: Optional[float] = None,
    temp_danger: Optional[float] = None,
    hum: Optional[float] = None,
    hum_warn: Optional[float] = None,
    hum_danger: Optional[float] = None,
) -> Level:
    """Compute highest severity level across MQ-135, optional MQ-2, and optional DHT11."""
    levels = [evaluate_level(current_level, gas, warn_level, danger_level, clear_offset)]
    if mq2 is not None and mq2_warn is not None and mq2_danger is not None:
        levels.append(evaluate_level(current_level, mq2, mq2_warn, mq2_danger, clear_offset))
    if temp is not None and temp_warn is not None and temp_danger is not None:
        levels.append(evaluate_level(current_level, temp, temp_warn, temp_danger, TEMP_CLEAR_OFFSET))
    if hum is not None and hum_warn is not None and hum_danger is not None:
        levels.append(evaluate_level(current_level, hum, hum_warn, hum_danger, HUM_CLEAR_OFFSET))
    return max(levels, key=level_rank)


def detect_triggered_sensor(
    gas: int,
    warn_level: int,
    mq2: Optional[int] = None,
    mq2_warn: Optional[int] = None,
    temp: Optional[float] = None,
    temp_warn: Optional[float] = None,
    hum: Optional[float] = None,
    hum_warn: Optional[float] = None,
) -> str:
    """Identify which sensor(s) exceeded their warning threshold."""
    hits: list[str] = []
    if gas >= warn_level:
        hits.append("mq135")
    if mq2 is not None and mq2_warn is not None and mq2 >= mq2_warn:
        hits.append("mq2")
    if temp is not None and temp_warn is not None and temp >= temp_warn:
        hits.append("temp")
    if hum is not None and hum_warn is not None and hum >= hum_warn:
        hits.append("hum")

    if not hits:
        return "mq135"
    if len(hits) == 1:
        return hits[0]
    if hits == ["mq135", "mq2"]:
        return "both"
    return "multi"


def evaluate_alert_transition(
    open_alert_level: Optional[Literal["warning", "danger"]],
    gas: int,
    warn_level: int,
    danger_level: int,
    clear_streak: int,
    now: datetime,
    last_notified_at: Optional[datetime],
    clear_offset: int = GAS_CLEAR_OFFSET,
    clear_samples: int = CLEAR_DEBOUNCE_SAMPLES,
    danger_reminder_minutes: int = DANGER_REMINDER_MINUTES,
    mq2: Optional[int] = None,
    mq2_warn: Optional[int] = None,
    mq2_danger: Optional[int] = None,
    temp: Optional[float] = None,
    temp_warn: Optional[float] = None,
    temp_danger: Optional[float] = None,
    hum: Optional[float] = None,
    hum_warn: Optional[float] = None,
    hum_danger: Optional[float] = None,
) -> AlertDecision:
    """Pure state transition for backend alerts across MQ-135, MQ-2, and DHT11 (Section 8.3)."""
    current: Level = open_alert_level if open_alert_level is not None else "normal"
    next_level = evaluate_combined_level(
        current,
        gas,
        warn_level,
        danger_level,
        mq2,
        mq2_warn,
        mq2_danger,
        clear_offset,
        temp=temp,
        temp_warn=temp_warn,
        temp_danger=temp_danger,
        hum=hum,
        hum_warn=hum_warn,
        hum_danger=hum_danger,
    )
    sensor_type = detect_triggered_sensor(
        gas,
        warn_level,
        mq2,
        mq2_warn,
        temp=temp,
        temp_warn=temp_warn,
        hum=hum,
        hum_warn=hum_warn,
    )

    # 1. Escalation or new alert
    if level_rank(next_level) > level_rank(open_alert_level):
        action: AlertAction = "escalate" if open_alert_level is not None else "open"
        return AlertDecision(action=action, level=next_level, clear_streak=0, sensor_type=sensor_type)

    # 2. No open alert and still normal
    if open_alert_level is None:
        return AlertDecision(action="none", level="normal", clear_streak=0, sensor_type=sensor_type)

    # 3. Open alert exists: check 3-sample debounce for clearing to NORMAL (all monitored sensors safe)
    eff_135 = effective_clear_offset(warn_level, danger_level, clear_offset)
    mq135_safe = gas < warn_level - eff_135
    if mq2 is None or mq2_warn is None or mq2_danger is None:
        mq2_safe = True
    else:
        mq2_safe = mq2 < mq2_warn - effective_clear_offset(mq2_warn, mq2_danger, clear_offset)
    if temp is None or temp_warn is None or temp_danger is None:
        temp_safe = True
    else:
        temp_safe = temp < temp_warn - effective_clear_offset(temp_warn, temp_danger, TEMP_CLEAR_OFFSET)
    if hum is None or hum_warn is None or hum_danger is None:
        hum_safe = True
    else:
        hum_safe = hum < hum_warn - effective_clear_offset(hum_warn, hum_danger, HUM_CLEAR_OFFSET)
    if mq135_safe and mq2_safe and temp_safe and hum_safe:
        new_streak = clear_streak + 1
        if new_streak >= clear_samples:
            return AlertDecision(action="clear", level="normal", clear_streak=0, sensor_type=sensor_type)
        return AlertDecision(
            action="none", level=open_alert_level, clear_streak=new_streak, sensor_type=sensor_type
        )

    # Gas is not below clear threshold -> reset streak
    # 4. Ongoing DANGER reminder every 10 minutes
    if open_alert_level == "danger" and next_level == "danger":
        if last_notified_at is None or (now - last_notified_at) >= timedelta(
            minutes=danger_reminder_minutes
        ):
            return AlertDecision(action="remind", level="danger", clear_streak=0, sensor_type=sensor_type)

    return AlertDecision(action="none", level=open_alert_level, clear_streak=0, sensor_type=sensor_type)


def is_device_offline(
    last_seen_at: Optional[datetime],
    now: datetime,
    timeout_seconds: int = OFFLINE_TIMEOUT_SECONDS,
) -> bool:
    """Device is offline if no telemetry/status received for > 30 seconds (Section 8.4)."""
    if last_seen_at is None:
        return True
    return (now - last_seen_at).total_seconds() > timeout_seconds
