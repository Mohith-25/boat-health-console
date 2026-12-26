"""Simulator process: runs the boat and a small control API on port 9000.

  POST /faults  {"fault": "silent"|"frozen"|"link_drop", "action": "start"|"stop",
                 "sensor": "gps"|"battery"|"motion", "duration_s": 10}
  GET  /status
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .boat import Boat

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

SEED = int(os.getenv("SIM_SEED", "42"))
boat = Boat(
    seed=SEED,
    ingest_url=os.getenv("INGEST_URL", "http://localhost:8000/ingest"),
    ingest_token=os.getenv("INGEST_TOKEN", "dev-ingest-token"),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(boat.run())
    yield
    task.cancel()


app = FastAPI(title="Boat simulator", lifespan=lifespan)


class FaultIn(BaseModel):
    fault: Literal["silent", "frozen", "link_drop"]
    action: Literal["start", "stop"] = "start"
    sensor: Literal["gps", "battery", "motion"] | None = None
    duration_s: float | None = Field(default=None, gt=0, le=600)


@app.post("/faults")
def faults(body: FaultIn):
    if body.fault in ("silent", "frozen") and body.sensor is None:
        raise HTTPException(422, f"'{body.fault}' needs a sensor")
    return boat.apply_fault(body.fault, body.action, body.sensor, body.duration_s)


@app.get("/status")
def status():
    return boat.status()
