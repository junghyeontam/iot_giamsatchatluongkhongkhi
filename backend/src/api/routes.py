"""REST API endpoints for AirGuard IoT (Section 9 of spec.md)."""

from collections import defaultdict
from datetime import datetime, timezone
import json
import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError

from ..commands.service import (
    CommandConflictError,
    DeviceNotFoundError,
    DeviceOfflineError,
    InvalidThresholdsError,
)
from ..data import repository as repo
from ..data.models import Alert, Command, Device, Telemetry, utcnow
from ..ingest.auth import generate_device_token, hash_device_token
from ..processing.rules import level_rank
from .auth import AuthUser, create_access_token, get_current_user, require_admin, verify_password

router = APIRouter(prefix="/api")

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_dt(value: Optional[str], field_name: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        cleaned = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO datetime for '{field_name}'",
        ) from exc


def _config_status(device: Device) -> str:
    if device.config_applied_version is not None and device.config_applied_version >= device.config_version:
        return "applied"
    return "pending"


def _serialize_device(device: Device, latest: Optional[Telemetry]) -> dict:
    return {
        "deviceId": device.device_id,
        "name": device.name,
        "location": device.location,
        "isOnline": bool(device.is_online),
        "mode": device.mode,
        "fanOn": bool(device.fan_on),
        "buzzerOn": bool(device.buzzer_on),
        "thresholds": {
            "warn": device.warn_level,
            "danger": device.danger_level,
            "mq2Warn": device.mq2_warn_level,
            "mq2Danger": device.mq2_danger_level,
            "tempWarn": float(device.temp_warn_level),
            "tempDanger": float(device.temp_danger_level),
            "humWarn": float(device.hum_warn_level),
            "humDanger": float(device.hum_danger_level),
        },
        "configVersion": device.config_version,
        "configAppliedVersion": device.config_applied_version,
        "configStatus": _config_status(device),
        "lastSeenAt": _iso_utc(device.last_seen_at),
        "latest": (
            {
                "ts": _iso_utc(latest.recorded_at),
                "gas": latest.gas_value,
                "mq2": latest.mq2_value,
                "temp": float(latest.temp) if latest.temp is not None else None,
                "hum": float(latest.hum) if latest.hum is not None else None,
                "level": latest.level,
            }
            if latest is not None
            else None
        ),
    }


def _serialize_command(cmd: Command) -> dict:
    try:
        parsed_payload = json.loads(cmd.payload)
    except Exception:
        parsed_payload = cmd.payload
    try:
        parsed_ack = json.loads(cmd.ack_payload) if cmd.ack_payload else None
    except Exception:
        parsed_ack = cmd.ack_payload
    return {
        "commandId": str(cmd.id),
        "deviceId": cmd.device_id,
        "payload": parsed_payload,
        "status": cmd.status,
        "ackPayload": parsed_ack,
        "createdAt": _iso_utc(cmd.created_at),
        "sentAt": _iso_utc(cmd.sent_at),
        "ackedAt": _iso_utc(cmd.acked_at),
    }


def _serialize_alert(alert: Alert) -> dict:
    return {
        "id": alert.id,
        "deviceId": alert.device_id,
        "level": alert.level,
        "sensorType": alert.sensor_type,
        "gas": alert.gas_value,
        "mq2": alert.mq2_value,
        "triggeredAt": _iso_utc(alert.triggered_at),
        "clearedAt": _iso_utc(alert.cleared_at),
        "acknowledgedAt": _iso_utc(alert.acknowledged_at),
        "acknowledgedBy": alert.acknowledged_by,
        "notifiedAt": _iso_utc(alert.notified_at),
        "state": "open" if alert.cleared_at is None else "cleared",
    }


# --- Request Models ---

class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class CreateDeviceRequest(BaseModel):
    deviceId: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    location: Optional[str] = Field(default=None, max_length=100)
    warn: int = 300
    danger: int = 400
    mq2Warn: int = 300
    mq2Danger: int = 500
    tempWarn: float = 35.0
    tempDanger: float = 45.0
    humWarn: float = 85.0
    humDanger: float = 95.0


class UpdateThresholdsRequest(BaseModel):
    warn: int
    danger: int
    mq2Warn: Optional[int] = None
    mq2Danger: Optional[int] = None
    tempWarn: Optional[float] = None
    tempDanger: Optional[float] = None
    humWarn: Optional[float] = None
    humDanger: Optional[float] = None


class CreateCommandRequest(BaseModel):
    mode: Optional[Literal["auto", "manual"]] = None
    fan: Optional[bool] = None
    buzzer: Optional[bool] = None


# --- Auth ---

@router.post("/auth/login")
def login(body: LoginRequest, request: Request):
    db = request.app.state.db
    settings = request.app.state.settings
    try:
        user = db.run_once(lambda s: repo.get_user_by_username(s, body.username))
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")

    token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        secret=settings.jwt_secret,
        expire_hours=settings.jwt_expire_hours,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "username": user.username,
        "role": user.role,
        "expiresInSeconds": settings.jwt_expire_hours * 3600,
    }


