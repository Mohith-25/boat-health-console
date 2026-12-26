from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..auth import current_user, require_role
from ..db import get_db
from ..models import FaultEvent, User, utcnow
from ..schemas import FaultIn
from ..services import audit, simulator_client

router = APIRouter(prefix="/simulator", tags=["simulator"])


@router.post("/faults")
async def faults(body: FaultIn, user: User = Depends(require_role("operator")),
                 db: Session = Depends(get_db)):
    """Start or stop a fault in the simulator. Operators only, because it changes what the boat sends."""
    requested_at = utcnow()  # taken before the call, so measured delays include the hop to the boat
    result = await simulator_client.send_fault(body.model_dump(exclude_none=True))

    def store() -> FaultEvent:
        event = FaultEvent(fault=body.fault, sensor_id=body.sensor, action=body.action,
                           requested_by=user.username, requested_at=requested_at)
        db.add(event)
        audit.record(db, user, f"fault_{body.action}", body.fault, "allowed", body.model_dump(exclude_none=True))
        db.commit()
        return event

    event = await run_in_threadpool(store)
    return {"fault_event_id": event.id, "requested_at": event.requested_at, "simulator": result}


@router.get("/status", dependencies=[Depends(current_user)])
async def sim_status():
    status = await simulator_client.get_status()
    return status or {"reachable": False, "message": "Simulator is not reachable."}
