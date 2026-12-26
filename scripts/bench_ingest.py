"""Rough ingest throughput: how fast can the API store a backlog?

Sends old motion readings (taken a day ago, so they are history and never
become the live value) in batches, and reports rows per second. It raises a
'burst of old readings' alert on purpose. Run it after measurements, not during.

  python scripts/bench_ingest.py --batches 20 --size 5000
"""
import argparse
import random
import time

import httpx


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://localhost:8000")
    p.add_argument("--token", default="dev-ingest-token")
    p.add_argument("--batches", type=int, default=20)
    p.add_argument("--size", type=int, default=5000)
    a = p.parse_args()
    rng = random.Random(1)
    start_ts = time.time() - 86_400 + rng.random()
    client = httpx.Client(base_url=a.base, timeout=60, headers={"X-Ingest-Token": a.token})
    total, t0 = 0, time.perf_counter()
    for b in range(a.batches):
        readings = [{
            "sensor": "motion", "seq": b * a.size + i, "ts": start_ts + (b * a.size + i) * 0.05,
            "value": {k: round(rng.gauss(0, 0.05), 4) for k in ("ax", "ay", "gx", "gy", "gz")} | {"az": 9.81},
        } for i in range(a.size)]
        r = client.post("/ingest", json={"readings": readings})
        r.raise_for_status()
        total += len(readings)
    dt = time.perf_counter() - t0
    print(f"{total} readings in {dt:.2f}s = {total / dt:,.0f} readings/s (batches of {a.size}, one client)")


if __name__ == "__main__":
    main()
