"""API, roles, audit log and input validation, against an in-memory database."""
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db as dbmod
from app import state
from app.health.engine import Condition, HealthEngine
from app.health.rules import RESOLVE_AFTER_S
from app.main import _evaluate_and_store, app
from app.models import Alert, AlertAcknowledgement, AuditLog, SensorReading, epoch
from app.services.alerts import reconcile

INGEST = {"X-Ingest-Token": "test-ingest"}
NOW = time.time()


@pytest.fixture
def client():
    dbmod.Base.metadata.drop_all(dbmod.engine)
    state.engine = HealthEngine()
    with TestClient(app) as c:
        yield c


def login(client, user):
    r = client.post("/auth/login", json={"username": user, "password": f"{user}123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def gps(seq, ts):
    return {"sensor": "gps", "seq": seq, "ts": ts,
            "value": {"lat": 9.9 + seq * 1e-5, "lon": 76.2, "speed_mps": 2.5, "heading_deg": 315, "sats": 10}}


def make_alert(client):
    """Feed GPS + motion, then let GPS go quiet so a real 'silent' alert opens."""
    now = time.time()
    readings = [gps(i, now - 10 + i) for i in range(5)]
    client.post("/ingest", json={"readings": readings}, headers=INGEST)
    motion = {"sensor": "motion", "seq": 1, "ts": now,
              "value": {"ax": 0.1, "ay": 0.0, "az": 9.8, "gx": 0, "gy": 0, "gz": 0}}
    client.post("/ingest", json={"readings": [motion]}, headers=INGEST)
    # GPS last arrived "now" too, so evaluate from 4 s ahead with motion as the live sensor.
    state.engine._tracks["gps"].last_received = now - 4
    changed = _evaluate_and_store(now)
    alert = next(a for a in changed if a["type"] == "silent")
    return alert["id"]


def test_requires_login(client):
    r = client.get("/sensors")
    assert r.status_code == 401
    assert "POST /auth/login" in r.json()["detail"]


def test_wrong_password(client):
    r = client.post("/auth/login", json={"username": "operator", "password": "nope"})
    assert r.status_code == 401
    assert r.json()["detail"] == "Wrong username or password."


def test_ingest_stores_both_timestamps(client):
    ts = time.time() - 0.2
    r = client.post("/ingest", json={"readings": [gps(1, ts)]}, headers=INGEST)
    assert r.status_code == 200 and r.json()["became_latest"] == 1
    with dbmod.session_scope() as s:
        row = s.scalar(select(SensorReading))
        assert abs(epoch(row.sensor_ts) - ts) < 0.01
        assert epoch(row.received_ts) >= epoch(row.sensor_ts)
    body = client.get("/sensors", headers=login(client, "viewer")).json()
    g = next(s for s in body["sensors"] if s["id"] == "gps")
    assert g["state"] == "live" and g["age_s"] is not None


def test_replayed_readings_are_not_duplicated(client):
    batch = {"readings": [gps(1, time.time()), gps(2, time.time() + 0.001)]}
    client.post("/ingest", json=batch, headers=INGEST)
    client.post("/ingest", json=batch, headers=INGEST)
    with dbmod.session_scope() as s:
        assert len(s.scalars(select(SensorReading)).all()) == 2


@pytest.mark.parametrize("bad, fragment", [
    ({"readings": []}, "readings"),
    ({"readings": [{"sensor": "sonar", "seq": 1, "ts": NOW, "value": {}}]}, "sensor"),
    ({"readings": [{"sensor": "gps", "seq": 1, "ts": NOW,
                    "value": {"lat": 123, "lon": 0, "speed_mps": 0, "heading_deg": 0, "sats": 1}}]}, "lat"),
    ({"readings": [{"sensor": "battery", "seq": 1, "ts": NOW, "value": {"percent": 50}}]}, "voltage"),
    ({"readings": [{"sensor": "gps", "seq": 1, "ts": 12, "value": {}}]}, "ts"),
    ({"readings": [{"sensor": "battery", "seq": 1, "ts": NOW + 3600,
                    "value": {"percent": 50, "voltage": 23}}]}, "in the future"),
    ({"readings": [{"sensor": "motion", "seq": 1, "ts": NOW,
                    "value": {"ax": 1e9, "ay": 0, "az": 9.8, "gx": 0, "gy": 0, "gz": 0}}]}, "physical range"),
    ({"readings": [{"sensor": "gps", "seq": -1, "ts": NOW,
                    "value": {"lat": 1, "lon": 1, "speed_mps": 0, "heading_deg": 0, "sats": 1}}]}, "seq"),
    ({"readings": [{"sensor": "gps", "seq": 1, "ts": NOW}]}, "value"),
    ({"not_readings": []}, "readings"),
])
def test_invalid_readings_get_clear_messages(client, bad, fragment):
    r = client.post("/ingest", json=bad, headers=INGEST)
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Invalid input.")
    assert fragment in r.text


def test_ingest_needs_token(client):
    r = client.post("/ingest", json={"readings": [gps(1, time.time())]})
    assert r.status_code == 401


def test_viewer_cannot_acknowledge_and_is_audited(client):
    alert_id = make_alert(client)
    viewer = login(client, "viewer")
    r = client.post(f"/alerts/{alert_id}/acknowledge", headers=viewer)
    assert r.status_code == 403
    assert "viewer" in r.json()["detail"] and "operator" in r.json()["detail"]
    alerts = client.get("/alerts", headers=viewer).json()
    assert next(a for a in alerts if a["id"] == alert_id)["acknowledged_at"] is None
    with dbmod.session_scope() as s:
        denied = s.scalars(select(AuditLog).where(AuditLog.outcome == "denied")).all()
        assert any(d.username == "viewer" and str(alert_id) in d.target for d in denied)


def test_forged_role_in_token_is_rejected(client):
    import jwt
    forged = jwt.encode({"sub": "1", "role": "operator", "exp": time.time() + 60}, "wrong-key-0123456789abcdef0123456789", algorithm="HS256")
    r = client.post("/alerts/1/acknowledge", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


def test_operator_acknowledges_once_and_it_is_logged(client):
    alert_id = make_alert(client)
    op = login(client, "operator")
    r = client.post(f"/alerts/{alert_id}/acknowledge", json={"note": "checking"}, headers=op)
    assert r.status_code == 200
    assert r.json()["acknowledged_by"] == "operator"
    again = client.post(f"/alerts/{alert_id}/acknowledge", headers=op)
    assert again.status_code == 409
    with dbmod.session_scope() as s:
        acks = s.scalars(select(AlertAcknowledgement)).all()
        assert len(acks) == 1 and acks[0].note == "checking"
    history = client.get(f"/alerts/{alert_id}/acknowledgements", headers=op).json()
    assert history[0]["user"] == "operator"


def test_acknowledge_unknown_alert(client):
    r = client.post("/alerts/9999/acknowledge", headers=login(client, "operator"))
    assert r.status_code == 404


def test_alert_resolves_and_is_not_duplicated(client):
    alert_id = make_alert(client)
    now = time.time()
    # Still silent on the next ticks: same alert, no new one.
    assert _evaluate_and_store(now + 0.25) == []
    # GPS comes back. The alert stays open for RESOLVE_AFTER_S (anti-flap) ...
    client.post("/ingest", json={"readings": [gps(10, time.time())]}, headers=INGEST)
    assert _evaluate_and_store(time.time()) == []
    # ... and resolves once the condition has been clear that long.
    with dbmod.session_scope() as s:
        changed = reconcile(s, [], datetime.fromtimestamp(now + 0.25 + RESOLVE_AFTER_S + 0.01, tz=timezone.utc))
        assert (alert_id, "resolved") in [(a.id, a.status) for a in changed]


def test_flapping_condition_reuses_one_alert(client):
    """A condition that clears and returns within RESOLVE_AFTER_S must not open a second alert."""
    cond = Condition("frozen", "motion", "critical", "frozen", {})
    t0 = time.time()
    at = lambda dt: datetime.fromtimestamp(t0 + dt, tz=timezone.utc)  # noqa: E731
    with dbmod.session_scope() as s:
        assert len(reconcile(s, [cond], at(0))) == 1          # opens
        for k in range(1, 20):                                 # flickers every 0.25 s for 5 s
            assert reconcile(s, [cond] if k % 2 else [], at(k * 0.25)) == []
        assert reconcile(s, [], at(5.0)) == []                 # clear 0.25 s: still open
        resolved = reconcile(s, [], at(4.75 + RESOLVE_AFTER_S))
        assert [a.status for a in resolved] == ["resolved"]
        assert len(s.scalars(select(Alert)).all()) == 1


def test_database_allows_only_one_open_alert_per_fault(client):
    from sqlalchemy.exc import IntegrityError
    with dbmod.session_scope() as s:
        s.add(Alert(type="link_lost", sensor_id=None, severity="critical", status="open", message="a", details={}))
    with pytest.raises(IntegrityError):
        with dbmod.session_scope() as s:
            s.add(Alert(type="link_lost", sensor_id=None, severity="critical", status="open", message="b", details={}))


def test_viewer_cannot_trigger_faults(client):
    r = client.post("/simulator/faults", json={"fault": "silent", "sensor": "gps"},
                    headers=login(client, "viewer"))
    assert r.status_code == 403


def test_fault_request_validation(client):
    op = login(client, "operator")
    r = client.post("/simulator/faults", json={"fault": "frozen"}, headers=op)
    assert r.status_code == 422 and "needs a sensor" in r.json()["detail"]
    r = client.post("/simulator/faults", json={"fault": "explode", "sensor": "gps"}, headers=op)
    assert r.status_code == 422


def test_live_websocket_requires_token(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/live") as ws:
            ws.receive_json()
    token = login(client, "viewer")["Authorization"].split()[1]
    with client.websocket_connect(f"/live?token={token}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and len(hello["sensors"]) == 3
