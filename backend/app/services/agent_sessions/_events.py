"""In-process event bus for Agent Sessions (private to the package).

Forge runs as one uvicorn process (backend/Dockerfile), so a process-local
fan-out is enough: the SSE route subscribes for the browser, and
``forge_grant_status(wait_seconds=...)`` waits here for a decision without
holding a database session (eng review D4). Messages are published only after
the transaction that produced them has committed, so a subscriber that reads
the database on a message always sees the new state.

Messages never carry secret values, request headers, query strings or bodies.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

Message = dict[str, Any]

# A subscriber that falls this far behind is dropped rather than letting the
# queue grow without bound; the SSE client reconnects and resyncs (D29, D32).
_QUEUE_LIMIT = 1000


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[Message | None]] = set()

    def publish(self, message: Message) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                self._subscribers.discard(queue)
                # Leave room for the end-of-stream marker the reader will see.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Message | None]]:
        """Yields a queue of messages published from now on. ``None`` in the
        queue means this subscriber was dropped for falling behind."""
        queue: asyncio.Queue[Message | None] = asyncio.Queue(maxsize=_QUEUE_LIMIT)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


bus = EventBus()


async def wait_for_grant_change(
    queue: asyncio.Queue[Message | None], grant_ids: set[str], timeout: float
) -> bool:
    """Waits on an already-open subscription until a ``grant`` message for one
    of ``grant_ids`` arrives. Returns False on timeout or if the subscriber was
    dropped; the caller re-reads the database either way."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        try:
            message = await asyncio.wait_for(queue.get(), remaining)
        except TimeoutError:
            return False
        if message is None:
            return False
        if message.get("kind") == "grant" and message.get("grant_id") in grant_ids:
            return True
