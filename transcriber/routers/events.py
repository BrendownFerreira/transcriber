"""Sends job changes to WebSocket clients."""

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()


class Hub:
    """Fans job events out to WebSocket clients; `publish` is safe from any thread."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[asyncio.Queue] = set()

    def publish(self, event: dict) -> None:
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: dict) -> None:
        for queue in list(self.clients):
            if queue.full():
                # A client this far behind is stuck; closing makes it reconnect and reload.
                self.clients.discard(queue)
                queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait(event)


@router.websocket("/events")
async def events(websocket: WebSocket):
    hub: Hub = websocket.app.state.hub
    queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
    hub.clients.add(queue)
    sender = None

    async def send():
        try:
            while (event := await queue.get()) is not None:
                await websocket.send_json(event)
            await websocket.close(1013)
        except (WebSocketDisconnect, RuntimeError, OSError):
            hub.clients.discard(queue)

    try:
        await websocket.accept()
        sender = asyncio.create_task(send())
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass
    finally:
        hub.clients.discard(queue)
        if sender:
            sender.cancel()
