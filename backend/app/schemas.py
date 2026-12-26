"""Request and response shapes, with validation that gives clear messages."""
import math
import time
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .health.rules import MAX_FUTURE_S

SensorId = Literal["gps", "battery", "motion"]
MAX_BIGINT = 2**63 - 1  # largest value PostgreSQL can store in sensor_readings.seq
MAX_INT = 2**31 - 1  # largest alert id


def no_nul(v: str | None) -> str | None:
    if v is not None and "\x00" in v:
        raise ValueError("must not contain a null character")
    return v


# ---------------------------------------------------------------- readings
class GpsValue(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    speed_mps: float = Field(ge=0, le=50)
    heading_deg: float = Field(ge=0, lt=360)
    sats: int = Field(ge=0, le=64)


class BatteryValue(BaseModel):
    percent: float = Field(ge=0, le=100)
    voltage: float = Field(ge=0, le=60)


class MotionValue(BaseModel):
    ax: float
    ay: float
    az: float
    gx: float
    gy: float
    gz: float

    @model_validator(mode="after")
    def finite(self):
        for name, v in self.model_dump().items():
            if not math.isfinite(v) or abs(v) > 200:
                raise ValueError(f"{name}={v} is outside the physical range of the IMU (|x| <= 200)")
        return self


VALUE_MODELS = {"gps": GpsValue, "battery": BatteryValue, "motion": MotionValue}


class ReadingIn(BaseModel):
    sensor: SensorId
    seq: int = Field(ge=0, le=MAX_BIGINT)
    ts: float = Field(description="Sensor timestamp, Unix epoch seconds (boat clock)")
    value: dict = Field(description="Sensor-specific fields, e.g. {lat, lon, ...} for gps")

    @field_validator("ts")
    @classmethod
    def plausible_ts(cls, v: float) -> float:
        if not math.isfinite(v) or v < 1_500_000_000:
            raise ValueError("ts must be Unix epoch seconds after 2017")
        ahead = v - time.time()
        if ahead > MAX_FUTURE_S:
            raise ValueError(f"ts is {ahead:.1f}s in the future (limit {MAX_FUTURE_S:.0f}s): "
                             "the boat clock is ahead of the shore clock")
        return v

    @model_validator(mode="after")
    def check_value(self):
        # Validates the value against the shape for this sensor; raises with field names.
        self.value = VALUE_MODELS[self.sensor](**self.value).model_dump()
        return self


class IngestBatch(BaseModel):
    readings: list[ReadingIn] = Field(min_length=1, max_length=5000)


class IngestResult(BaseModel):
    accepted: int
    became_latest: int
    late: int
    duplicates: int


# -------------------------------------------------------------------- auth
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)

    _no_nul = field_validator("username")(no_nul)


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


# ------------------------------------------------------------------ alerts
class AlertOut(BaseModel):
    id: int
    type: str
    sensor_id: str | None
    severity: str
    status: str
    message: str
    details: dict
    created_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_by: str | None

    @classmethod
    def of(cls, a) -> "AlertOut":
        return cls(
            id=a.id, type=a.type, sensor_id=a.sensor_id, severity=a.severity, status=a.status,
            message=a.message, details=a.details or {}, created_at=a.created_at,
            resolved_at=a.resolved_at, acknowledged_at=a.acknowledged_at,
            acknowledged_by=a.acknowledged_by.username if a.acknowledged_by else None,
        )


class AckIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)

    _no_nul = field_validator("note")(no_nul)


# --------------------------------------------------------------- simulator
class FaultIn(BaseModel):
    fault: Literal["silent", "frozen", "link_drop"]
    action: Literal["start", "stop"] = "start"
    sensor: SensorId | None = None
    duration_s: float | None = Field(
        default=None, gt=0, le=600,
        description="link_drop only: restore the link automatically after this many seconds",
    )

    @model_validator(mode="after")
    def sensor_needed(self):
        if self.fault in ("silent", "frozen") and self.sensor is None:
            raise ValueError(f"'{self.fault}' needs a sensor: one of gps, battery, motion")
        if self.fault == "link_drop" and self.sensor is not None:
            raise ValueError("'link_drop' affects the whole link; do not pass a sensor")
        return self
