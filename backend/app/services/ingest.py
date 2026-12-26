"""Store incoming readings and feed them to the health engine."""
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .. import db as dbmod
from ..health.engine import HealthEngine, Reading
from ..models import SensorReading
from ..schemas import IngestBatch, IngestResult


def _ts(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def ingest_batch(db: Session, engine: HealthEngine, batch: IngestBatch,
                 received_at: float | None = None) -> IngestResult:
    received_at = received_at if received_at is not None else time.time()
    rows, became, late, dups = [], 0, 0, 0
    for r in batch.readings:
        outcome = engine.ingest(Reading(r.sensor, r.seq, r.ts, received_at, r.value))
        became += outcome.became_latest
        late += outcome.late
        dups += outcome.duplicate
        rows.append({
            "sensor_id": r.sensor, "seq": r.seq, "sensor_ts": _ts(r.ts),
            "received_ts": _ts(received_at), "lag_ms": int((received_at - r.ts) * 1000),
            "is_late": outcome.late, "value": r.value,
        })

    # The live engine already has the readings, so the screen stays current. If the database
    # is down, fail fast: the boat keeps the batch and resends it later (duplicates are ignored).
    # Only the background alert loop probes a dead database, so no ingest request ever waits
    # on a connect timeout and live data keeps flowing.
    if not dbmod.health.healthy:
        raise HTTPException(503, "Database unavailable; resend this batch later.")
    insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
    # (sensor_id, sensor_ts) is unique: a reading replayed twice is stored once.
    stmt = insert(SensorReading).values(rows).on_conflict_do_nothing(
        index_elements=["sensor_id", "sensor_ts"]
    )
    try:
        db.execute(stmt)
        db.commit()
    except OperationalError:
        dbmod.health.failed()
        raise
    dbmod.health.ok()
    return IngestResult(accepted=len(rows), became_latest=became, late=late, duplicates=dups)
