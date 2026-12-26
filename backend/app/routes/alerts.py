from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import state
from ..auth import current_user, require_role
from ..db import get_db
from ..models import Alert, AlertAcknowledgement, AuditLog, User
from ..schemas import MAX_INT, AckIn, AlertOut
from ..services import alerts as alert_service

router = APIRouter(tags=["alerts"])
AlertId = Annotated[int, Path(ge=1, le=MAX_INT)]


@router.get("/alerts", response_model=list[AlertOut], dependencies=[Depends(current_user)])
def list_alerts(
    status: Literal["open", "resolved", "all"] = "all",
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    """Open and past alerts, newest first."""
    q = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
    if status != "all":
        q = q.where(Alert.status == status)
    return [AlertOut.of(a) for a in db.scalars(q).unique().all()]


@router.post("/alerts/{alert_id}/acknowledge", response_model=AlertOut)
async def acknowledge(
    alert_id: AlertId,
    body: AckIn | None = Body(default=None),
    user: User = Depends(require_role("operator")),
    db: Session = Depends(get_db),
):
    """Operators only. A viewer gets 403 and the refused attempt is written to the audit log."""
    def work() -> AlertOut:  # database work off the event loop
        return AlertOut.of(alert_service.acknowledge(db, alert_id, user, body.note if body else None))

    out = await run_in_threadpool(work)
    await state.hub.broadcast({"type": "alerts", "changed": [out.model_dump(mode="json")]})
    return out


@router.get("/alerts/{alert_id}/acknowledgements", dependencies=[Depends(current_user)])
def acknowledgements(alert_id: AlertId, db: Session = Depends(get_db)):
    rows = db.execute(
        select(AlertAcknowledgement, User.username)
        .join(User, User.id == AlertAcknowledgement.user_id)
        .where(AlertAcknowledgement.alert_id == alert_id)
    ).all()
    return [{"alert_id": a.alert_id, "user": name, "acknowledged_at": a.acknowledged_at, "note": a.note}
            for a, name in rows]


@router.get("/audit", dependencies=[Depends(require_role("operator"))])
def audit_log(limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.ts.desc()).limit(limit)).all()
    return [{"ts": r.ts, "username": r.username, "action": r.action, "target": r.target,
             "outcome": r.outcome, "details": r.details} for r in rows]
