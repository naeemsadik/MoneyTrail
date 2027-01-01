"""One limiter for each run: the city allows 10 requests a second, shared by all its cases."""
import asyncio
import heapq
import itertools
import time
from enum import IntEnum

PER_SECOND = 9


class Priority(IntEnum):
    ACT = 0      # freeze, confirm, release, connect
    DECIDE = 1   # lookups for a case being decided
    REST = 2     # asks, watches, replies, catching up


class Limiter:
    """Hands out turns in order of priority, then of arrival."""

    def __init__(self, per_second: int = PER_SECOND):
        self._gap = 1.0 / per_second
        self._next_turn = 0.0
        self._waiting: list[tuple[int, int, asyncio.Future]] = []
        self._order = itertools.count()
        self._server: asyncio.Task | None = None

    async def turn(self, priority: Priority) -> None:
        future = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waiting, (int(priority), next(self._order), future))
        if self._server is None or self._server.done():
            self._server = asyncio.create_task(self._serve())
        await future

    def pause(self, seconds: float) -> None:
        """After SLOW_DOWN nobody gets a turn for a moment."""
        self._next_turn = max(self._next_turn, time.monotonic() + seconds)

    async def _serve(self) -> None:
        while self._waiting:
            wait = self._next_turn - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
                continue  # someone more urgent may have arrived
            _, _, future = heapq.heappop(self._waiting)
            if not future.done():
                self._next_turn = max(self._next_turn, time.monotonic() - self._gap) + self._gap
                future.set_result(None)
