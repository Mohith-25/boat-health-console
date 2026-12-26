import time

from fastapi import APIRouter, Depends
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from .. import db as dbmod
from .. import state
from ..auth import current_user
from ..services import simulator_client

router = APIRouter(tags=["system"])


@router.get("/health")
def health():
    """Unauthenticated liveness probe for Docker."""
    return {"ok": True}


@router.get("/system", dependencies=[Depends(current_user)])
async def system():
    def ping() -> None:
        with dbmod.engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    try:
        await run_in_threadpool(ping)
        database = {"ok": True}
    except Exception as exc:  # report, don't crash the status page
        database = {"ok": False, "error": type(exc).__name__}
    sim = await simulator_client.get_status()
    return {
        "backend": {"ok": True, "uptime_s": round(time.time() - state.started_at, 1)},
        "database": database,
        "simulator": {"ok": sim is not None, **(sim or {})},
        "websocket_clients": state.hub.count,
        "server_time": time.time(),
    }
