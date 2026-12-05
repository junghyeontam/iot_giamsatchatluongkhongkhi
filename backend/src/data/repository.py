"""Pure SQL Server data access layer (Section 8.1: no business logic)."""

from datetime import datetime
from typing import Optional
import uuid

from sqlalchemy import delete, desc, select
from sqlalchemy.orm import Session

from .models import Alert, Command, Device, Notification, Telemetry, User, utcnow


# --- Users ---

def get_user_by_username(session: Session, username: str) -> Optional[User]:
    return session.execute(select(User).where(User.username == username)).scalar_one_or_none()


def get_user_by_id(session: Session, user_id: int) -> Optional[User]:
    return session.get(User, user_id)


def create_user(session: Session, username: str, password_hash: str, role: str) -> User:
    user = User(username=username, password_hash=password_hash, role=role)
    session.add(user)
    session.flush()
    return user


# --- Devices ---

def list_devices(session: Session) -> list[Device]:
    return list(session.execute(select(Device).order_by(Device.device_id)).scalars().all())


def get_device(session: Session, device_id: str) -> Optional[Device]:
    return session.get(Device, device_id)


def create_device(
    session: Session,
    device_id: str,
    name: str,
    location: Optional[str],
    token_hash: str,
    warn_level: int = 300,
    danger_level: int = 400,
    mq2_warn_level: int = 300,
    mq2_danger_level: int = 500,
    temp_warn_level: float = 35.0,
    temp_danger_level: float = 45.0,
    hum_warn_level: float = 85.0,
    hum_danger_level: float = 95.0,
) -> Device:
    device = Device(
        device_id=device_id,
        name=name,
        location=location,
        token_hash=token_hash,
        warn_level=warn_level,
        danger_level=danger_level,
        mq2_warn_level=mq2_warn_level,
        mq2_danger_level=mq2_danger_level,
        temp_warn_level=temp_warn_level,
        temp_danger_level=temp_danger_level,
        hum_warn_level=hum_warn_level,
        hum_danger_level=hum_danger_level,
        config_version=1,
        config_applied_version=None,
    )
    session.add(device)
    session.flush()
    return device


def update_device_thresholds(
    session: Session,
    device: Device,
    warn_level: int,
    danger_level: int,
    mq2_warn_level: Optional[int] = None,
    mq2_danger_level: Optional[int] = None,
    temp_warn_level: Optional[float] = None,
    temp_danger_level: Optional[float] = None,
    hum_warn_level: Optional[float] = None,
    hum_danger_level: Optional[float] = None,
) -> Device:
    device.warn_level = warn_level
    device.danger_level = danger_level
    if mq2_warn_level is not None:
        device.mq2_warn_level = mq2_warn_level
    if mq2_danger_level is not None:
        device.mq2_danger_level = mq2_danger_level
    if temp_warn_level is not None:
        device.temp_warn_level = temp_warn_level
    if temp_danger_level is not None:
        device.temp_danger_level = temp_danger_level
    if hum_warn_level is not None:
        device.hum_warn_level = hum_warn_level
    if hum_danger_level is not None:
        device.hum_danger_level = hum_danger_level
    device.config_version += 1
    session.flush()
    return device


def update_device_applied_version(session: Session, device_id: str, version: int) -> Optional[Device]:
    device = session.get(Device, device_id)
    if device is None:
        return None
    if device.config_applied_version is None or version > device.config_applied_version:
        device.config_applied_version = version
        session.flush()
    return device


def get_online_devices(session: Session) -> list[Device]:
    return list(session.execute(select(Device).where(Device.is_online == True)).scalars().all())  # noqa: E712


def delete_device(session: Session, device_id: str) -> bool:
    device = session.get(Device, device_id)
    if device is None:
        return False
    session.execute(delete(Notification).where(Notification.device_id == device_id))
    session.execute(delete(Alert).where(Alert.device_id == device_id))
    session.execute(delete(Command).where(Command.device_id == device_id))
    session.execute(delete(Telemetry).where(Telemetry.device_id == device_id))
    session.delete(device)
    session.flush()
    return True


# --- Telemetry ---

