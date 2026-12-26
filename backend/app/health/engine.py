"""The health engine: decides, for each sensor, whether its number can be trusted.

It is pure Python with no database or network, and every method takes the
current time as an argument, so the tests can drive it with a fake clock.

Two rules keep old data from ever looking live:
  1. A reading only becomes the sensor's "latest" if its sensor timestamp is
     newer than the current latest. Backlog that arrives after newer live
     readings is history only.
  2. A sensor is LIVE only while its latest reading is young by the boat
     clock (now - sensor_ts), not merely recently received.
"""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

from .rules import (
    FIRST_CONTACT_GRACE_S,
    LINK_LOST_AFTER_S,
    RULES,
    SILENT_EVIDENCE_MARGIN_S,
    STALE_BURST_MIN,
    STALE_LAG_S,
    STALE_WINDOW_S,
    SensorRule,
)

# Display states, in priority order (first match wins).
NO_LINK, SILENT, FROZEN, STALE, LIVE, WAITING = (
    "no_link", "silent", "frozen", "stale", "live", "waiting",
)


@dataclass
class Reading:
    sensor_id: str
    seq: int
    sensor_ts: float  # epoch seconds, boat clock
    received_ts: float  # epoch seconds, shore clock
    value: dict

    @property
    def lag_s(self) -> float:
        return self.received_ts - self.sensor_ts


@dataclass
class IngestOutcome:
    became_latest: bool  # advanced the sensor's latest value
    late: bool  # arrived more than STALE_LAG_S after it was taken
    duplicate: bool


@dataclass
class Condition:
    """An active problem. Its key decides alert identity (one open alert per key)."""

    type: str  # silent | frozen | stale_burst | link_lost
    sensor_id: str | None
    severity: str
    message: str
    details: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str | None]:
        return (self.type, self.sensor_id)


@dataclass
class _Track:
    rule: SensorRule
    latest: Reading | None = None
    last_received: float | None = None  # shore time of the last arrival, late or not
    run_value: dict | None = None  # value of the current run of identical readings
    run_start_ts: float | None = None  # sensor_ts of the first reading in the run
    run_count: int = 0
    arrivals: deque = field(default_factory=lambda: deque(maxlen=200))  # shore times
    pending_points: list = field(default_factory=list)  # new latest readings to stream
    late_total: int = 0
    out_of_order_total: int = 0
    duplicate_total: int = 0


