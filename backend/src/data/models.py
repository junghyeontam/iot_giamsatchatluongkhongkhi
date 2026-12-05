"""SQLAlchemy 2.x ORM models matching db/001_schema.sql, 002_telegram.sql, 003_v1_1_migration.sql."""

from datetime import datetime, timezone
from typing import Optional
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Unicode,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Naive UTC datetime for SQL Server DATETIME2(3) consistency."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Use BigInteger on SQL Server, Integer on SQLite (so SQLite autoincrement works in tests)
BIGINT_PK = BigInteger().with_variant(Integer, "sqlite")


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "Users"
    __table_args__ = (
        CheckConstraint("Role IN ('admin', 'viewer')", name="CK_Users_Role"),
    )

    id: Mapped[int] = mapped_column("Id", Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column("Username", Unicode(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column("PasswordHash", String(100), nullable=False)
    role: Mapped[str] = mapped_column("Role", String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column("CreatedAt", DateTime, default=utcnow, nullable=False)


class Device(Base):
    __tablename__ = "Devices"
    __table_args__ = (
        CheckConstraint("Mode IN ('auto', 'manual')", name="CK_Devices_Mode"),
        CheckConstraint("WarnLevel > 0 AND WarnLevel < DangerLevel", name="CK_Devices_Thresholds"),
        CheckConstraint(
            "Mq2WarnLevel > 0 AND Mq2WarnLevel < Mq2DangerLevel",
            name="CK_Devices_Mq2Thresholds",
        ),
        CheckConstraint(
            "TempWarnLevel > 0 AND TempWarnLevel < TempDangerLevel",
            name="CK_Devices_TempThresholds",
        ),
        CheckConstraint(
            "HumWarnLevel > 0 AND HumWarnLevel < HumDangerLevel AND HumDangerLevel <= 100",
            name="CK_Devices_HumThresholds",
        ),
    )

    device_id: Mapped[str] = mapped_column("DeviceId", String(64), primary_key=True)
    name: Mapped[str] = mapped_column("Name", Unicode(100), nullable=False)
    location: Mapped[Optional[str]] = mapped_column("Location", Unicode(100), nullable=True)
    token_hash: Mapped[str] = mapped_column("TokenHash", String(64), nullable=False)
    mode: Mapped[str] = mapped_column("Mode", String(10), default="auto", nullable=False)
    fan_on: Mapped[bool] = mapped_column("FanOn", Boolean, default=False, nullable=False)
    buzzer_on: Mapped[bool] = mapped_column("BuzzerOn", Boolean, default=False, nullable=False)
    warn_level: Mapped[int] = mapped_column("WarnLevel", Integer, default=300, nullable=False)
    danger_level: Mapped[int] = mapped_column("DangerLevel", Integer, default=400, nullable=False)
    mq2_warn_level: Mapped[int] = mapped_column("Mq2WarnLevel", Integer, default=300, nullable=False)
    mq2_danger_level: Mapped[int] = mapped_column("Mq2DangerLevel", Integer, default=500, nullable=False)
    temp_warn_level: Mapped[float] = mapped_column("TempWarnLevel", Numeric(5, 2), default=35.0, nullable=False)
    temp_danger_level: Mapped[float] = mapped_column("TempDangerLevel", Numeric(5, 2), default=45.0, nullable=False)
    hum_warn_level: Mapped[float] = mapped_column("HumWarnLevel", Numeric(5, 2), default=85.0, nullable=False)
    hum_danger_level: Mapped[float] = mapped_column("HumDangerLevel", Numeric(5, 2), default=95.0, nullable=False)
    config_version: Mapped[int] = mapped_column("ConfigVersion", Integer, default=1, nullable=False)
    config_applied_version: Mapped[Optional[int]] = mapped_column(
        "ConfigAppliedVersion", Integer, nullable=True
    )
    is_online: Mapped[bool] = mapped_column("IsOnline", Boolean, default=False, nullable=False)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column("LastSeenAt", DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column("CreatedAt", DateTime, default=utcnow, nullable=False)


class Telemetry(Base):
    __tablename__ = "Telemetry"
    __table_args__ = (
        CheckConstraint("GasValue >= 0", name="CK_Telemetry_GasValue"),
        CheckConstraint("Mq2Value IS NULL OR Mq2Value >= 0", name="CK_Telemetry_Mq2Value"),
        CheckConstraint("Hum IS NULL OR (Hum >= 0 AND Hum <= 100)", name="CK_Telemetry_Hum"),
        CheckConstraint("Level IN ('normal', 'warning', 'danger')", name="CK_Telemetry_Level"),
    )

    id: Mapped[int] = mapped_column("Id", BIGINT_PK, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        "DeviceId", String(64), ForeignKey("Devices.DeviceId"), nullable=False
    )
    recorded_at: Mapped[datetime] = mapped_column("RecordedAt", DateTime, nullable=False)
    gas_value: Mapped[int] = mapped_column("GasValue", Integer, nullable=False)
    mq2_value: Mapped[Optional[int]] = mapped_column("Mq2Value", Integer, nullable=True)
    temp: Mapped[Optional[float]] = mapped_column("Temp", Numeric(5, 2), nullable=True)
    hum: Mapped[Optional[float]] = mapped_column("Hum", Numeric(5, 2), nullable=True)
    level: Mapped[str] = mapped_column("Level", String(16), default="normal", nullable=False)


class Alert(Base):
    __tablename__ = "Alerts"
    __table_args__ = (
        CheckConstraint("Level IN ('warning', 'danger')", name="CK_Alerts_Level"),
        CheckConstraint("GasValue >= 0", name="CK_Alerts_GasValue"),
        CheckConstraint(
            "SensorType IN ('mq135', 'mq2', 'temp', 'hum', 'both', 'multi')",
            name="CK_Alerts_SensorType",
        ),
        CheckConstraint("Mq2Value IS NULL OR Mq2Value >= 0", name="CK_Alerts_Mq2Value"),
    )

    id: Mapped[int] = mapped_column("Id", BIGINT_PK, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        "DeviceId", String(64), ForeignKey("Devices.DeviceId"), nullable=False
    )
    level: Mapped[str] = mapped_column("Level", String(16), nullable=False)
    sensor_type: Mapped[str] = mapped_column("SensorType", String(16), default="mq135", nullable=False)
    gas_value: Mapped[int] = mapped_column("GasValue", Integer, nullable=False)
    mq2_value: Mapped[Optional[int]] = mapped_column("Mq2Value", Integer, nullable=True)
    triggered_at: Mapped[datetime] = mapped_column("TriggeredAt", DateTime, default=utcnow, nullable=False)
    cleared_at: Mapped[Optional[datetime]] = mapped_column("ClearedAt", DateTime, nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column("AcknowledgedAt", DateTime, nullable=True)
    acknowledged_by: Mapped[Optional[int]] = mapped_column(
        "AcknowledgedBy", Integer, ForeignKey("Users.Id"), nullable=True
    )
    notified_at: Mapped[Optional[datetime]] = mapped_column("NotifiedAt", DateTime, nullable=True)


class Command(Base):
    __tablename__ = "Commands"
    __table_args__ = (
        CheckConstraint(
            "Status IN ('pending', 'sent', 'acked', 'failed', 'timeout')",
            name="CK_Commands_Status",
        ),
    )

    id: Mapped[str] = mapped_column(
        "Id", Uuid(as_uuid=False), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    device_id: Mapped[str] = mapped_column(
        "DeviceId", String(64), ForeignKey("Devices.DeviceId"), nullable=False
    )
    issued_by: Mapped[Optional[int]] = mapped_column(
        "IssuedBy", Integer, ForeignKey("Users.Id"), nullable=True
    )
    payload: Mapped[str] = mapped_column("Payload", Unicode(500), nullable=False)
    status: Mapped[str] = mapped_column("Status", String(16), default="pending", nullable=False)
    ack_payload: Mapped[Optional[str]] = mapped_column("AckPayload", Unicode(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column("CreatedAt", DateTime, default=utcnow, nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column("SentAt", DateTime, nullable=True)
    acked_at: Mapped[Optional[datetime]] = mapped_column("AckedAt", DateTime, nullable=True)


class Notification(Base):
    __tablename__ = "Notifications"
    __table_args__ = (
        CheckConstraint("Channel IN ('telegram')", name="CK_Notifications_Channel"),
        CheckConstraint("Status IN ('pending', 'sent', 'failed')", name="CK_Notifications_Status"),
        CheckConstraint("Attempts >= 0 AND Attempts <= 5", name="CK_Notifications_Attempts"),
    )

    id: Mapped[int] = mapped_column("Id", BIGINT_PK, primary_key=True, autoincrement=True)
    alert_id: Mapped[Optional[int]] = mapped_column(
        "AlertId", BIGINT_PK, ForeignKey("Alerts.Id"), nullable=True
    )
    device_id: Mapped[Optional[str]] = mapped_column(
        "DeviceId", String(64), ForeignKey("Devices.DeviceId"), nullable=True
    )
    channel: Mapped[str] = mapped_column("Channel", String(32), default="telegram", nullable=False)
    message: Mapped[str] = mapped_column("Message", Unicode(1000), nullable=False)
    status: Mapped[str] = mapped_column("Status", String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column("Attempts", Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column("LastError", Unicode(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column("CreatedAt", DateTime, default=utcnow, nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column("SentAt", DateTime, nullable=True)
