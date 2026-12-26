"""Talks to the simulator's control port to start and stop faults.

One shared client: building an httpx client per call costs ~200 ms (it sets up
a TLS context each time), which used to slow every fault request and /system.
"""
import httpx
from fastapi import HTTPException, status

from ..config import settings

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(base_url=settings.simulator_url, timeout=3.0)
    return _client


async def close() -> None:
    if _client is not None:
        await _client.aclose()


async def send_fault(payload: dict) -> dict:
    try:
        resp = await _http().post("/faults", json=payload)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Simulator is not reachable at {settings.simulator_url} ({type(exc).__name__}). Is it running?",
        )
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, f"Simulator refused the fault: {resp.text}")
    return resp.json()


async def get_status() -> dict | None:
    try:
        resp = await _http().get("/status", timeout=1.5)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPError:
        return None