# --- System Health ---

@router.get("/system/health")
def system_health(request: Request, _user: AuthUser = Depends(get_current_user)):
    db = request.app.state.db
    health = request.app.state.health
    if db.ping() and health.buffered_count() > 0:
        request.app.state.processing.flush_buffered_telemetry()
    return health.snapshot()


# --- Devices ---

@router.get("/devices")
def get_devices(request: Request, _user: AuthUser = Depends(get_current_user)):
    db = request.app.state.db
    try:
        def _tx(session):
            devices = repo.list_devices(session)
            return [_serialize_device(d, repo.get_latest_telemetry(session, d.device_id)) for d in devices]

        return db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc


@router.post("/devices", status_code=status.HTTP_201_CREATED)
def post_device(body: CreateDeviceRequest, request: Request, _admin: AuthUser = Depends(require_admin)):
    if not _DEVICE_ID_RE.match(body.deviceId):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid deviceId format")
    if not (0 < body.warn < body.danger):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MQ-135 thresholds must satisfy 0 < warn < danger",
        )
    if not (0 < body.mq2Warn < body.mq2Danger):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MQ-2 thresholds must satisfy 0 < mq2Warn < mq2Danger",
        )
    if not (0 < body.tempWarn < body.tempDanger <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DHT11 temp thresholds must satisfy 0 < tempWarn < tempDanger <= 100",
        )
    if not (0 < body.humWarn < body.humDanger <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="DHT11 humidity thresholds must satisfy 0 < humWarn < humDanger <= 100",
        )

    db = request.app.state.db
    raw_token = generate_device_token()
    token_hash = hash_device_token(raw_token)

    try:
        def _tx(session):
            if repo.get_device(session, body.deviceId) is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Device '{body.deviceId}' already exists",
                )
            dev = repo.create_device(
                session=session,
                device_id=body.deviceId,
                name=body.name,
                location=body.location,
                token_hash=token_hash,
                warn_level=body.warn,
                danger_level=body.danger,
                mq2_warn_level=body.mq2Warn,
                mq2_danger_level=body.mq2Danger,
                temp_warn_level=body.tempWarn,
                temp_danger_level=body.tempDanger,
                hum_warn_level=body.humWarn,
                hum_danger_level=body.humDanger,
            )
            return _serialize_device(dev, None)

        data = db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if getattr(request.app.state, "mqtt", None) is not None:
        request.app.state.mqtt.invalidate_token_cache(body.deviceId)

    # Return plaintext token ONCE per Section 9
    data["token"] = raw_token
    return data


@router.get("/devices/{device_id}")
def get_device_detail(device_id: str, request: Request, _user: AuthUser = Depends(get_current_user)):
    db = request.app.state.db
    try:
        def _tx(session):
            dev = repo.get_device(session, device_id)
            if dev is None:
                return None
            return _serialize_device(dev, repo.get_latest_telemetry(session, device_id))

        result = db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return result


@router.delete("/devices/{device_id}")
def delete_device_endpoint(
    device_id: str,
    request: Request,
    _admin: AuthUser = Depends(require_admin),
):
    db = request.app.state.db
    try:
        deleted = db.run_once(lambda s: repo.delete_device(s, device_id))
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")

    if getattr(request.app.state, "mqtt", None) is not None:
        request.app.state.mqtt.invalidate_token_cache(device_id)

    return {"deleted": True, "deviceId": device_id}


@router.get("/devices/{device_id}/config")
def get_device_config(device_id: str, request: Request, _user: AuthUser = Depends(get_current_user)):
    db = request.app.state.db
    try:
        dev = db.run_once(lambda s: repo.get_device(s, device_id))
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if dev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return {
        "deviceId": dev.device_id,
        "warn": dev.warn_level,
        "danger": dev.danger_level,
        "mq2Warn": dev.mq2_warn_level,
        "mq2Danger": dev.mq2_danger_level,
        "tempWarn": float(dev.temp_warn_level),
        "tempDanger": float(dev.temp_danger_level),
        "humWarn": float(dev.hum_warn_level),
        "humDanger": float(dev.hum_danger_level),
        "configVersion": dev.config_version,
        "configAppliedVersion": dev.config_applied_version,
        "configStatus": _config_status(dev),
    }


@router.put("/devices/{device_id}/thresholds")
def put_device_thresholds(
    device_id: str,
    body: UpdateThresholdsRequest,
    request: Request,
    _admin: AuthUser = Depends(require_admin),
):
    cmd_service = request.app.state.commands
    try:
        result = cmd_service.update_thresholds(
            device_id,
            body.warn,
            body.danger,
            body.mq2Warn,
            body.mq2Danger,
            body.tempWarn,
            body.tempDanger,
            body.humWarn,
            body.humDanger,
        )
    except InvalidThresholdsError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DeviceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    payload = {
        "warn": result.warn,
        "danger": result.danger,
        "mq2Warn": result.mq2_warn,
        "mq2Danger": result.mq2_danger,
        "tempWarn": result.temp_warn,
        "tempDanger": result.temp_danger,
        "humWarn": result.hum_warn,
        "humDanger": result.hum_danger,
        "configVersion": result.config_version,
        "configStatus": result.config_status,
    }
    http_status = status.HTTP_200_OK if result.config_status == "applied" else status.HTTP_202_ACCEPTED
    return JSONResponse(status_code=http_status, content=payload)


