import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import state
from ..auth import current_user
from ..db import get_db
from ..health.rules import RULES
from ..models import SensorReading, epoch

router = APIRouter(tags=["sensors"], dependencies=[Depends(current_user)])


@router.get("/sensors")
def list_sensors():
    """Latest value, its age (boat clock) and its state for each sensor."""
    return state.engine.snapshot(time.time())


@router.get("/sensors/{sensor_id}/history")
def history(
    sensor_id: str,
    seconds: float = Query(60, gt=0, le=3600, description="How far back, by sensor time"),
    limit: int = Query(2000, ge=1, le=10000),
    db: Session = Depends(get_db),
):
    """Stored readings ordered by sensor time. `is_late` marks backlog readings."""
    if sensor_id not in RULES:
        raise HTTPException(404, f"Unknown sensor '{sensor_id}'. Known sensors: {', '.join(RULES)}.")
    since = datetime.fromtimestamp(time.time() - seconds, tz=timezone.utc)
    rows = db.scalars(
        select(SensorReading)
        .where(SensorReading.sensor_id == sensor_id, SensorReading.sensor_ts >= since)
        .order_by(SensorReading.sensor_ts.desc())
        .limit(limit)
    ).all()
    return {
        "sensor": sensor_id,
        "readings": [
            {"seq": r.seq, "sensor_ts": epoch(r.sensor_ts), "received_ts": epoch(r.received_ts),
             "lag_ms": r.lag_ms, "is_late": r.is_late, "value": r.value}
            for r in reversed(rows)
        ],
    }
