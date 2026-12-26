"""Per-sensor detection limits, and why each one is set where it is.

The limits come from how each sensor behaves when it is healthy:

GPS (1 Hz). The boat moves and the receiver has metre-level noise, so the
  last digits of lat/lon change on every fix even at anchor. Five identical
  fixes in a row (4 s or more) cannot happen on a working receiver.

Battery (1 Hz). The pack drains slowly and the BMS reports percent to one
  decimal place, so the same value for 10-16 s is normal. A steady battery
  is fine. We call it frozen only after 60 s of identical values, which is
  almost four times the longest repeat (16 s) in a simulated 24 h run.

Motion / IMU (20 Hz). An accelerometer on a floating hull always jitters;
  two identical 6-axis samples in a row are already suspicious and ten in a
  row (0.5 s) is a stuck driver or a repeating buffer. A steady motion
  sensor is never fine.

Silence is measured on the shore clock (time since we last received
anything from that sensor), because a sensor that sends nothing has no
timestamps to inspect. The limit is a few missed samples at the expected rate.

Staleness is measured on the boat clock: a reading whose sensor timestamp
is more than STALE_LAG_S older than the moment it arrived is backlog, not
live data, however recently it arrived.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class SensorRule:
    sensor_id: str
    name: str
    unit: str
    expected_hz: float
    silent_after_s: float  # no reading received for this long -> SILENT
    live_window_s: float  # newest reading older than this (boat clock) -> not LIVE
    frozen_min_count: int  # identical consecutive readings ...
    frozen_min_s: float  # ... spanning at least this long -> FROZEN


RULES: dict[str, SensorRule] = {
    "gps": SensorRule("gps", "GPS", "deg", 1.0, silent_after_s=3.0, live_window_s=2.5,
                      frozen_min_count=5, frozen_min_s=4.0),
    "battery": SensorRule("battery", "Battery", "%", 1.0, silent_after_s=3.0, live_window_s=2.5,
                          frozen_min_count=60, frozen_min_s=60.0),
    "motion": SensorRule("motion", "Motion (IMU)", "m/s2", 20.0, silent_after_s=1.0,
                         live_window_s=0.75, frozen_min_count=10, frozen_min_s=0.45),
}

# Nothing at all from the boat for this long -> the link is down. One alert
# for the link instead of one per sensor.
LINK_LOST_AFTER_S = 2.0
# After a backend start, the boat gets this long to make contact before the link counts as
# lost. Without a limit, a restart during an outage would hide the outage. It is longer than
# LINK_LOST_AFTER_S because the simulator starts a few seconds after the backend.
FIRST_CONTACT_GRACE_S = 20.0
# A single sensor is only called SILENT if some other sensor has delivered a
# reading at least this much later than its own last one. That is the proof
# the link still works, so a link drop is never reported as three silent sensors.
SILENT_EVIDENCE_MARGIN_S = 0.3
# Boat and shore clocks may disagree a little. A reading stamped more than this far in
# the future is rejected at the API: accepted, it would stay "latest" and hide real data.
MAX_FUTURE_S = 5.0
# An alert resolves only after its condition has been clear this long, so a sensor
# sitting right on a limit cannot open and close alerts many times a second.
RESOLVE_AFTER_S = 2.0
# Arrival delay (received_ts - sensor_ts) above this marks a reading as late.
STALE_LAG_S = 2.0
# This many late readings inside STALE_WINDOW_S raise one "burst" alert.
STALE_BURST_MIN = 3
STALE_WINDOW_S = 5.0
