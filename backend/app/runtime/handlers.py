"""What each kind of event does. Each handler leaves the database in the new state and returns.

A handler marks cases dirty in its own transaction. That mark is durable, so once an event is
DONE its case tick is certain to follow, even if the process dies in between.
"""
import asyncio
import logging
from datetime import timedelta

from psycopg.types.json import Jsonb

from app.city.client import CityError, CityUncertain
from app.city.clock import parse
from app.runtime import results
from app.runtime.runs import Run, Runs
from app.store import db
from app.store.records import failure, settle_failures, step

log = logging.getLogger("handlers")


class NotYet(Exception):
    """The event is fine, but something it refers to has not been written yet. Try again soon."""


async def _done(conn, run: Run, event: dict) -> None:
    await conn.execute("UPDATE events SET status = 'DONE' WHERE run_uid = %s AND n = %s", (run.uid, event["n"]))


async def bank_joined(run: Run, event: dict) -> None:
    """Send the token back until it works: the clock starts only when every bank is connected."""
    bank = event["bank"]
    found = await db.row("SELECT token, connected_at FROM run_banks WHERE run_uid = %s AND bank = %s", run.uid, bank)
    wait = 0.5
    while found["connected_at"] is None:
        try:
            await run.city.connect(run.run_id, bank, found["token"])
            break
        except (CityUncertain, CityError) as error:
            if isinstance(error, CityError) and error.status < 500:
                if error.code != "RUN_FINISHED":
                    await failure("connect", error.code, f"{bank}: {error.message}", run.uid)
                break
            await failure("connect", "RETRYING", f"{bank}: {error}", run.uid)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 5)
    async with db.tx() as conn:
        await conn.execute("UPDATE run_banks SET connected_at = coalesce(connected_at, now()), token = NULL"
                           " WHERE run_uid = %s AND bank = %s", (run.uid, bank))
        await _done(conn, run, event)
    run.connected.add(bank)
    await settle_failures(run.uid, "connect", "Connected on a later try")


async def action_result(run: Run, event: dict) -> None:
    row = await db.row("SELECT * FROM outbox WHERE run_uid = %s AND action_id = %s", run.uid, event["action_id"])
    if row is None:
        # The result overtook our own note of the action, or the call that started it got no answer.
        raise NotYet(f"action {event['action_id']}")
    await results.apply(run, row, event["result"])
    async with db.tx() as conn:
        await _done(conn, run, event)


async def caller_update(run: Run, event: dict) -> None:
    async with db.tx() as conn:
        message = await (await conn.execute(
            "SELECT case_uid FROM messages WHERE run_uid = %s AND message_id = %s", (run.uid, event["message_id"]))).fetchone()
        if message is None or message["case_uid"] is None:
            raise NotYet(f"message {event['message_id']}")
        case_uid = message["case_uid"]
        await results.save_evidence(conn, run, case_uid, event["info"], event["message_id"], event, parse(event["at"]))
        if event["info"] == "ONE_TIME_CODE":
            await conn.execute(
                "UPDATE outbox SET result = %s WHERE case_uid = %s AND type = 'ASK_CALLER' AND target = 'ONE_TIME_CODE'",
                (Jsonb({"status": "AVAILABLE", "code_hashes": event.get("code_hashes", [])}), case_uid))
        await step(conn, run.uid, case_uid, parse(event["at"]), "CALLER_UPDATE", f"The caller sent: {event['info'].lower().replace('_', ' ')}",
                   evidence=[event["evidence_id"]] + [f["id"] for f in event.get("attachments") or []],
                   detail={"private": {"text": event["text"]}})
        await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (case_uid,))
        await _done(conn, run, event)


