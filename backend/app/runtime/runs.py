"""The runs that are going on: which city they belong to, their clock, and who is connected."""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.city.clock import CityClock, parse
from app.city.client import CityClient
from app.config import settings
from app.store import db

log = logging.getLogger("runs")


CLOSING_SECONDS = 25     # real seconds that closing needs: one model call, and our turn at the city
ONE_THOUGHT = 6          # real seconds: below this a model call is not worth starting


@dataclass
class Run:
    uid: str
    run_id: str
    connection: str
    city: CityClient
    status: str = "JOINING"
    clock: CityClock | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    connected: set[str] = field(default_factory=set)
    inbox_read_at: float = 0.0
    gap_since: float | None = None

    def now(self) -> datetime:
        if self.clock is None:
            raise RuntimeError(f"run {self.uid} has no clock yet")
        return self.clock.now()

    def minutes_left(self) -> float:
        return (self.ends_at - self.now()).total_seconds() / 60

    def closing_window(self) -> float:
        """The last city minutes, kept free for closing cases. At a fast clock that is more of them."""
        return max(3.0, CLOSING_SECONDS / self.clock.seconds_per_minute)

    def seconds_to_think(self) -> float:
        """Real seconds until the closing window. A model call must be over by then."""
        return (self.minutes_left() - self.closing_window()) * self.clock.seconds_per_minute

    def can_think(self) -> bool:
        return self.seconds_to_think() > ONE_THOUGHT

    @property
    def active(self) -> bool:
        return self.status == "RUNNING"


class Runs:
    """Runs in memory are a copy of the table, so a restart can always rebuild them."""

    def __init__(self) -> None:
        self.cities = {c.name: CityClient(c) for c in settings.connections}
        self._runs: dict[str, Run] = {}
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        for city in self.cities.values():
            await city.close()

    async def get(self, run_uid: str) -> Run | None:
        async with self._lock:
            if run_uid not in self._runs:
                record = await db.row("SELECT * FROM runs WHERE run_uid = %s", run_uid)
                if record is None or record["connection"] not in self.cities:
                    return None
                run = Run(record["run_uid"], record["run_id"], record["connection"],
                          self.cities[record["connection"]], record["status"])
                if record["starts_at"]:
                    age = (datetime.now(timezone.utc) - record["clock_real"]).total_seconds()
                    run.clock = CityClock(record["clock_city"], record["seconds_per_minute"], age)
                    run.starts_at, run.ends_at = record["starts_at"], record["ends_at"]
                banks = await db.rows(
                    "SELECT bank FROM run_banks WHERE run_uid = %s AND connected_at IS NOT NULL", run_uid)
                run.connected = {b["bank"] for b in banks}
                self._runs[run_uid] = run
            return self._runs[run_uid]

    async def open_runs(self) -> list[Run]:
        found = await db.rows("SELECT run_uid FROM runs WHERE status <> 'ENDED'")
        return [run for r in found if (run := await self.get(r["run_uid"]))]

    async def start(self, run: Run, event: dict) -> None:
        run.starts_at, run.ends_at = parse(event["starts_at"]), parse(event["ends_at"])
        run.clock = CityClock(parse(event["at"]), float(event["seconds_per_minute"]))
        run.status = "RUNNING"
        await db.run(
            "UPDATE runs SET status = 'RUNNING', starts_at = %s, ends_at = %s, seconds_per_minute = %s,"
            " clock_city = %s, clock_real = now() WHERE run_uid = %s AND status <> 'ENDED'",
            run.starts_at, run.ends_at, event["seconds_per_minute"], run.clock.now(), run.uid)

    async def tell_time(self, run: Run, told: datetime) -> None:
        """Every event and every look at the run says what time it is in the city."""
        if run.clock is None or told <= run.clock.now():
            return
        run.clock.correct(told)
        await db.run("UPDATE runs SET clock_city = %s, clock_real = now() WHERE run_uid = %s", told, run.uid)

    async def end(self, run_uid: str) -> None:
        if run_uid in self._runs:
            self._runs[run_uid].status = "ENDED"
        await db.run("UPDATE runs SET status = 'ENDED' WHERE run_uid = %s", run_uid)

    def note_gap(self, run: Run, has_gap: bool) -> bool:
        """True once a missing event number has been missing for more than five seconds."""
        if not has_gap:
            run.gap_since = None
            return False
        run.gap_since = run.gap_since or time.monotonic()
        return time.monotonic() - run.gap_since > 5
