"""MQTT JSON payload validation schemas (Section 7 of spec.md)."""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TelemetryPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ts: int = Field(ge=0)
    gas: int = Field(ge=0)
    mq2: Optional[int] = Field(default=None, ge=0)
    temp: Optional[float] = None
    hum: Optional[float] = Field(default=None, ge=0, le=100)
    mode: Literal["auto", "manual"] = "auto"
    fan: bool = False
    buzzer: bool = False
    level: Literal["normal", "warning", "danger"] = "normal"
    token: Optional[str] = None


class StatusPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    online: bool
    fw: Optional[str] = None
    token: Optional[str] = None


class AckPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1)
    status: Literal["ok", "ignored", "error"]
    mode: Optional[Literal["auto", "manual"]] = None
    fan: Optional[bool] = None
    buzzer: Optional[bool] = None
    token: Optional[str] = None


class ConfigAckPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    v: int = Field(ge=0)
    status: Literal["ok", "invalid", "stale"]
    warn: Optional[int] = None
    danger: Optional[int] = None
    mq2Warn: Optional[int] = None
    mq2Danger: Optional[int] = None
    tempWarn: Optional[float] = None
    tempDanger: Optional[float] = None
    humWarn: Optional[float] = None
    humDanger: Optional[float] = None
    token: Optional[str] = None

    @field_validator("warn", "danger", "mq2Warn", "mq2Danger", "tempWarn", "tempDanger", "humWarn", "humDanger")
    @classmethod
    def non_negative(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0:
            raise ValueError("threshold must be non-negative")
        return value
