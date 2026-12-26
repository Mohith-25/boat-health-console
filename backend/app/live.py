"""WebSocket fan-out to dashboards connected on /live.

Each client gets its own bounded queue and sender task. broadcast() only
puts messages on queues and never waits on a socket, so one slow or stuck
browser cannot delay the evaluator loop (and therefore alert detection).
A client whose queue fills up is disconnected; it reconnects and resyncs.
"""
import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("live")

QUEUE_SIZE = 40  # ~10 s of ticks at 4 Hz


class _Client:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=QUEUE_SIZE)


class LiveHub:
    def __init__(self):
        self._clients: dict[WebSocket, _Client] = {}

    @property
    def count(self) -> int:
        return len(self._clients)

    def add(self, ws: WebSocket) -> _Client:
        client = _Client(ws)
        self._clients[ws] = client
        return client

    def remove(self, ws: WebSocket) -> None:
        client = self._clients.pop(ws, None)
        if client is not None:
            try:
                client.queue.put_nowait(None)  # wake the sender so it exits
            except asyncio.QueueFull:
                pass

    async def sender(self, client: _Client) -> None:
        """Runs per connection: drains its queue onto the socket."""
        while True:
            text = await client.queue.get()
            if text is None:
                return
            await client.ws.send_text(text)

    async def broadcast(self, message: dict) -> None:
        if not self._clients:
            return
        text = json.dumps(message, default=str)
        for ws, client in list(self._clients.items()):
            try:
                client.queue.put_nowait(text)
            except asyncio.QueueFull:
                log.info("live client too slow, disconnecting it")
                self.remove(ws)
                asyncio.create_task(_close_quietly(ws, 1013, "Too slow; reconnect"))


async def _close_quietly(ws: WebSocket, code: int, reason: str) -> None:
    try:
        await ws.close(code=code, reason=reason)
    except Exception:
        pass
