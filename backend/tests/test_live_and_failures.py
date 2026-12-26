"""WebSocket lifecycle, token edge cases, database failure and out-of-order data via the API."""
import asyncio
import time

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from starlette.websockets import WebSocketDisconnect

from app import db as dbmod
from app import state
from app.config import settings
from app.health.engine import HealthEngine
from app.live import QUEUE_SIZE, LiveHub
from app.main import app

INGEST = {"X-Ingest-Token": "test-ingest"}


@pytest.fixture
def client():
    dbmod.Base.metadata.drop_all(dbmod.engine)
    state.engine = HealthEngine()
    with TestClient(app) as c:
        yield c


def token_for(client, user="viewer"):
    return client.post("/auth/login", json={"username": user, "password": f"{user}123"}).json()["access_token"]


def forge(**claims):
    now = int(time.time())
    payload = {"sub": "1", "iat": now, "exp": now + 60, **claims}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


# ---------------------------------------------------------------- WebSocket
def test_ws_auth_by_first_message(client):
    with client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": token_for(client)})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and {s["id"] for s in hello["sensors"]} == {"gps", "battery", "motion"}


def test_ws_bad_token_gets_close_code_4401(client):
    with client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": "not-a-token"})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


def test_ws_wrong_first_message_is_refused(client):
    with client.websocket_connect("/live") as ws:
        ws.send_json({"hello": "there"})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


def test_ws_closes_when_token_expires(client):
    with client.websocket_connect(f"/live?token={forge(exp=int(time.time()) + 1)}") as ws:
        assert ws.receive_json()["type"] == "hello"
        with pytest.raises(WebSocketDisconnect) as e:
            while True:  # no ticks in tests; the next event is the expiry close
                ws.receive_json()
        assert e.value.code == 4401


def test_ws_client_is_removed_on_disconnect(client):
    with client.websocket_connect(f"/live?token={token_for(client)}") as ws:
        ws.receive_json()
        assert state.hub.count == 1
    deadline = time.time() + 2
    while state.hub.count and time.time() < deadline:
        time.sleep(0.02)
    assert state.hub.count == 0


def test_hub_drops_a_slow_client_without_blocking():
    class StuckSocket:
        closed = None

        async def send_text(self, text):
            await asyncio.sleep(3600)

        async def close(self, code, reason):
            self.closed = code

    async def scenario():
        hub = LiveHub()
        ws = StuckSocket()
        client = hub.add(ws)
        sender = asyncio.create_task(hub.sender(client))
        t0 = time.perf_counter()
        for i in range(QUEUE_SIZE + 5):
            await hub.broadcast({"type": "tick", "i": i})
        elapsed = time.perf_counter() - t0
        await asyncio.sleep(0.05)
        sender.cancel()
        return hub.count, ws.closed, elapsed

    count, closed, elapsed = asyncio.run(scenario())
    assert count == 0 and closed == 1013
    assert elapsed < 0.5, "broadcast waited on a stuck socket"


# ------------------------------------------------------------------- tokens
def test_expired_token_is_refused(client):
    r = client.get("/sensors", headers={"Authorization": f"Bearer {forge(exp=int(time.time()) - 5)}"})
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_token_without_subject_is_refused(client):
    now = int(time.time())
    t = jwt.encode({"iat": now, "exp": now + 60, "role": "operator"}, settings.jwt_secret, algorithm="HS256")
    assert client.get("/sensors", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_role_comes_from_database_not_token(client):
    # A correctly signed token for the viewer (id 1) that claims to be an operator.
    token_for(client)
    t = forge(sub="1", role="operator")
    r = client.post("/simulator/faults", json={"fault": "silent", "sensor": "gps"},
                    headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 403


def test_sql_injection_in_login_is_just_a_wrong_password(client):
    r = client.post("/auth/login", json={"username": "operator' OR '1'='1", "password": "x' OR '1'='1"})
    assert r.status_code == 401


# --------------------------------------------------------- database failure
def test_database_down_gives_503_not_a_crash(client, monkeypatch):
    t = token_for(client)

    def broken():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(dbmod, "SessionLocal", broken)
    r = client.get("/alerts", headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 503
    assert r.json() == {"detail": "Database unavailable. Try again shortly."}


# ------------------------------------------------------------ out of order
def test_old_reading_via_api_is_history_not_latest(client):
    now = time.time()
    value = lambda pct: {"percent": pct, "voltage": 24.0}  # noqa: E731
    client.post("/ingest", headers=INGEST, json={"readings": [{"sensor": "battery", "seq": 2, "ts": now, "value": value(80.0)}]})
    r = client.post("/ingest", headers=INGEST, json={"readings": [{"sensor": "battery", "seq": 1, "ts": now - 30, "value": value(81.0)}]})
    assert r.json() == {"accepted": 1, "became_latest": 0, "late": 1, "duplicates": 0}
    headers = {"Authorization": f"Bearer {token_for(client)}"}
    bat = next(s for s in client.get("/sensors", headers=headers).json()["sensors"] if s["id"] == "battery")
    assert bat["value"]["percent"] == 80.0 and bat["out_of_order_total"] == 1
    hist = client.get("/sensors/battery/history?seconds=60", headers=headers).json()["readings"]
    assert [(h["value"]["percent"], h["is_late"]) for h in hist] == [(81.0, True), (80.0, False)]


def test_unknown_sensor_history_is_404(client):
    r = client.get("/sensors/sonar/history", headers={"Authorization": f"Bearer {token_for(client)}"})
    assert r.status_code == 404 and "Known sensors" in r.json()["detail"]


def test_ingest_fails_fast_while_database_is_down_but_live_view_updates(client):
    dbmod.health.failed()  # as if the last insert hit a dead database
    t0 = time.perf_counter()
    r = client.post("/ingest", headers=INGEST, json={"readings": [
        {"sensor": "battery", "seq": 1, "ts": time.time(), "value": {"percent": 70.0, "voltage": 24.0}}]})
    assert r.status_code == 503 and time.perf_counter() - t0 < 0.5
    # The engine still took the reading, so the screen shows it as live; the boat will resend it.
    bat = state.engine.snapshot(time.time())["sensors"][1]
    assert bat["id"] == "battery" and bat["state"] == "live" and bat["value"]["percent"] == 70.0


def test_values_postgres_cannot_store_are_422_not_500(client):
    op = {"Authorization": f"Bearer {token_for(client, 'operator')}"}
    motion = dict(ax=1, ay=1, az=9, gx=0, gy=0, gz=0)
    replies = [
        client.post("/alerts/99999999999999999999/acknowledge", headers=op),
        client.get("/alerts/99999999999999999999/acknowledgements", headers=op),
        client.post("/alerts/1/acknowledge", headers=op, json={"note": "a\x00b"}),
        client.post("/auth/login", json={"username": "a\x00b", "password": "x"}),
        client.post("/ingest", headers=INGEST, json={"readings": [
            {"sensor": "motion", "seq": 10**30, "ts": time.time(), "value": motion}]}),
    ]
    for r in replies:
        assert r.status_code == 422, r.text
        assert r.json()["detail"].startswith("Invalid input.")
