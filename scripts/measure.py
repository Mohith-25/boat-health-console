"""Measure the console against a running stack. Uses only the public API.

  python scripts/measure.py normal --minutes 10   # count false alerts, no faults injected
  python scripts/measure.py faults --trials 3     # delay until alert for every fault and sensor

Times come from the server: delay = alert.created_at - fault_event.requested_at.
Results are written to results/<mode>-<timestamp>.json and printed as a table.
"""
import argparse
import json
import platform
import statistics
import time
from datetime import datetime
from pathlib import Path

import httpx

SENSORS = ["gps", "battery", "motion"]
TIMEOUT_S = {"gps": 20, "battery": 90, "motion": 15}


def ts(s: str) -> float:
    return datetime.fromisoformat(s).timestamp()


class Api:
    def __init__(self, base: str):
        self.c = httpx.Client(base_url=base, timeout=10)
        tok = self.c.post("/auth/login", json={"username": "operator", "password": "operator123"})
        tok.raise_for_status()
        self.c.headers["Authorization"] = f"Bearer {tok.json()['access_token']}"

    def alerts(self):
        return self.c.get("/alerts", params={"limit": 1000}).json()

    def sensors(self):
        return self.c.get("/sensors").json()

    def fault(self, **body):
        r = self.c.post("/simulator/faults", json=body)
        r.raise_for_status()
        return ts(r.json()["requested_at"])


def wait_alert(api: Api, type_: str, sensor, since: float, timeout: float):
    end = time.time() + timeout
    while time.time() < end:
        for a in api.alerts():
            if a["type"] == type_ and a["sensor_id"] == sensor and ts(a["created_at"]) >= since:
                return a
        time.sleep(0.1)
    return None


def wait_all_live(api: Api, timeout: float = 30):
    end = time.time() + timeout
    while time.time() < end:
        snap = api.sensors()
        if snap["link"]["state"] == "up" and all(s["state"] == "live" for s in snap["sensors"]):
            if not [a for a in api.alerts() if a["status"] == "open"]:
                return True
        time.sleep(0.25)
    return False


def others_since(api: Api, since: float, expected: set) -> list:
    return [a for a in api.alerts() if ts(a["created_at"]) >= since and (a["type"], a["sensor_id"]) not in expected]


def run_normal(api: Api, minutes: float) -> dict:
    if not wait_all_live(api):
        raise SystemExit("Stack is not healthy at the start; fix that before measuring.")
    start = time.time()
    print(f"normal run for {minutes} min, no faults ...")
    time.sleep(minutes * 60)
    created = [a for a in api.alerts() if ts(a["created_at"]) >= start]
    by_type = {}
    for a in created:
        by_type.setdefault(a["type"], []).append(a)
    return {"minutes": minutes, "false_alerts_total": len(created),
            "false_alerts_by_type": {k: len(v) for k, v in by_type.items()}, "alerts": created}


def run_faults(api: Api, trials: int) -> dict:
    out = {"silent": [], "frozen": [], "link_lost": [], "stale_burst": []}
    for fault in ("silent", "frozen"):
        for sensor in SENSORS:
            for i in range(trials):
                if not wait_all_live(api):
                    print("  warning: stack not all-live before trial")
                t0 = api.fault(fault=fault, sensor=sensor, action="start")
                a = wait_alert(api, fault, sensor, t0, TIMEOUT_S[sensor])
                extra = others_since(api, t0, {(fault, sensor)})
                api.fault(fault=fault, sensor=sensor, action="stop")
                delay = ts(a["created_at"]) - t0 if a else None
                out[fault].append({"sensor": sensor, "trial": i + 1, "delay_s": delay,
                                   "missed": a is None, "other_alerts": [(x["type"], x["sensor_id"]) for x in extra]})
                print(f"  {fault:7s} {sensor:8s} trial {i + 1}: "
                      f"{'MISSED' if a is None else f'{delay:.2f}s'}  other alerts: {len(extra)}")
    for i in range(trials):
        wait_all_live(api)
        t0 = api.fault(fault="link_drop", action="start")
        lost = wait_alert(api, "link_lost", None, t0, 15)
        time.sleep(max(0.0, t0 + 10 - time.time()))  # hold the link down for 10 s
        t1 = api.fault(fault="link_drop", action="stop")
        burst = wait_alert(api, "stale_burst", None, t1, 15)
        extra = others_since(api, t0, {("link_lost", None), ("stale_burst", None)})
        out["link_lost"].append({"trial": i + 1, "delay_s": ts(lost["created_at"]) - t0 if lost else None,
                                 "missed": lost is None})
        out["stale_burst"].append({"trial": i + 1, "delay_s": ts(burst["created_at"]) - t1 if burst else None,
                                   "missed": burst is None, "details": burst["details"] if burst else None,
                                   "other_alerts": [(x["type"], x["sensor_id"]) for x in extra]})
        lost_txt = "MISSED" if not lost else f"{out['link_lost'][-1]['delay_s']:.2f}s"
        burst_txt = "MISSED" if not burst else f"{out['stale_burst'][-1]['delay_s']:.2f}s"
        print(f"  link drop trial {i + 1}: link_lost {lost_txt}, burst {burst_txt}, other alerts: {len(extra)}")
    wait_all_live(api)
    return out


def summary(rows: list) -> str:
    delays = [r["delay_s"] for r in rows if r["delay_s"] is not None]
    missed = sum(r["missed"] for r in rows)
    if not delays:
        return f"n/a | {missed}/{len(rows)}"
    return (f"{statistics.mean(delays):.2f} (min {min(delays):.2f}, max {max(delays):.2f}) | "
            f"{missed}/{len(rows)}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["normal", "faults"])
    p.add_argument("--base", default="http://localhost:8000")
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--trials", type=int, default=3)
    args = p.parse_args()
    api = Api(args.base)
    result = run_normal(api, args.minutes) if args.mode == "normal" else run_faults(api, args.trials)
    result["machine"] = {"platform": platform.platform(), "processor": platform.processor(),
                         "python": platform.python_version()}
    Path("results").mkdir(exist_ok=True)
    path = Path("results") / f"{args.mode}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(result, indent=2, default=str))
    print(f"\nsaved {path}")
    if args.mode == "normal":
        print(f"false alerts in {args.minutes} min: {result['false_alerts_total']} {result['false_alerts_by_type']}")
    else:
        for k in ("silent", "frozen", "link_lost", "stale_burst"):
            print(f"{k:12s} delay s mean (min, max) | missed: {summary(result[k])}")
            if k in ("silent", "frozen"):
                for s in SENSORS:
                    print(f"    {s:8s} {summary([r for r in result[k] if r['sensor'] == s])}")


if __name__ == "__main__":
    main()