class HealthEngine:
    def __init__(self, rules: dict[str, SensorRule] | None = None):
        self.rules = rules or RULES
        self._tracks = {sid: _Track(rule) for sid, rule in self.rules.items()}
        # (shore time, sensor_id, lag_s). Capped: a huge backlog only needs "many".
        self._late_arrivals: deque = deque(maxlen=10_000)
        self._first_arrival: float | None = None
        self._started_at: float | None = None  # shore time monitoring began; set by start()
        self._link_restored_at: float | None = None  # shore time data resumed after an outage
        self._lock = threading.Lock()

    def start(self, now: float) -> None:
        """Begin monitoring. From here on, a boat that never makes contact counts as a lost link."""
        with self._lock:
            self._started_at = now

    # ------------------------------------------------------------------ input
    def ingest(self, r: Reading) -> IngestOutcome:
        if r.sensor_id not in self._tracks:
            raise KeyError(f"unknown sensor '{r.sensor_id}'")
        with self._lock:
            t = self._tracks[r.sensor_id]
            if self._first_arrival is None:
                self._first_arrival = r.received_ts
            last_any = self._last_any()
            if last_any is not None and r.received_ts - last_any > LINK_LOST_AFTER_S:
                self._link_restored_at = r.received_ts
            t.last_received = r.received_ts

            late = r.lag_s > STALE_LAG_S
            if not late:
                t.arrivals.append(r.received_ts)  # observed rate counts on-time readings only
            if late:
                t.late_total += 1
                self._late_arrivals.append((r.received_ts, r.sensor_id, r.lag_s))

            if t.latest is not None and r.sensor_ts == t.latest.sensor_ts:
                t.duplicate_total += 1
                return IngestOutcome(False, late, True)
            if t.latest is not None and r.sensor_ts < t.latest.sensor_ts:
                # Older than what we already show: store as history, never as latest.
                t.out_of_order_total += 1
                return IngestOutcome(False, late, False)

            t.latest = r
            if t.run_value is not None and r.value == t.run_value:
                t.run_count += 1
            else:
                t.run_value, t.run_start_ts, t.run_count = r.value, r.sensor_ts, 1
            t.pending_points.append(r)
            return IngestOutcome(True, late, False)

    # ------------------------------------------------------------- evaluation
    def _link_lost(self, now: float) -> bool:
        last_any = self._last_any()
        if last_any is None:  # no contact yet since this backend started
            return self._started_at is not None and now - self._started_at > FIRST_CONTACT_GRACE_S
        return now - last_any > LINK_LOST_AFTER_S

    def _no_data_for(self, now: float) -> float:
        """Seconds since the last arrival from any sensor, or since start if there was none."""
        last_any = self._last_any()
        return now - (last_any if last_any is not None else self._started_at)

    def _last_any(self) -> float | None:
        times = [t.last_received for t in self._tracks.values() if t.last_received is not None]
        return max(times) if times else None

    def _is_silent(self, sid: str, now: float) -> bool:
        t = self._tracks[sid]
        if self._first_arrival is None:
            return False  # nothing has ever arrived: we are still waiting, not alarmed
        own_last = t.last_received if t.last_received is not None else self._first_arrival
        if self._link_restored_at is not None:
            # An outage is not this sensor's silence. When the link returns, the 20 Hz IMU arrives
            # before the 1 Hz sensors, so each sensor gets its full limit again from that moment.
            own_last = max(own_last, self._link_restored_at)
        if now - own_last <= t.rule.silent_after_s:
            return False
        # Proof the link works: another sensor delivered something after this one went quiet.
        return any(
            o.last_received is not None and o.last_received > own_last + SILENT_EVIDENCE_MARGIN_S
            for osid, o in self._tracks.items()
            if osid != sid
        )

    def _frozen_for(self, t: _Track) -> float | None:
        if t.latest is None or t.run_start_ts is None:
            return None
        span = t.latest.sensor_ts - t.run_start_ts
        if t.run_count >= t.rule.frozen_min_count and span >= t.rule.frozen_min_s:
            return span
        return None

    def _recent_late(self, now: float) -> list[tuple[float, str, float]]:
        while self._late_arrivals and now - self._late_arrivals[0][0] > STALE_WINDOW_S:
            self._late_arrivals.popleft()
        return list(self._late_arrivals)

    def sensor_state(self, sid: str, now: float) -> tuple[str, str]:
        """Return (state, human reason) for one sensor."""
        t = self._tracks[sid]
        if t.latest is None and not self._is_silent(sid, now):
            if self._link_lost(now):
                return NO_LINK, "No data from the boat"
            return WAITING, "No reading received yet"
        if self._link_lost(now):
            return NO_LINK, f"Link down: nothing from the boat for {self._no_data_for(now):.1f}s"
        if self._is_silent(sid, now):
            own_last = t.last_received or self._first_arrival
            return SILENT, f"No reading for {now - own_last:.1f}s (expected every {1 / t.rule.expected_hz:.2g}s)"
        frozen = self._frozen_for(t)
        if frozen is not None:
            return FROZEN, f"Same value {t.run_count} times over {frozen:.1f}s"
        age = now - t.latest.sensor_ts
        if age > t.rule.live_window_s:
            return STALE, f"Newest reading was taken {age:.1f}s ago"
        return LIVE, "Fresh readings arriving"

    def evaluate(self, now: float) -> list[Condition]:
        """All problems active right now. The alert service turns these into alerts."""
        with self._lock:
            conditions: list[Condition] = []
            if self._link_lost(now):
                gap = self._no_data_for(now)
                conditions.append(Condition(
                    "link_lost", None, "critical",
                    f"Link to boat lost: no readings from any sensor for {gap:.1f}s",
                    {"silent_for_s": round(gap, 2)},
                ))
            else:
                for sid, t in self._tracks.items():
                    if self._is_silent(sid, now):
                        own_last = t.last_received or self._first_arrival
                        conditions.append(Condition(
                            "silent", sid, "critical",
                            f"{t.rule.name} has gone silent: nothing received for {now - own_last:.1f}s",
                            {"silent_for_s": round(now - own_last, 2), "limit_s": t.rule.silent_after_s},
                        ))
                    frozen = self._frozen_for(t)
                    if frozen is not None:
                        conditions.append(Condition(
                            "frozen", sid, "critical",
                            f"{t.rule.name} is frozen: identical value {t.run_count} times over {frozen:.1f}s",
                            {"repeats": t.run_count, "span_s": round(frozen, 2),
                             "limit_s": t.rule.frozen_min_s, "value": t.run_value},
                        ))
            late = self._recent_late(now)
            if len(late) >= STALE_BURST_MIN:
                worst = max(lag for _, _, lag in late)
                sensors = sorted({sid for _, sid, _ in late})
                conditions.append(Condition(
                    "stale_burst", None, "warning",
                    f"Burst of old readings: {len(late)} late readings in {STALE_WINDOW_S:.0f}s, "
                    f"up to {worst:.1f}s old. Shown as history, not live.",
                    {"late_count": len(late), "max_lag_s": round(worst, 2), "sensors": sensors},
                ))
            return conditions

    # --------------------------------------------------------------- outputs
    def snapshot(self, now: float) -> dict:
        with self._lock:
            sensors = []
            for sid, t in self._tracks.items():
                state, reason = self.sensor_state(sid, now)
                recent = [a for a in t.arrivals if now - a <= 5.0]
                latest = t.latest
                sensors.append({
                    "id": sid,
                    "name": t.rule.name,
                    "unit": t.rule.unit,
                    "expected_hz": t.rule.expected_hz,
                    # The dashboard re-checks this between ticks, so a value cannot look live
                    # for even a moment after it has aged past the limit.
                    "live_window_s": t.rule.live_window_s,
                    "state": state,
                    "reason": reason,
                    "value": latest.value if latest else None,
                    "seq": latest.seq if latest else None,
                    "sensor_ts": latest.sensor_ts if latest else None,
                    "received_ts": latest.received_ts if latest else None,
                    # age uses the boat clock: how old the number on screen really is
                    "age_s": round(now - latest.sensor_ts, 3) if latest else None,
                    "since_received_s": round(now - t.last_received, 3) if t.last_received else None,
                    "lag_s": round(latest.lag_s, 3) if latest else None,
                    "observed_hz": round(len(recent) / 5.0, 2),
                    "late_total": t.late_total,
                    "out_of_order_total": t.out_of_order_total,
                    "duplicate_total": t.duplicate_total,
                })
            last_any = self._last_any()
            late = self._recent_late(now)
            link = {
                "state": "lost" if self._link_lost(now) else ("waiting" if last_any is None else "up"),
                "since_received_s": round(now - last_any, 3) if last_any else None,
                "backfilling": len(late) > 0,
                "late_recent": len(late),
            }
            return {"server_time": now, "link": link, "sensors": sensors}

    def drain_points(self) -> dict[str, list[dict]]:
        """New latest readings since the last call, for the live chart stream."""
        with self._lock:
            out = {}
            for sid, t in self._tracks.items():
                out[sid] = [
                    {"sensor_ts": r.sensor_ts, "received_ts": r.received_ts, "value": r.value}
                    for r in t.pending_points
                ]
                t.pending_points.clear()
            return out

    def restore_latest(self, r: Reading) -> None:
        """Load the newest stored reading after a restart, without counting it as an arrival."""
        with self._lock:
            t = self._tracks[r.sensor_id]
            if t.latest is None or r.sensor_ts > t.latest.sensor_ts:
                t.latest = r
