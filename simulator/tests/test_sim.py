"""Simulator: reproducible values, realistic ranges, exact rates, and each fault."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sim import boat as boat_mod  # noqa: E402
from sim.boat import Boat  # noqa: E402
from sim.models import BatteryModel, GpsModel, MotionModel, build_models  # noqa: E402


def series(seed: int, n: int = 300):
    m = build_models(seed)
    return {sid: [model.sample(k) for k in range(n)] for sid, model in m.items()}


def make_boat(seed=42):
    b = Boat(seed, "http://unused/ingest", "t")
    b.t0 = 1_800_000_000.0
    return b


def test_same_seed_same_readings():
    assert series(42) == series(42)


def test_different_seed_different_readings():
    assert series(42)["motion"] != series(7)["motion"]


def test_gps_moves_and_stays_valid():
    g = GpsModel(42)
    fixes = [g.sample(k) for k in range(3600)]
    for f in fixes:
        assert -90 <= f["lat"] <= 90 and -180 <= f["lon"] <= 180
        assert 0 <= f["heading_deg"] < 360 and 0 <= f["speed_mps"] <= 50
    # moves: about 2.5 m/s for an hour is several km
    assert abs(fixes[-1]["lat"] - fixes[0]["lat"]) + abs(fixes[-1]["lon"] - fixes[0]["lon"]) > 0.01
    # noise: consecutive fixes always differ, so a frozen GPS is detectable
    assert all(a != b for a, b in zip(fixes, fixes[1:]))


def test_battery_drains_and_never_sits_still_for_a_minute():
    b = BatteryModel(42)
    vals = [b.sample(k) for k in range(3 * 24 * 3600)]  # three days at 1 Hz
    assert all(0 <= v["percent"] <= 100 for v in vals)
    assert vals[3600]["percent"] < vals[0]["percent"]  # drains
    longest, run = 1, 1
    for a, c in zip(vals, vals[1:]):
        run = run + 1 if a == c else 1
        longest = max(longest, run)
    # The console calls the battery frozen at 60 identical readings: normal data must stay well under.
    assert longest < 40, f"battery held one value for {longest} s"


def test_motion_always_jitters():
    m = MotionModel(42)
    s = [m.sample(k) for k in range(20 * 600)]
    assert all(a != b for a, b in zip(s, s[1:]))
    assert all(9 < v["az"] < 11 for v in s)


def test_rates_are_exact():
    b = make_boat()
    b.generate_due(b.t0 + 10.0)
    counts = {sid: sum(r["sensor"] == sid for r in b.outbox) for sid in b.models}
    assert counts == {"gps": 11, "battery": 11, "motion": 201}  # samples at t = 0 .. 10 s inclusive


def test_silent_stops_only_that_sensor_and_recovers():
    b = make_boat()
    b.apply_fault("silent", "start", "gps", None)
    b.generate_due(b.t0 + 5)
    assert not [r for r in b.outbox if r["sensor"] == "gps"]
    assert [r for r in b.outbox if r["sensor"] == "motion"]
    b.apply_fault("silent", "stop", "gps", None)
    b.outbox.clear()
    b.generate_due(b.t0 + 7)
    assert [r for r in b.outbox if r["sensor"] == "gps"]


def test_frozen_repeats_value_with_fresh_timestamps():
    b = make_boat()
    b.generate_due(b.t0 + 1)
    b.apply_fault("frozen", "start", "motion", None)
    b.outbox.clear()
    b.generate_due(b.t0 + 3)
    frozen = [r for r in b.outbox if r["sensor"] == "motion"]
    assert len(frozen) == 40
    assert len({str(r["value"]) for r in frozen}) == 1
    assert len({r["ts"] for r in frozen}) == 40
    others = [r["value"] for r in b.outbox if r["sensor"] == "gps"]
    assert len({str(v) for v in others}) == len(others)  # GPS unaffected
    b.apply_fault("frozen", "stop", "motion", None)
    b.outbox.clear()
    b.generate_due(b.t0 + 4)
    assert len({str(r["value"]) for r in b.outbox if r["sensor"] == "motion"}) > 1


def test_link_drop_buffers_with_original_timestamps():
    b = make_boat()
    b.generate_due(b.t0 + 1)
    b.outbox.clear()
    b.apply_fault("link_drop", "start", None, 10)
    b.generate_due(b.t0 + 6)
    assert b.outbox == []  # nothing is sent while the link is down
    held = list(b.backlog)
    assert len(held) == 5 + 5 + 100
    assert all(b.t0 + 1 < r["ts"] <= b.t0 + 6 for r in held)  # timestamps are when they were taken
    b.apply_fault("link_drop", "stop", None, None)
    assert not b.link_down and len(b.backlog) == len(held)  # backlog waits to be sent


def test_backlog_overflow_drops_oldest_and_counts(monkeypatch):
    monkeypatch.setattr(boat_mod, "BACKLOG_MAX", 10)
    b = make_boat()
    b._to_backlog([{"ts": i} for i in range(8)])
    b._to_backlog([{"ts": i} for i in range(8, 14)])
    assert [r["ts"] for r in b.backlog] == list(range(4, 14))
    assert b.stats["dropped_backlog"] == 4
    # A failed chunk going back to the front drops its own oldest part, never the newest data.
    b._to_backlog([{"ts": -2}, {"ts": -1}], front=True)
    assert [r["ts"] for r in b.backlog] == list(range(4, 14))
    assert b.stats["dropped_backlog"] == 6
