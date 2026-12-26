"""The simulated boat: produces readings on schedule, applies faults, sends them.

Timestamps are the ideal sample times (start + k / hz) on the boat's clock,
which is what a real sensor stamps. Sending is store-and-forward: if the
link is down or the shore server does not answer, readings wait in a
backlog and are sent later, so they arrive late and the console must
recognise them as old.
"""
import asyncio
import copy
import logging
import time
from collections import deque

import httpx

from .models import build_models

log = logging.getLogger("boat")

BACKLOG_CHUNK = 250  # readings per backlog POST during catch-up
BACKLOG_MAX = 50_000  # about 40 minutes of all sensors; older readings are dropped


class Boat:
    def __init__(self, seed: int, ingest_url: str, ingest_token: str, send_interval_s: float = 0.1):
        self.seed = seed
        self.models = build_models(seed)
        self.ingest_url = ingest_url
        self.headers = {"X-Ingest-Token": ingest_token}
        self.send_interval_s = send_interval_s
        self.t0 = time.time()
        self.k = {sid: 0 for sid in self.models}  # next sample index per sensor
        self.last_value = {sid: None for sid in self.models}
        self.silent: set[str] = set()
        self.frozen: dict[str, dict] = {}
        self.link_down = False
        self.link_restore_at: float | None = None
        self.outbox: list[dict] = []  # live readings waiting for the next send
        self.backlog: deque = deque()  # readings held while the link was down (capped by _to_backlog)
        self.stats = {"sent": 0, "failed_posts": 0, "dropped_backlog": 0, "backlog_sent": 0}
        self.last_post_ok: float | None = None

    # ------------------------------------------------------------- generation
    def generate_due(self, now: float) -> None:
        for sid, model in self.models.items():
            while self.t0 + self.k[sid] / model.hz <= now:
                k = self.k[sid]
                ts = self.t0 + k / model.hz
                value = model.sample(k)  # always drawn, so faults do not shift the random sequence
                self.k[sid] += 1
                if sid in self.silent:
                    continue
                if sid in self.frozen:
                    value = copy.deepcopy(self.frozen[sid])
                self.last_value[sid] = value
                reading = {"sensor": sid, "seq": k, "ts": round(ts, 3), "value": value}
                if self.link_down:
                    self._to_backlog([reading])
                else:
                    self.outbox.append(reading)

    def _to_backlog(self, readings: list[dict], front: bool = False) -> None:
        """Queue readings for later. When full, the OLDEST readings are dropped and counted."""
        overflow = len(self.backlog) + len(readings) - BACKLOG_MAX
        if overflow > 0:
            self.stats["dropped_backlog"] += overflow
            if front:  # re-queued chunk is older than everything queued: drop from it
                readings = readings[overflow:]
            else:
                popped = min(overflow, len(self.backlog))
                for _ in range(popped):
                    self.backlog.popleft()
                readings = readings[overflow - popped:]
        if front:
            self.backlog.extendleft(reversed(readings))
        else:
            self.backlog.extend(readings)

    # ----------------------------------------------------------------- faults
    def apply_fault(self, fault: str, action: str, sensor: str | None, duration_s: float | None) -> dict:
        if fault == "silent":
            (self.silent.add if action == "start" else self.silent.discard)(sensor)
        elif fault == "frozen":
            if action == "start":
                # Freeze on the last value actually sent; if none yet, on the next one.
                self.frozen[sensor] = copy.deepcopy(self.last_value[sensor]
                                                    or self.models[sensor].sample(self.k[sensor]))
            else:
                self.frozen.pop(sensor, None)
        elif fault == "link_drop":
            if action == "start":
                self.link_down = True
                self.link_restore_at = time.time() + duration_s if duration_s else None
            else:
                self._restore_link()
        log.info("fault %s %s %s", fault, action, sensor or "")
        return self.status()

    def _restore_link(self) -> None:
        if self.link_down:
            log.info("link restored, %d readings in backlog", len(self.backlog))
        self.link_down = False
        self.link_restore_at = None

    def status(self) -> dict:
        return {
            "reachable": True,
            "seed": self.seed,
            "uptime_s": round(time.time() - self.t0, 1),
            "link_down": self.link_down,
            "link_restore_in_s": round(self.link_restore_at - time.time(), 1) if self.link_restore_at else None,
            "silent": sorted(self.silent),
            "frozen": sorted(self.frozen),
            "backlog": len(self.backlog),
            "outbox": len(self.outbox),
            "samples": dict(self.k),
            **self.stats,
        }

    # ----------------------------------------------------------------- sending
    async def _post(self, client: httpx.AsyncClient, readings: list[dict]) -> bool:
        try:
            resp = await client.post(self.ingest_url, json={"readings": readings}, headers=self.headers)
        except httpx.HTTPError as exc:
            self.stats["failed_posts"] += 1
            log.warning("send failed: %s", type(exc).__name__)
            return False
        if resp.status_code == 422:
            # Our own bug, not the network: log it and drop the batch so it cannot block the queue.
            log.error("server rejected batch: %s", resp.text[:300])
            return True
        if resp.status_code >= 400:
            self.stats["failed_posts"] += 1
            log.warning("server answered %s", resp.status_code)
            return False
        self.last_post_ok = time.time()
        return True

    async def run(self) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                now = time.time()
                if self.link_down and self.link_restore_at and now >= self.link_restore_at:
                    self._restore_link()
                self.generate_due(now)
                if not self.link_down:
                    # Live first: fresh readings keep flowing while the backlog catches up.
                    if self.outbox:
                        batch, self.outbox = self.outbox, []
                        if await self._post(client, batch):
                            self.stats["sent"] += len(batch)
                        else:
                            # Shore did not answer: these become backlog and will arrive late.
                            self._to_backlog(batch)
                    if self.backlog:
                        chunk = [self.backlog.popleft() for _ in range(min(BACKLOG_CHUNK, len(self.backlog)))]
                        if await self._post(client, chunk):
                            self.stats["sent"] += len(chunk)
                            self.stats["backlog_sent"] += len(chunk)
                        else:
                            self._to_backlog(chunk, front=True)
                await asyncio.sleep(max(0.0, self.send_interval_s - (time.time() - now)))