async def transfer_seen(run: Run, event: dict) -> None:
    """Money moved on a watched account. The next tick traces it again from the records."""
    moved, account = event["transfer"], event["account_id"]
    async with db.tx() as conn:
        watching = await (await conn.execute(
            "SELECT w.case_uid FROM watches w JOIN cases c USING (case_uid)"
            " WHERE w.run_uid = %s AND w.account_id = %s AND c.status <> 'CLOSED'", (run.uid, account))).fetchall()
        for case in watching:
            way = "left" if moved["dir"] == "OUT" else "arrived at"
            await step(conn, run.uid, case["case_uid"], parse(moved["at"]), "TRANSFER_SEEN",
                       f"{moved['amount']:,} Tk {way} {account}", account=account, evidence=[moved["ref"]],
                       result="in cash" if moved["other_bank"] == "CASH"
                       else f"{'to' if moved['dir'] == 'OUT' else 'from'} {moved['other_bank']}")
            await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (case["case_uid"],))
        await _done(conn, run, event)


async def freeze_lapsed(run: Run, event: dict) -> None:
    async with db.tx() as conn:
        changed = await (await conn.execute(
            "UPDATE freezes SET status = 'LAPSED', lapses_at = NULL, ended_at = %s, updated_at = now()"
            " WHERE run_uid = %s AND freeze_id = %s RETURNING case_uid", (parse(event["at"]), run.uid, event["freeze_id"]))).fetchone()
        if changed and changed["case_uid"]:
            await step(conn, run.uid, changed["case_uid"], parse(event["at"]), "FREEZE_LAPSED",
                       f"The temporary freeze on {event['account_id']} ended", account=event["account_id"],
                       result=f"{event['amount']:,} Tk can move again", reason="Nobody confirmed it in time.")
            await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (changed["case_uid"],))
        await _done(conn, run, event)


async def run_ended(runs: Runs, run: Run, event: dict) -> None:
    await finish_run(runs, run.uid, parse(event["at"]), "The run ended before this case was closed.")
    async with db.tx() as conn:
        await _done(conn, run, event)


async def finish_run(runs: Runs, run_uid: str, city_at, why: str) -> None:
    """Nothing can act in a run that is over. Cases that are still open say so honestly."""
    await runs.end(run_uid)
    async with db.tx() as conn:
        left = await (await conn.execute(
            "UPDATE cases SET status = 'CLOSED', dirty = false, tick_thread = NULL, closed_at = coalesce(%s, now())"
            " WHERE run_uid = %s AND status <> 'CLOSED' RETURNING case_uid", (city_at, run_uid))).fetchall()
        for case in left:
            if city_at:
                await step(conn, run_uid, case["case_uid"], city_at, "RUN_ENDED", "Not closed in time", reason=why)
        await conn.execute("UPDATE failures SET settled = 'The run ended before it was solved' WHERE run_uid = %s AND settled IS NULL",
                           (run_uid,))
        await conn.execute("DELETE FROM timers WHERE run_uid = %s", (run_uid,))
        await conn.execute("UPDATE outbox SET status = 'FAILED', error = 'RUN_ENDED'"
                           " WHERE run_uid = %s AND status IN ('PLANNED', 'SENDING', 'UNCERTAIN', 'SENT')", (run_uid,))
        await conn.execute("UPDATE events SET status = 'DONE', error = 'RUN_ENDED'"
                           " WHERE run_uid = %s AND status = 'NEW' AND kind <> 'RUN_ENDED'", (run_uid,))


async def put_off(run: Run, event: dict, attempts: int, error: str, give_up_after: int) -> None:
    """A failed event is tried again with growing waits. It never stops the events behind it."""
    if attempts >= give_up_after:
        await db.run("UPDATE events SET status = 'FAILED', error = %s WHERE run_uid = %s AND n = %s",
                     error, run.uid, event["n"])
        await failure("event", "GAVE_UP", f"{event['kind']} n={event['n']}: {error}", run.uid)
        return
    wait = timedelta(seconds=min(0.5 * 2**attempts, 15))
    await db.run("UPDATE events SET attempts = attempts + 1, error = %s, next_try_at = now() + %s"
                 " WHERE run_uid = %s AND n = %s", error, wait, run.uid, event["n"])
