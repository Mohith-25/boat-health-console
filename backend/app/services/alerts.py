"""Turn the engine's active conditions into alert rows.

One open alert per (type, sensor), enforced in code here and by a partial
unique index in the database. While a condition stays active its alert stays
open and only its details are refreshed, so a fault produces one alert, not
one per evaluation tick. An alert resolves once its condition has been clear
for RESOLVE_AFTER_S; if the condition returns within that time the same alert
continues, so a value sitting on a limit cannot flood the operator.
"""
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..health.engine import Condition
from ..health.rules import RESOLVE_AFTER_S
from ..models import Alert, AlertAcknowledgement, User, epoch
from . import audit


def reconcile(db: Session, conditions: list[Condition], now: datetime | None = None) -> list[Alert]:
    """Open, refresh and resolve alerts. Returns the alerts that changed status."""
    now = now or datetime.now(timezone.utc)
    open_alerts = {(a.type, a.sensor_id): a for a in
                   db.scalars(select(Alert).where(Alert.status == "open")).unique().all()}
    active = {c.key: c for c in conditions}
    changed: list[Alert] = []

    for key, cond in active.items():
        alert = open_alerts.get(key)
        if alert is None:
            alert = Alert(type=cond.type, sensor_id=cond.sensor_id, severity=cond.severity,
                          status="open", message=cond.message, details=cond.details,
                          created_at=now, last_active_at=now)
            db.add(alert)
            changed.append(alert)
        else:
            # Keep the latest measurement (e.g. how long it has been silent) on the open alert.
            alert.message = cond.message
            alert.details = cond.details
            alert.last_active_at = now

    for key, alert in open_alerts.items():
        if key not in active and now.timestamp() - epoch(alert.last_active_at) >= RESOLVE_AFTER_S:
            alert.status = "resolved"
            alert.resolved_at = now
            changed.append(alert)

    db.commit()
    return changed


def acknowledge(db: Session, alert_id: int, user: User, note: str | None) -> Alert:
    # Row lock (Postgres): two operators pressing Acknowledge together cannot both succeed.
    alert = db.scalars(
        select(Alert).where(Alert.id == alert_id).with_for_update(of=Alert)
    ).unique().one_or_none()
    if alert is None:
        audit.record(db, user, "acknowledge_alert", f"alert:{alert_id}", "failed", {"reason": "not found"})
        db.commit()
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Alert {alert_id} does not exist.")
    if alert.acknowledged_at is not None:
        by = alert.acknowledged_by.username if alert.acknowledged_by else "someone"
        when = alert.acknowledged_at.isoformat()
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Alert {alert_id} was already acknowledged by {by} at {when}.")
    now = datetime.now(timezone.utc)
    alert.acknowledged_at = now
    alert.acknowledged_by_id = user.id
    db.add(AlertAcknowledgement(alert_id=alert.id, user_id=user.id, acknowledged_at=now, note=note))
    audit.record(db, user, "acknowledge_alert", f"alert:{alert_id}", "allowed",
                 {"alert_type": alert.type, "sensor": alert.sensor_id, "note": note})
    db.commit()
    db.refresh(alert)
    return alert
