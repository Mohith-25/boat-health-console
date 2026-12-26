import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .. import state
from ..config import settings
from ..db import get_db
from ..schemas import IngestBatch, IngestResult
from ..services.ingest import ingest_batch

router = APIRouter(tags=["ingest"])


def _check_token(x_ingest_token: str | None = Header(default=None)):
    if x_ingest_token is None or not hmac.compare_digest(x_ingest_token, settings.ingest_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or wrong X-Ingest-Token header.")


@router.post("/ingest", response_model=IngestResult, dependencies=[Depends(_check_token)])
def ingest(batch: IngestBatch, db: Session = Depends(get_db)):
    """Where the boat (the simulator) sends readings. Not for dashboard users."""
    return ingest_batch(db, state.engine, batch)