# --- Telemetry History ---

@router.get("/devices/{device_id}/telemetry")
def get_device_telemetry(
    device_id: str,
    request: Request,
    from_ts: Optional[str] = Query(default=None, alias="from"),
    to_ts: Optional[str] = Query(default=None, alias="to"),
    bucket: int = Query(default=0, ge=0, le=1440),
    _user: AuthUser = Depends(get_current_user),
):
    start_dt = _parse_iso_dt(from_ts, "from")
    end_dt = _parse_iso_dt(to_ts, "to")
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="'from' must be <= 'to'")

    db = request.app.state.db
    try:
        def _tx(session):
            if repo.get_device(session, device_id) is None:
                return None
            return repo.query_telemetry(session, device_id, start_dt, end_dt)

        rows = db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if rows is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")

    if bucket <= 0:
        return [
            {
                "ts": _iso_utc(r.recorded_at),
                "gas": r.gas_value,
                "mq2": r.mq2_value,
                "temp": float(r.temp) if r.temp is not None else None,
                "hum": float(r.hum) if r.hum is not None else None,
                "level": r.level,
            }
            for r in rows
        ]

    # Bucket aggregation in minutes
    bucket_sec = bucket * 60
    grouped: dict[int, list[Telemetry]] = defaultdict(list)
    for row in rows:
        epoch = int(row.recorded_at.replace(tzinfo=timezone.utc).timestamp())
        slot = (epoch // bucket_sec) * bucket_sec
        grouped[slot].append(row)

    aggregated = []
    for slot in sorted(grouped.keys()):
        items = grouped[slot]
        mq2_vals = [i.mq2_value for i in items if i.mq2_value is not None]
        temps = [float(i.temp) for i in items if i.temp is not None]
        hums = [float(i.hum) for i in items if i.hum is not None]
        worst_level = max((i.level for i in items), key=level_rank)
        aggregated.append(
            {
                "ts": _iso_utc(datetime.fromtimestamp(slot, tz=timezone.utc)),
                "gas": round(sum(i.gas_value for i in items) / len(items)),
                "mq2": round(sum(mq2_vals) / len(mq2_vals)) if mq2_vals else None,
                "temp": round(sum(temps) / len(temps), 2) if temps else None,
                "hum": round(sum(hums) / len(hums), 2) if hums else None,
                "level": worst_level,
            }
        )
    return aggregated


# --- Commands ---

@router.post("/devices/{device_id}/commands")
def post_device_command(
    device_id: str,
    body: CreateCommandRequest,
    request: Request,
    admin: AuthUser = Depends(require_admin),
):
    if body.mode is None and body.fan is None and body.buzzer is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least 'mode', 'fan', or 'buzzer'",
        )

    cmd_service = request.app.state.commands
    try:
        return cmd_service.send_command(
            device_id=device_id,
            mode=body.mode,
            fan=body.fan,
            buzzer=body.buzzer,
            issued_by=admin.id,
        )
    except DeviceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DeviceOfflineError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except CommandConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc


@router.get("/devices/{device_id}/commands")
def list_device_commands(
    device_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    _user: AuthUser = Depends(get_current_user),
):
    db = request.app.state.db
    try:
        def _tx(session):
            if repo.get_device(session, device_id) is None:
                return None
            return [_serialize_command(c) for c in repo.list_commands(session, device_id=device_id, limit=limit)]

        result = db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return result


@router.get("/devices/{device_id}/commands/{cmd_id}")
def get_device_command(
    device_id: str,
    cmd_id: str,
    request: Request,
    _user: AuthUser = Depends(get_current_user),
):
    db = request.app.state.db
    try:
        cmd = db.run_once(lambda s: repo.get_command(s, cmd_id, device_id=device_id))
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc

    if cmd is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Command not found")
    return _serialize_command(cmd)


# --- Alerts ---

@router.get("/alerts")
def get_alerts(
    request: Request,
    open: bool = Query(default=False),
    _user: AuthUser = Depends(get_current_user),
):
    db = request.app.state.db
    try:
        alerts = db.run_once(lambda s: repo.list_alerts(s, only_open=open))
        return [_serialize_alert(a) for a in alerts]
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc


@router.post("/alerts/{alert_id}/ack")
def ack_alert(
    alert_id: int,
    request: Request,
    admin: AuthUser = Depends(require_admin),
):
    db = request.app.state.db
    try:
        def _tx(session):
            alert = repo.get_alert(session, alert_id)
            if alert is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found")
            if alert.acknowledged_at is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Alert already acknowledged")
            alert.acknowledged_at = utcnow()
            alert.acknowledged_by = admin.id
            session.flush()
            return _serialize_alert(alert)

        return db.run_once(_tx)
    except OperationalError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Database unavailable") from exc
