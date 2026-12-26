"""FastAPI app: routes, the /live WebSocket and the background loops."""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DataError, OperationalError
from starlette.concurrency import run_in_threadpool

from . import db as dbmod
from . import state
from .auth import decode_token
from .config import settings
from .health.engine import Reading
from .models import Alert, SensorReading, epoch
from .routes import alerts, auth, ingest, sensors, simulator, system
from .schemas import AlertOut
from .seed import init_db
from .services import simulator_client
from .services.alerts import reconcile

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def _restore_latest() -> None:
    """After a restart, show the last stored value of each sensor (it will read as stale)."""
    with dbmod.session_scope() as s:
        for sid in state.engine.rules:
            newest = s.scalar(select(func.max(SensorReading.sensor_ts)).where(SensorReading.sensor_id == sid))
            if newest is None:
                continue
            r = s.scalar(select(SensorReading).where(SensorReading.sensor_id == sid,
                                                     SensorReading.sensor_ts == newest))
            state.engine.restore_latest(Reading(sid, r.seq, epoch(r.sensor_ts),
                                                epoch(r.received_ts), r.value))
        # Alerts left open by a previous run describe a state we can no longer vouch for.
        for a in s.scalars(select(Alert).where(Alert.status == "open")):
            a.status, a.resolved_at = "resolved", datetime.now(timezone.utc)
            a.details = {**(a.details or {}), "resolved_reason": "backend restarted"}


def _evaluate_and_store(now: float) -> list[dict]:
    conditions = state.engine.evaluate(now)
    with dbmod.session_scope() as s:
        changed = reconcile(s, conditions, datetime.fromtimestamp(now, tz=timezone.utc))
        return [AlertOut.of(a).model_dump(mode="json") for a in changed]


async def alert_loop() -> None:
    """Evaluate the rules and store alert changes. Needs the database."""
    while True:
        now = time.time()
        if not dbmod.health.down:
            try:
                changed = await run_in_threadpool(_evaluate_and_store, now)
                if not dbmod.health.healthy:
                    log.warning("database is back; alerts are being stored again")
                dbmod.health.ok()
                if changed:
                    for a in changed:
                        log.info("alert %s: %s %s - %s", a["status"], a["type"], a["sensor_id"] or "link", a["message"])
                    await state.hub.broadcast({"type": "alerts", "changed": changed})
            except Exception:
                if dbmod.health.healthy:
                    log.exception("could not store alerts; sensor states keep streaming")
                dbmod.health.failed()
        await asyncio.sleep(max(0.0, settings.evaluate_interval_s - (time.time() - now)))


async def tick_loop() -> None:
    """Stream sensor states to dashboards. Runs from memory, so it never waits on the database."""
    while True:
        now = time.time()
        try:
            await state.hub.broadcast({"type": "tick", **state.engine.snapshot(now),
                                       "db_ok": dbmod.health.healthy,
                                       "points": state.engine.drain_points()})
        except Exception:
            log.exception("tick broadcast failed")
        await asyncio.sleep(max(0.0, settings.evaluate_interval_s - (time.time() - now)))


def _prune() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.retention_hours)
    with dbmod.session_scope() as s:
        return s.execute(delete(SensorReading).where(SensorReading.received_ts < cutoff)).rowcount


async def retention_loop() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            removed = await run_in_threadpool(_prune)
            if removed:
                log.info("retention: removed %d readings older than %sh", removed, settings.retention_hours)
        except Exception:
            log.exception("retention failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(init_db)
    await run_in_threadpool(_restore_latest)
    state.engine.start(time.time())
    tasks = []
    if settings.background_tasks:
        tasks = [asyncio.create_task(alert_loop()), asyncio.create_task(tick_loop()),
                 asyncio.create_task(retention_loop())]
    yield
    for t in tasks:
        t.cancel()
    await simulator_client.close()


app = FastAPI(title="Boat Health Console API", version="1.0", lifespan=lifespan)
for r in (auth.router, sensors.router, alerts.router, simulator.router, ingest.router, system.router):
    app.include_router(r)


@app.exception_handler(OperationalError)
async def database_down(request: Request, exc: OperationalError):
    dbmod.health.failed()
    log.error("database error on %s %s: %s", request.method, request.url.path, type(exc.orig).__name__)
    return JSONResponse(status_code=503, content={"detail": "Database unavailable. Try again shortly."})


@app.exception_handler(DataError)
async def value_not_storable(request: Request, exc: DataError):
    """Safety net: a value passed validation but PostgreSQL cannot store it. That is bad input, not a crash."""
    log.warning("unstorable value on %s %s: %s", request.method, request.url.path, type(exc.orig).__name__)
    return JSONResponse(status_code=422, content={
        "detail": "Invalid input. A value is out of range or contains characters that cannot be stored."})


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error. It has been logged."})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """Turn pydantic's error list into one readable message plus the details."""
    problems = []
    for e in exc.errors():
        where = ".".join(str(p) for p in e["loc"] if p != "body")
        problems.append(f"{where}: {e['msg']}" if where else e["msg"])
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": "Invalid input. " + "; ".join(problems[:5]),
                 "errors": [{"field": ".".join(str(p) for p in e["loc"]), "problem": e["msg"]}
                            for e in exc.errors()]},
    )


@app.websocket("/live")
async def live(ws: WebSocket):
    """Stream of updates.

    Authenticate by sending {"type": "auth", "token": "<access token>"} as the first
    message (the dashboard does this, so tokens never appear in URLs or access logs).
    ?token=<access token> also works, for quick testing with command-line clients.
    """
    await ws.accept()  # accept first, so a refusal reaches the client as close code 4401
    try:
        token = ws.query_params.get("token")
        if not token:
            first = await asyncio.wait_for(ws.receive_json(), timeout=5.0)
            token = first.get("token") if isinstance(first, dict) and first.get("type") == "auth" else None
        claims = decode_token(token) if token else None
    except Exception:
        claims = None
    if not claims:
        await ws.close(code=4401, reason="Log in first: send {\"type\":\"auth\",\"token\":...}")
        return

    client = state.hub.add(ws)
    client.queue.put_nowait(json.dumps({"type": "hello", **state.engine.snapshot(time.time())}))
    sender = asyncio.create_task(state.hub.sender(client))  # ends if the socket breaks or we drop it
    reader = asyncio.create_task(_ignore_incoming(ws))  # ends when the client disconnects
    expiry = asyncio.create_task(asyncio.sleep(max(0.0, claims["exp"] - time.time())))
    try:
        done, pending = await asyncio.wait({sender, reader, expiry}, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        if expiry in done:
            await ws.close(code=4401, reason="Session expired")
    except Exception:
        pass
    finally:
        state.hub.remove(ws)


async def _ignore_incoming(ws: WebSocket) -> None:
    """Read (and ignore) client messages until the client goes away."""
    try:
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        return
