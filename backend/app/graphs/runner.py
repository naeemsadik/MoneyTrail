"""Starts graph runs, and picks up the ones that a crash cut short."""
import logging

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import settings
from app.graphs import case as case_graph
from app.graphs import intake as intake_graph
from app.graphs.context import Context, Lookups
from app.graphs.nodes.closing import outcome_of, template
from app.graphs.nodes.state import Tick
from app.library.store import Library
from app.runtime.outbox import plan
from app.runtime.runs import Run, Runs
from app.store import db
from app.store.records import step

log = logging.getLogger("graphs")


class Graphs:
    def __init__(self, runs: Runs, library: Library):
        self._runs, self._library = runs, library
        self._lookups: dict[str, Lookups] = {}
        # The checkpointer needs its own settings: every checkpoint is committed by itself.
        self._pool = AsyncConnectionPool(
            settings.database_url, min_size=1, max_size=10, open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})

    async def start(self) -> None:
        await self._pool.open(wait=True, timeout=60)
        self._saver = AsyncPostgresSaver(self._pool)
        await self._saver.setup()
        self._intake = intake_graph.build(self._saver)
        self._ticks = {kind: case_graph.build(kind, self._saver) for kind in ("THEFT", "UNFREEZE")}

    async def stop(self) -> None:
        await self._pool.close()

    def _context(self, run: Run) -> Context:
        # City time moves in minutes, so a lookup stays good for a small part of one.
        lookups = self._lookups.setdefault(run.uid, Lookups(seconds=min(run.clock.seconds_per_minute * 0.5, 10)))
        return Context(run, self._library, lookups)

    async def _run(self, graph, thread: str, start: dict, run: Run) -> None:
        """Each run has its own thread. After a crash, the nodes that finished are not repeated."""
        config = {"configurable": {"thread_id": thread}, "recursion_limit": 40}
        begun = (await graph.aget_state(config)).values
        await graph.ainvoke(None if begun else start, config, context=self._context(run), durability="sync")
        await self._saver.adelete_thread(thread)

    async def intake(self, run: Run, event: dict) -> None:
        await self._run(self._intake, f"{run.uid}:event:{event['n']}", {"event": event}, run)
        await db.run("UPDATE events SET status = 'DONE' WHERE run_uid = %s AND n = %s", run.uid, event["n"])

    async def tick(self, run: Run, case_uid: str) -> None:
        """One wake-up of one case. An unfinished tick is continued; otherwise a new one begins."""
        for seen in await db.rows("SELECT account_id FROM watches WHERE case_uid = %s", case_uid):
            self._context(run).lookups.forget(seen["account_id"])
        case = await db.row("SELECT kind, tick_thread, tick_no FROM cases WHERE case_uid = %s", case_uid)
        if case["tick_thread"] is None:
            case = await db.row(
                "UPDATE cases SET dirty = false, tick_no = tick_no + 1, tick_thread = case_uid || ':' || (tick_no + 1)"
                " WHERE case_uid = %s AND status <> 'CLOSED' RETURNING kind, tick_thread, tick_no", case_uid)
            if case is None:
                return
        start = {"case_uid": case_uid, "tick_no": case["tick_no"]}
        await self._run(self._ticks[case["kind"]], case["tick_thread"], start, run)

    async def close_after_failures(self, run: Run, case_uid: str) -> None:
        """The case cannot be worked on. Close it honestly, from the record, without the model."""
        case = await db.row("SELECT * FROM cases WHERE case_uid = %s", case_uid)
        amounts = {"stolen": 0, "frozen": 0, "temporary": 0, "lost": 0, "returned": 0, "unseen": 0, "moving": 0}
        amounts |= case["summary"].get("amounts") or {}
        freezes = await db.rows("SELECT * FROM freezes WHERE run_uid = %s AND (case_uid = %s OR account_id = %s)"
                                " AND status IN ('ACTIVE', 'UNDER_REVIEW')", run.uid, case_uid, case["subject_account"])
        state = Tick(case=case, case_uid=case_uid, disputed=[{"ref": r} for r in case["disputed"]], freezes=freezes,
                     verdict=case["verdict"] or {"case_verdict": "unsure", "signs_of_theft": False})
        outcome = outcome_of(state, amounts)
        async with db.tx() as conn:
            row = await plan(conn, run, case_uid, "CLOSE", "case", "close:after-failures",
                             {"outcome": outcome, **template(state, amounts), "evidence": case["disputed"]})
            if row:
                await step(conn, run.uid, case_uid, run.now(), "ACTION", f"Close the case: {outcome}", outbox_id=row,
                           reason="Working on this case failed three times, so it is closed with what is known.")

    async def rule_change(self, run: Run, event: dict) -> None:
        """One bank changed a rule in this run. Every open case that concerns the bank looks again."""
        async with db.tx() as conn:
            await conn.execute("UPDATE freezes SET status = 'UNDER_REVIEW', updated_at = now()"
                               " WHERE run_uid = %s AND freeze_id = ANY(%s)", (run.uid, event["freezes_under_review"]))
        await self._library.change_rule(run, event)
        async with db.tx() as conn:
            open_cases = await (await conn.execute(
                "UPDATE cases c SET dirty = true FROM case_banks b WHERE b.case_uid = c.case_uid AND b.bank = %s"
                " AND c.run_uid = %s AND c.status <> 'CLOSED' RETURNING c.case_uid", (event["bank"], run.uid))).fetchall()
            for case in open_cases:
                mine = await (await conn.execute("SELECT freeze_id FROM freezes WHERE case_uid = %s AND status = 'UNDER_REVIEW'",
                                                 (case["case_uid"],))).fetchall()
                await step(conn, run.uid, case["case_uid"], run.now(), "RULE_CHANGE", "The bank changed a rule",
                           bank=event["bank"], documents=[event["withdrawn"], event["document"]["id"]],
                           result=f"{len(mine)} of our freezes must meet the new rule",
                           reason=f"{event['withdrawn']} is withdrawn. {event['document']['id']} applies from now on.")
            await conn.execute("UPDATE events SET status = 'DONE' WHERE run_uid = %s AND n = %s", (run.uid, event["n"]))
