"""Fan-out of SimulationUpdate messages to WebSocket clients (decision 0007).

Updates are published from a run's step-loop thread; each client is an asyncio
queue holding only the latest update, so a slow client skips intermediate
updates instead of building a backlog (the replay file keeps every update).
"""
from __future__ import annotations

import asyncio
import threading
from typing import Any

TERMINAL = frozenset({"completed", "failed", "cancelled"})


def _put_latest(queue: asyncio.Queue, update: dict[str, Any]) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    queue.put_nowait(update)


class LiveHub:
    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: dict[asyncio.Queue, asyncio.AbstractEventLoop] = {}
        self.latest: dict[str, Any] | None = None

    def publish(self, update: dict[str, Any]) -> None:
        """Thread-safe; called from the run's step loop or a command handler."""
        with self._lock:
            self.latest = update
            subscribers = list(self._subscribers.items())
        for queue, loop in subscribers:
            try:
                loop.call_soon_threadsafe(_put_latest, queue, update)
            except RuntimeError:          # that client's event loop has closed
                self.unsubscribe(queue)

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        """A queue that receives the latest update now (if any) and each new one."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=1)
        with self._lock:
            self._subscribers[queue] = loop
            if self.latest is not None:
                queue.put_nowait(self.latest)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.pop(queue, None)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)
