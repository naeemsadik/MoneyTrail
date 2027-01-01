"""The engine: small loops over the database. All state that matters is in the tables.

events   stored events -> their handlers, in order; messages in parallel, because they need the LLM
cases    dirty cases -> one tick at a time for each case, different cases in parallel
outbox   planned actions -> the city
timers   city-time deadlines -> dirty cases
inbox    what the push missed
"""
import asyncio
import contextlib
import logging
import time
from datetime import timedelta
from typing import Awaitable, Callable

from app.city.client import CityError, CityUncertain
from app.city.clock import parse
from app.graphs.runner import Graphs
from app.library.store import Library
from app.runtime import handlers, inbox, outbox, results
from app.runtime.outbox import Outbox
from app.runtime.runs import Run, Runs
from app.store import db
from app.store.records import failure

log = logging.getLogger("engine")

INBOX_EVERY = 20.0          # real seconds
TICK_TRIES = 3


class Engine:
    def __init__(self) -> None:
        self.runs = Runs()
        self.library = Library()
        self.graphs = Graphs(self.runs, self.library)
        self.outbox = Outbox(self._wake, results.apply)
        # One flag for each loop. With a shared one, a loop could clear a signal another had not seen.
        self._news = {name: asyncio.Event() for name in ("events", "cases", "outbox")}
        self._busy: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._closing = False

    # --- life -------------------------------------------------------------------------------

    async def start(self) -> None:
        """Recovery first, then the loops. The city's events are accepted from the first second."""
        await self.library.load()
        await self.graphs.start()
        await outbox.after_restart()
        self._spawn("library-check", self._check_library())
        self._spawn("catch-up", self._catch_up_all())
        for name, step, pause in (
            ("events", self._events, 1.0), ("cases", self._cases, 1.0), ("outbox", self._outbox, 1.0),
            ("timers", self._timers, 0.5), ("inbox", self._inbox, 2.0),
        ):
            self._spawn(name, self._loop(name, step, pause))

    async def stop(self) -> None:
        self._closing = True
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.graphs.stop()
        await self.runs.close()

    def _spawn(self, key: str, work: Awaitable) -> None:
        """One task for each key. A second one for the same key is not needed, so it is dropped."""
        if key in self._busy:
            work.close()
            return
        self._busy.add(key)

        async def guarded() -> None:
            try:
                await work
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.exception("task %s", key)
                await failure("engine", type(error).__name__, f"{key}: {error}")
            finally:
                self._busy.discard(key)
                self._wake()

        task = asyncio.create_task(guarded(), name=key)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _wake(self) -> None:
        for flag in self._news.values():
            flag.set()

    async def _loop(self, name: str, step: Callable[[], Awaitable[None]], pause: float) -> None:
        """Run the step whenever there is news, and at least every `pause` seconds. Never die."""
        while not self._closing:
            try:
                await step()
            except Exception as error:
                log.exception("loop %s", name)
                await asyncio.sleep(1)
                if not isinstance(error, (CityError, CityUncertain)):
                    await failure("engine", type(error).__name__, f"{name}: {error}")
            news = self._news.get(name)
            if news is None:
                await asyncio.sleep(pause)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(news.wait(), pause)
            news.clear()       # before the step, so a signal during the step counts for the next round
            await asyncio.sleep(0.03)

    def event_stored(self, run_uid: str, replaced: list[str]) -> None:
        for old in replaced:
            self._spawn(f"replace:{old}", handlers.finish_run(
                self.runs, old, None, "The city started again, and this run no longer exists there."))
        self._wake()

    # --- events -----------------------------------------------------------------------------

    async def _events(self) -> None:
        for run in await self.runs.open_runs():
            self._spawn(f"events:{run.uid}", self._events_of(run))

    async def _events_of(self, run: Run) -> None:
        due = await db.rows(
            "SELECT n, kind, payload, attempts FROM events WHERE run_uid = %s AND status = 'NEW'"
            " AND next_try_at <= now() ORDER BY n", run.uid)
        for event in due:
            payload, kind = event["payload"], event["kind"]
            if kind == "BANK_JOINED":
                self._spawn(f"event:{run.uid}:{event['n']}", self._handle(run, event, handlers.bank_joined))
                continue
            if kind == "RUN_STARTED":
                if run.clock is None:
                    await self.runs.start(run, payload)
                await db.run("UPDATE events SET status = 'DONE' WHERE run_uid = %s AND n = %s", run.uid, event["n"])
                continue
            if run.clock is None:
                return  # nothing else makes sense before the clock runs
            await self.runs.tell_time(run, parse(payload["at"]))
            if kind in ("MESSAGE", "RULE_CHANGE"):  # these need the LLM, so they do not hold up the rest
                self._spawn(f"event:{run.uid}:{event['n']}", self._handle(run, event, self._slow[kind]))
            elif kind == "RUN_ENDED":
                await handlers.run_ended(self.runs, run, payload)
            elif kind in self._quick:
                await self._handle(run, event, self._quick[kind])
            else:
                await db.run("UPDATE events SET status = 'DONE', error = 'unknown kind'"
                             " WHERE run_uid = %s AND n = %s", run.uid, event["n"])

    _quick = {"ACTION_RESULT": handlers.action_result, "CALLER_UPDATE": handlers.caller_update,
              "TRANSFER_SEEN": handlers.transfer_seen, "FREEZE_LAPSED": handlers.freeze_lapsed}

    @property
    def _slow(self) -> dict:
        return {"MESSAGE": self.graphs.intake, "RULE_CHANGE": self.graphs.rule_change}

    async def _handle(self, run: Run, event: dict, handler: Callable[[Run, dict], Awaitable[None]]) -> None:
        try:
            await handler(run, event["payload"])
        except handlers.NotYet as waiting:
            await handlers.put_off(run, event["payload"], event["attempts"], f"waiting for {waiting}", 12)
        except (CityUncertain, CityError) as error:
            await handlers.put_off(run, event["payload"], event["attempts"], str(error), 12)
        except Exception as error:
            log.exception("event %s of %s", event["n"], run.uid)
            await handlers.put_off(run, event["payload"], event["attempts"], f"{type(error).__name__}: {error}", 3)
        self._wake()

    # --- cases ------------------------------------------------------------------------------

    async def _cases(self) -> None:
        dirty = await db.rows(
            "SELECT c.case_uid, c.run_uid FROM cases c JOIN runs r USING (run_uid)"
            " WHERE (c.dirty OR c.tick_thread IS NOT NULL) AND c.status <> 'CLOSED' AND c.next_try_at <= now()"
            " AND r.status = 'RUNNING'")
        for case in dirty:
            run = await self.runs.get(case["run_uid"])
            if run and run.active and run.minutes_left() > 0:
                self._spawn(f"case:{case['case_uid']}", self._tick(run, case["case_uid"]))

    async def _tick(self, run: Run, case_uid: str) -> None:
        """One tick. Events that arrive meanwhile make the case dirty again, and it runs once more."""
        try:
            await self.graphs.tick(run, case_uid)
        except Exception as error:
            count = (await db.row("UPDATE cases SET failures = failures + 1, dirty = true, next_try_at = now() + %s"
                                  " * (failures + 1) WHERE case_uid = %s RETURNING failures",
                                  timedelta(seconds=2), case_uid))["failures"]
            log.exception("tick of %s, failure %d", case_uid, count)
            await failure(f"tick:{case_uid}", type(error).__name__, str(error), run.uid, case_uid)
            outage = isinstance(error, (CityError, CityUncertain))
            if count >= TICK_TRIES and not outage:
                await self.graphs.close_after_failures(run, case_uid)

    # --- the rest ---------------------------------------------------------------------------

    async def _outbox(self) -> None:
        for run in await self.runs.open_runs():
            if run.active:
                await self.outbox.work(run)

    async def _timers(self) -> None:
        for run in await self.runs.open_runs():
            if not run.active:
                continue
            now = run.now()
            due = await db.rows("SELECT case_uid, purpose FROM timers WHERE run_uid = %s AND due_at <= %s", run.uid, now)
            if due:
                async with db.tx() as conn:
                    await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = ANY(%s)",
                                       ([d["case_uid"] for d in due],))
                    await conn.execute("DELETE FROM timers WHERE run_uid = %s AND due_at <= %s", (run.uid, now))
                self._wake()
            if now > run.ends_at + timedelta(minutes=2):
                await self._is_it_over(run)

    async def _is_it_over(self, run: Run) -> None:
        """We expected RUN_ENDED by now. Ask, because the event may have been lost."""
        try:
            state = await run.city.run_state(run.run_id)
            over = state["status"] == "ENDED"
        except CityError as error:
            over = error.code == "RUN_NOT_FOUND"
        if over:
            await handlers.finish_run(self.runs, run.uid, run.ends_at, "The run ended before this case was closed.")

    async def _inbox(self) -> None:
        """The push can miss events. Read the inbox regularly, and soon after a gap in the numbers."""
        for run in await self.runs.open_runs():
            solid, gap = await inbox.last_without_gap(run.uid)
            long_gap = self.runs.note_gap(run, gap)
            if long_gap or time.monotonic() - run.inbox_read_at > INBOX_EVERY:
                self._spawn(f"inbox:{run.uid}", self._catch_up(run, solid))

    async def _catch_up_all(self) -> None:
        for run in await self.runs.open_runs():
            solid, _ = await inbox.last_without_gap(run.uid)
            self._spawn(f"inbox:{run.uid}", self._catch_up(run, solid))

    async def _catch_up(self, run: Run, solid: int) -> None:
        """Read from one event before the gap, to see that it is still the same run."""
        run.inbox_read_at, run.gap_since = time.monotonic(), None
        try:
            events = await run.city.inbox(run.run_id, max(solid - 1, 0))
            await self.runs.tell_time(run, parse((await run.city.run_state(run.run_id))["at"]))
        except CityError as error:
            if error.code == "RUN_NOT_FOUND":
                await handlers.finish_run(self.runs, run.uid, None, "The city does not know this run any more.")
            return
        except CityUncertain:
            return
        added, ours = await inbox.catch_up(run.uid, events, solid or None)
        if not ours:
            await handlers.finish_run(self.runs, run.uid, None, "The city now plays another run under this name.")
        elif added:
            log.info("%s: %d event(s) from the inbox", run.uid, added)

    async def _check_library(self) -> None:
        """Which cities answer, and do they have documents that we have not compiled?"""
        for name, city in self.runs.cities.items():
            try:
                found = await city.library()
                log.info("connection %s works: %d documents", name, len(found))
                await self.library.compile_new(city, found)
            except (CityError, CityUncertain) as error:
                log.warning("connection %s does not answer: %s", name, error)