def insert_telemetry(
    session: Session,
    device_id: str,
    recorded_at: datetime,
    gas_value: int,
    temp: Optional[float],
    hum: Optional[float],
    level: str,
    mq2_value: Optional[int] = None,
) -> Telemetry:
    row = Telemetry(
        device_id=device_id,
        recorded_at=recorded_at,
        gas_value=gas_value,
        mq2_value=mq2_value,
        temp=temp,
        hum=hum,
        level=level,
    )
    session.add(row)
    session.flush()
    return row


def get_latest_telemetry(session: Session, device_id: str) -> Optional[Telemetry]:
    stmt = (
        select(Telemetry)
        .where(Telemetry.device_id == device_id)
        .order_by(desc(Telemetry.recorded_at), desc(Telemetry.id))
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def query_telemetry(
    session: Session,
    device_id: str,
    start_at: Optional[datetime],
    end_at: Optional[datetime],
    limit: int = 5000,
) -> list[Telemetry]:
    stmt = select(Telemetry).where(Telemetry.device_id == device_id)
    if start_at is not None:
        stmt = stmt.where(Telemetry.recorded_at >= start_at)
    if end_at is not None:
        stmt = stmt.where(Telemetry.recorded_at <= end_at)
    stmt = stmt.order_by(Telemetry.recorded_at.asc(), Telemetry.id.asc()).limit(limit)
    return list(session.execute(stmt).scalars().all())


# --- Alerts ---

def get_open_alert(session: Session, device_id: str) -> Optional[Alert]:
    stmt = (
        select(Alert)
        .where(Alert.device_id == device_id, Alert.cleared_at.is_(None))
        .order_by(desc(Alert.triggered_at))
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def create_alert(
    session: Session,
    device_id: str,
    level: str,
    gas_value: int,
    triggered_at: datetime,
    notified_at: Optional[datetime] = None,
    sensor_type: str = "mq135",
    mq2_value: Optional[int] = None,
) -> Alert:
    alert = Alert(
        device_id=device_id,
        level=level,
        sensor_type=sensor_type,
        gas_value=gas_value,
        mq2_value=mq2_value,
        triggered_at=triggered_at,
        notified_at=notified_at,
    )
    session.add(alert)
    session.flush()
    return alert


def list_alerts(session: Session, only_open: bool = False, limit: int = 200) -> list[Alert]:
    stmt = select(Alert)
    if only_open:
        stmt = stmt.where(Alert.cleared_at.is_(None))
    stmt = stmt.order_by(desc(Alert.triggered_at)).limit(limit)
    return list(session.execute(stmt).scalars().all())


def get_alert(session: Session, alert_id: int) -> Optional[Alert]:
    return session.get(Alert, alert_id)


# --- Commands ---

def create_command(
    session: Session,
    device_id: str,
    payload_json: str,
    issued_by: Optional[int],
    status: str = "pending",
) -> Command:
    cmd = Command(
        device_id=device_id,
        issued_by=issued_by,
        payload=payload_json,
        status=status,
        created_at=utcnow(),
    )
    session.add(cmd)
    session.flush()
    return cmd


def get_command(session: Session, command_id: str, device_id: Optional[str] = None) -> Optional[Command]:
    try:
        normalized_id = str(uuid.UUID(str(command_id)))
    except ValueError:
        return None
    stmt = select(Command).where(Command.id == normalized_id)
    if device_id is not None:
        stmt = stmt.where(Command.device_id == device_id)
    return session.execute(stmt).scalar_one_or_none()


def list_commands(session: Session, device_id: Optional[str] = None, limit: int = 100) -> list[Command]:
    stmt = select(Command)
    if device_id is not None:
        stmt = stmt.where(Command.device_id == device_id)
    stmt = stmt.order_by(desc(Command.created_at)).limit(limit)
    return list(session.execute(stmt).scalars().all())


# --- Notifications ---

def enqueue_notification(
    session: Session,
    message: str,
    alert_id: Optional[int] = None,
    device_id: Optional[str] = None,
    channel: str = "telegram",
) -> Notification:
    notif = Notification(
        alert_id=alert_id,
        device_id=device_id,
        channel=channel,
        message=message,
        status="pending",
        attempts=0,
        created_at=utcnow(),
    )
    session.add(notif)
    session.flush()
    return notif


def fetch_pending_notifications(session: Session, limit: int = 20) -> list[Notification]:
    stmt = (
        select(Notification)
        .where(Notification.status == "pending")
        .order_by(Notification.created_at.asc())
        .limit(limit)
    )
    return list(session.execute(stmt).scalars().all())
