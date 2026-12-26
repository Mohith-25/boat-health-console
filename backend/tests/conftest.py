import os
import sys
from pathlib import Path

# Configure before the app is imported: in-memory database, no background loops.
# Set TEST_DATABASE_URL to run the same suite against a real (throwaway!) PostgreSQL database.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ["BACKGROUND_TASKS"] = "false"
os.environ["JWT_SECRET"] = "test-secret-0123456789abcdef0123456789"
os.environ["INGEST_TOKEN"] = "test-ingest"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import math  # noqa: E402
import random  # noqa: E402

import pytest  # noqa: E402

from app.health.engine import HealthEngine, Reading  # noqa: E402


class FakeBoat:
    """Feeds the engine realistic readings on a fake clock, with optional faults."""

    def __init__(self, engine: HealthEngine, t0: float = 1_800_000_000.0, seed: int = 7):
        self.engine, self.t, self.rng = engine, t0, random.Random(seed)
        self.k = {"gps": 0, "battery": 0, "motion": 0}
        self.silent: set[str] = set()
        self.frozen: dict[str, dict] = {}
        self.link_down = False
        self.backlog: list[Reading] = []
        self.lat = 9.9

    def value(self, sid: str, k: int) -> dict:
        g = self.rng.gauss
        if sid == "gps":
            self.lat += 2e-5
            return {"lat": round(self.lat + g(0, 1e-5), 7), "lon": round(76.2 + g(0, 1e-5), 7),
                    "speed_mps": 2.5, "heading_deg": 315.0, "sats": 10}
        if sid == "battery":
            pct = round(87.0 - 0.008 * k, 1)
            return {"percent": pct, "voltage": round(21 + 4.2 * pct / 100, 2)}
        return {"ax": round(g(0, 0.05), 4), "ay": round(g(0, 0.05), 4),
                "az": round(9.81 + 0.4 * math.sin(k / 20) + g(0, 0.05), 4),
                "gx": round(g(0, 0.01), 4), "gy": round(g(0, 0.01), 4), "gz": round(g(0, 0.01), 4)}

    def run(self, seconds: float, step: float = 0.05, evaluate_every: float = 0.25):
        """Advance the clock; returns every condition key seen with the time it first appeared."""
        seen: dict = {}
        end = self.t + seconds
        next_eval = self.t
        hz = {"gps": 1.0, "battery": 1.0, "motion": 20.0}
        t0 = 1_800_000_000.0
        while self.t < end:
            self.t = round(self.t + step, 6)
            for sid, rate in hz.items():
                while t0 + self.k[sid] / rate <= self.t:
                    k = self.k[sid]
                    self.k[sid] += 1
                    v = self.value(sid, k)
                    if sid in self.silent:
                        continue
                    if sid in self.frozen:
                        v = dict(self.frozen[sid])
                    r = Reading(sid, k, t0 + k / rate, self.t + 0.01, v)
                    if self.link_down:
                        self.backlog.append(r)
                    else:
                        self.engine.ingest(r)
            if self.t >= next_eval:
                for c in self.engine.evaluate(self.t):
                    seen.setdefault(c.key, self.t)
                next_eval += evaluate_every
        return seen

    def flush_backlog(self):
        """Link restored: deliver the held readings now, all at once and late."""
        for r in self.backlog:
            self.engine.ingest(Reading(r.sensor_id, r.seq, r.sensor_ts, self.t, r.value))
        self.backlog.clear()


@pytest.fixture
def engine():
    return HealthEngine()


@pytest.fixture
def boat(engine):
    b = FakeBoat(engine)
    b.run(5)  # warm up so every sensor has reported
    return b


@pytest.fixture(autouse=True)
def _healthy_database_breaker():
    """Each test starts with the database circuit breaker closed."""
    from app import db as dbmod
    dbmod.health.ok()
    yield
    dbmod.health.ok()
