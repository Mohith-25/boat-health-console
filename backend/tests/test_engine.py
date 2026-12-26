"""Detection rules, driven by a fake clock so each test is fast and exact."""
from app.health.engine import FROZEN, LIVE, NO_LINK, SILENT, STALE, WAITING, Reading


def states(engine, now):
    return {s["id"]: s["state"] for s in engine.snapshot(now)["sensors"]}


def test_waiting_before_any_data(engine):
    assert set(states(engine, 1_800_000_000.0).values()) == {WAITING}
    assert engine.evaluate(1_800_000_000.0) == []


def test_normal_run_has_no_conditions_for_ten_minutes(boat):
    seen = boat.run(600)
    assert seen == {}, f"false alerts in a normal run: {seen}"
    assert set(states(boat.engine, boat.t).values()) == {LIVE}


def test_steady_battery_is_not_frozen(boat):
    # The battery value only steps every ~12 s; 40 s of normal drain must stay LIVE.
    seen = boat.run(40)
    assert ("frozen", "battery") not in seen
    assert states(boat.engine, boat.t)["battery"] == LIVE


def test_silent_sensor_detected_per_sensor(boat):
    for sid, limit in (("gps", 3.0), ("battery", 3.0), ("motion", 1.0)):
        start = boat.t
        boat.silent.add(sid)
        seen = boat.run(limit + 3)
        assert ("silent", sid) in seen, f"{sid} silence not detected"
        delay = seen[("silent", sid)] - start
        assert limit <= delay <= limit + 2.0, f"{sid} took {delay:.2f}s"
        assert ("link_lost", None) not in seen
        assert states(boat.engine, boat.t)[sid] == SILENT
        # Only the silent sensor is flagged, the others stay live.
        assert all(k == ("silent", sid) for k in seen)
        boat.silent.discard(sid)
        boat.run(2)
        assert states(boat.engine, boat.t)[sid] == LIVE, f"{sid} did not recover"


def test_frozen_motion_detected_fast(boat):
    start = boat.t
    boat.frozen["motion"] = boat.value("motion", 0)
    seen = boat.run(3)
    assert ("frozen", "motion") in seen
    assert seen[("frozen", "motion")] - start < 1.0
    assert states(boat.engine, boat.t)["motion"] == FROZEN
    boat.frozen.clear()
    boat.run(1)
    assert states(boat.engine, boat.t)["motion"] == LIVE


def test_frozen_gps_and_battery_use_their_own_limits(boat):
    boat.frozen["gps"] = boat.value("gps", 0)
    seen = boat.run(8)
    assert ("frozen", "gps") in seen
    boat.frozen.clear()

    start = boat.t
    boat.frozen["battery"] = {"percent": 80.0, "voltage": 24.36}
    seen = boat.run(50)
    assert ("frozen", "battery") not in seen, "battery flagged before its 60 s limit"
    seen = boat.run(15)
    assert ("frozen", "battery") in seen
    assert 60 <= seen[("frozen", "battery")] - start <= 63


def test_link_drop_is_one_link_alert_not_three_silent(boat):
    boat.link_down = True
    seen = boat.run(6)
    assert ("link_lost", None) in seen
    assert not any(k[0] == "silent" for k in seen), seen
    assert set(states(boat.engine, boat.t).values()) == {NO_LINK}


def test_backlog_burst_is_flagged_and_never_overwrites_live(boat):
    boat.link_down = True
    boat.run(10)
    boat.link_down = False
    boat.run(1.5)  # live readings from every sensor resume first ...
    live_latest = {s["id"]: s["sensor_ts"] for s in boat.engine.snapshot(boat.t)["sensors"]}
    boat.flush_backlog()  # ... then ten seconds of old readings arrive at once
    conds = {c.key for c in boat.engine.evaluate(boat.t)}
    assert ("stale_burst", None) in conds
    after = {s["id"]: s["sensor_ts"] for s in boat.engine.snapshot(boat.t)["sensors"]}
    assert after == live_latest, "backlog replaced a newer live value"
    assert ("link_lost", None) not in conds
    # The burst alert clears once no more late readings arrive.
    boat.run(6)
    assert ("stale_burst", None) not in {c.key for c in boat.engine.evaluate(boat.t)}


def test_backlog_without_live_data_shows_stale_not_live(engine):
    # Only old readings arrive (taken 30 s ago): the value updates but must not read LIVE.
    now = 1_800_000_100.0
    for i in range(20):
        engine.ingest(Reading("motion", i, now - 30 + i * 0.05, now, {"ax": i, "ay": 0, "az": 9.8,
                                                                     "gx": 0, "gy": 0, "gz": 0}))
    assert states(engine, now)["motion"] == STALE
    assert ("stale_burst", None) in {c.key for c in engine.evaluate(now)}


def test_duplicates_are_ignored(engine):
    r = Reading("gps", 1, 1_800_000_000.0, 1_800_000_000.1,
                {"lat": 1, "lon": 2, "speed_mps": 0, "heading_deg": 0, "sats": 9})
    assert engine.ingest(r).became_latest
    assert engine.ingest(r).duplicate


def test_link_return_does_not_flag_slow_sensors_as_silent(boat):
    # The first batch after an outage may hold only IMU samples; GPS and battery follow.
    boat.link_down = True
    boat.run(10)
    boat.engine.ingest(Reading("motion", 99_999, boat.t, boat.t + 0.01, {"ax": 1.0}))
    now = boat.t + 0.02
    assert [c for c in boat.engine.evaluate(now) if c.type == "silent"] == []
    assert states(boat.engine, now)["gps"] == STALE  # still not shown as live


def test_sensor_that_dies_during_an_outage_is_still_found_silent(boat):
    boat.link_down = True
    boat.run(10)
    boat.silent.add("gps")
    boat.link_down = False
    start = boat.t
    seen = boat.run(6)
    assert 3.0 <= seen[("silent", "gps")] - start <= 4.0
    assert ("silent", "battery") not in seen


def test_restart_during_an_outage_still_raises_link_lost(engine):
    t0 = 1_800_000_000.0
    engine.restore_latest(Reading("gps", 1, t0 - 60, t0 - 60, {"lat": 1.0}))
    engine.start(t0)
    assert engine.evaluate(t0 + 19) == []  # the boat gets time to make contact
    assert [c.key for c in engine.evaluate(t0 + 21)] == [("link_lost", None)]
    snap = engine.snapshot(t0 + 21)
    assert snap["link"]["state"] == "lost"
    assert set(states(engine, t0 + 21).values()) == {NO_LINK}
    engine.ingest(Reading("motion", 1, t0 + 22, t0 + 22.01, {"ax": 1.0}))
    assert engine.evaluate(t0 + 22.1) == []
