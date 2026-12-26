"""Relational schema.

Each reading keeps two clocks:
  sensor_ts   - when the boat's sensor took the reading (boat clock)
  received_ts - when this server stored it (shore clock)
The pair (sensor_id, sensor_ts) is unique, so a replayed backlog cannot
create duplicate rows.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    text,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

JsonType = JSON().with_variant(JSONB(), "postgresql")
# SQLite only autoincrements INTEGER primary keys; Postgres gets BIGSERIAL.
BigId = BigInteger().with_variant(Integer(), "sqlite")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def epoch(dt: datetime) -> float:
    """Unix seconds. Naive datetimes (SQLite in tests drops the zone) are taken as UTC."""
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('viewer', 'operator')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Sensor(Base):
    __tablename__ = "sensors"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # 'gps', 'battery', 'motion'
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_hz: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)


class SensorReading(Base):
    __tablename__ = "sensor_readings"
    __table_args__ = (
        # Also serves as the (sensor, time) index for history queries; no second index needed.
        UniqueConstraint("sensor_id", "sensor_ts", name="uq_reading_sensor_ts"),
        Index("ix_reading_received", "received_ts"),  # retention deletes
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    sensor_id: Mapped[str] = mapped_column(ForeignKey("sensors.id"), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sensor_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lag_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    # True when the reading arrived late (lag above the stale limit) - a backlog reading.
    is_late: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    value: Mapped[dict] = mapped_column(JsonType, nullable=False)


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved')", name="ck_alert_status"),
        Index("ix_alert_status_created", "status", "created_at"),
        # The database itself guarantees at most one open alert per (type, sensor).
        Index("uq_alert_one_open", "type", text("coalesce(sensor_id, '')"), unique=True,
              postgresql_where=text("status = 'open'"), sqlite_where=text("status = 'open'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)  # silent|frozen|stale_burst|link_lost
    sensor_id: Mapped[str | None] = mapped_column(ForeignKey("sensors.id"), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Last time the engine reported the condition; drives resolve hysteresis.
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    acknowledged_by: Mapped[User | None] = relationship(lazy="joined")


class AlertAcknowledgement(Base):
    __tablename__ = "alert_acknowledgements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str | None] = mapped_column(Text)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    username: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[str | None] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)  # allowed|denied|failed
    details: Mapped[dict] = mapped_column(JsonType, nullable=False, default=dict)


class FaultEvent(Base):
    """Every fault start/stop, so detection delay can be measured from the DB."""

    __tablename__ = "fault_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fault: Mapped[str] = mapped_column(String(32), nullable=False)
    sensor_id: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(8), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
