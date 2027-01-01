"""Everything we ask the city to do goes through here, and nothing is done twice.

A row is committed before the call is sent. Its key is built from what the action is for, so a
repeated graph node meets the unique constraint instead of sending a second freeze.

    PLANNED -> SENDING -> SENT -> DONE | REFUSED
                  |-> UNCERTAIN (no answer, or we died here): find out first, then adopt or resend
                  |-> PLANNED   (bank down: it did not happen, try again later)
                  |-> FAILED    (it cannot be sent)
"""
import asyncio
import hashlib
import logging
from datetime import timedelta
from typing import Awaitable, Callable

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.city.clock import minutes, parse
from app.city.client import CityError, CityUncertain
from app.core.ids import bank_of
from app.runtime.runs import Run
from app.store import db
from app.store.records import failure, settle_failures, step

log = logging.getLogger("outbox")

# City minutes from the API description. Used only until the city tells us `ready_at`.
TAKES = {"WATCH_ACCOUNT": 1, "ASK_CALLER": 5, "REQUEST_FREEZE": 6, "CONFIRM_FREEZE": 3, "RELEASE_FREEZE": 2,
         "ESCALATE": 8, "SEND_CODE": 1, "LIST_REQUESTS": 1, "CLOSE": 0}
# Sending these twice does no harm, so an unclear answer is settled by sending the same key again.
HARMLESS = {"WATCH_ACCOUNT", "ASK_CALLER", "SEND_CODE", "LIST_REQUESTS", "ESCALATE"}
OPEN = ("PLANNED", "SENDING", "SENT", "UNCERTAIN")    # on its way, or perhaps on its way
TITLES = {"WATCH_ACCOUNT": "Watch {}", "ASK_CALLER": "Ask the caller: {}", "REQUEST_FREEZE": "Request a freeze on {}",
          "CONFIRM_FREEZE": "Confirm freeze {}", "RELEASE_FREEZE": "Release freeze {}",
          "ESCALATE": "Ask for approval on {}", "SEND_CODE": "Send a one-time code for {}",
          "LIST_REQUESTS": "List our freeze requests", "CLOSE": "Close the case"}


def title_of(type: str, target: str) -> str:
    return TITLES[type].format(target.lower().replace("_", " ") if type == "ASK_CALLER" else target)


def idem_key(run_uid: str, case_uid: str, type: str, target: str, purpose: str) -> str:
    return "gh-" + hashlib.sha256(f"{run_uid}|{case_uid}|{type}|{target}|{purpose}".encode()).hexdigest()[:40]


async def plan(
    conn: AsyncConnection, run: Run, case_uid: str, type: str, target: str, purpose: str, body: dict
) -> int | None:
    """Write the intention down. None means it was already planned, so there is nothing to do."""
    made = await (await conn.execute(
        "INSERT INTO outbox (run_uid, case_uid, type, target, purpose, body, idem_key, city_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (idem_key) DO NOTHING RETURNING id",
        (run.uid, case_uid, type, target, purpose, Jsonb(body), idem_key(run.uid, case_uid, type, target, purpose),
         run.now()))).fetchone()
    return made["id"] if made else None


class Outbox:
    def __init__(self, on_change: Callable[[], None], on_result: Callable[[Run, dict, dict], Awaitable[None]]):
        self._on_change = on_change    # a case became dirty
        self._on_result = on_result    # a finished action, to be applied
        self._busy: set[int] = set()
        self._opening: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    async def work(self, run: Run) -> None:
        """Start whatever is due. Every row is handled in its own task, so one slow bank holds up nobody."""
        due = await db.rows(
            "SELECT o.*, c.city_case_id FROM outbox o JOIN cases c USING (case_uid) WHERE o.run_uid = %s"
            " AND ((o.status IN ('PLANNED', 'UNCERTAIN') AND o.next_try_at <= now())"
            "   OR (o.status = 'SENT' AND o.next_try_at <= now() AND o.ready_at < %s))"
            " ORDER BY o.id", run.uid, run.now() - minutes(1))
        for row in due:
            if row["id"] in self._busy:
                continue
            self._busy.add(row["id"])
            handler = {"PLANNED": self._send, "UNCERTAIN": self._settle, "SENT": self._overdue}[row["status"]]
            task = asyncio.create_task(self._guard(handler, run, row))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _guard(self, handler, run: Run, row: dict) -> None:
        try:
            await handler(run, row)
        except Exception as error:
            log.exception("outbox row %s", row["id"])
            await failure(f"outbox:{row['id']}", type(error).__name__, str(error), run.uid, row["case_uid"])
            await self._later(row, 3)
        finally:
            self._busy.discard(row["id"])

    async def _later(self, row: dict, seconds: float) -> None:
        await db.run("UPDATE outbox SET next_try_at = now() + %s WHERE id = %s", timedelta(seconds=seconds), row["id"])

    # --- sending ----------------------------------------------------------------------------

    async def _send(self, run: Run, row: dict) -> None:
        if not await self._can_still_finish(run, row):
            return await self._give_up(run, row, "TOO_LATE", "It could not have finished before the run ends.")
        case_id = row["city_case_id"] or await self._open_city_case(run, row["case_uid"])
        # From this commit on, a crash means "it may have been sent".
        claimed = await db.run("UPDATE outbox SET status = 'SENDING', attempts = attempts + 1"
                               " WHERE id = %s AND status = 'PLANNED'", row["id"])
        if not claimed:
            return
        row["attempts"] += 1
        await self._call(run, row, case_id)

    async def _call(self, run: Run, row: dict, case_id: str) -> None:
        try:
            if row["type"] == "CLOSE":
                await run.city.close_case(run.run_id, case_id, row["body"])
                return await self._finished(run, row, {"status": "ACCEPTED"})
            # Fields that start with "_" are our own notes, not part of the request.
            body = {k: v for k, v in row["body"].items() if not k.startswith("_")}
            answer = await run.city.act(run.run_id, case_id, body, row["idem_key"])
        except CityUncertain as error:
            return await self._uncertain(run, row, str(error))
        except CityError as error:
            return await self._refused_to_take(run, row, error)
        await self._adopt(run, row, answer["action_id"], answer["ready_at"])
        await settle_failures(run.uid, f"outbox:{row['id']}", f"Sent on try {row['attempts']}")
        earlier = await db.rows("SELECT id FROM outbox WHERE case_uid = %s AND type = %s AND target = %s AND id < %s"
                                " AND status = 'FAILED'", row["case_uid"], row["type"], row["target"], row["id"])
        for failed in earlier:
            await settle_failures(run.uid, f"outbox:{failed['id']}", "A new request went through later")

    async def _adopt(self, run: Run, row: dict, action_id: str, ready_at: str) -> None:
        await db.run("UPDATE outbox SET status = 'SENT', action_id = %s, ready_at = %s, error = NULL,"
                     " next_try_at = now() WHERE id = %s", action_id, parse(ready_at), row["id"])
        self._on_change()

    async def _refused_to_take(self, run: Run, row: dict, error: CityError) -> None:
        if row["type"] == "CLOSE" and error.code == "CASE_CLOSED":
            return await self._finished(run, row, {"status": "ACCEPTED"})
        if error.status == 503:  # it did not happen, so it is safe to try again
            await failure(f"outbox:{row['id']}", error.code, f"{row['type']} {row['target']}: {error.message}",
                          run.uid, row["case_uid"])
            if row["type"] == "REQUEST_FREEZE":
                # The money may have moved meanwhile. Let the case look again before the next try.
                await self._close_row(run, row, "FAILED", error.code, quiet=True)
                return
            wait = min(2.0 ** row["attempts"], 20.0)
            await db.run("UPDATE outbox SET status = 'PLANNED', error = %s, next_try_at = now() + %s WHERE id = %s",
                         error.code, timedelta(seconds=wait), row["id"])
            return
        if error.code == "KEY_REUSED":
            log.error("KEY_REUSED on outbox row %s: this is our bug", row["id"])
        await self._give_up(run, row, error.code, error.message)

    async def _give_up(self, run: Run, row: dict, code: str, message: str) -> None:
        await failure(f"outbox:{row['id']}", code, f"{row['type']} {row['target']}: {message}", run.uid, row["case_uid"])
        await self._close_row(run, row, "FAILED", code, message)

    async def _close_row(self, run: Run, row: dict, status: str, code: str, message: str = "", quiet: bool = False) -> None:
        async with db.tx() as conn:
            await conn.execute("UPDATE outbox SET status = %s, error = %s WHERE id = %s", (status, code, row["id"]))
            await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (row["case_uid"],))
            title = title_of(row["type"], row["target"])
            await step(conn, run.uid, row["case_uid"], run.now(), "ACTION_FAILED", title, result=code,
                       reason="The bank is down. We look at the money again and try again." if quiet else message,
                       account=self._account(row), outbox_id=row["id"])
        self._on_change()

    async def _open_city_case(self, run: Run, case_uid: str) -> str:
        """The first requests of a case leave together, and only one of them opens it."""
        async with self._opening.setdefault(case_uid, asyncio.Lock()):
            case = await db.row("SELECT city_case_id FROM cases WHERE case_uid = %s", case_uid)
            return case["city_case_id"] or await self._open_now(run, case_uid)

    async def _open_now(self, run: Run, case_uid: str) -> str:
        """Safe to repeat: a message that is already in a case tells us which case it is."""
        found = await db.rows("SELECT message_id, in_city_case FROM messages WHERE run_uid = %s AND case_uid = %s"
                              " ORDER BY city_at, message_id", run.uid, case_uid)
        case_id = await run.city.open_case(run.run_id, [m["message_id"] for m in found])
        async with db.tx() as conn:
            await conn.execute("UPDATE cases SET city_case_id = %s, opened_at = coalesce(opened_at, %s)"
                               " WHERE case_uid = %s", (case_id, run.now(), case_uid))
            await conn.execute("UPDATE messages SET in_city_case = true WHERE run_uid = %s AND message_id = ANY(%s)",
                               (run.uid, [m["message_id"] for m in found]))
        return case_id

    async def _can_still_finish(self, run: Run, row: dict) -> bool:
        return run.minutes_left() > TAKES[row["type"]]

    # --- finding out what happened ----------------------------------------------------------

    async def _uncertain(self, run: Run, row: dict, message: str) -> None:
        await failure(f"outbox:{row['id']}", "BANK_TIMEOUT", message, run.uid, row["case_uid"])
        async with db.tx() as conn:
            await conn.execute("UPDATE outbox SET status = 'UNCERTAIN', error = 'BANK_TIMEOUT', next_try_at = now()"
                               " WHERE id = %s", (row["id"],))
            await step(conn, run.uid, row["case_uid"], run.now(), "ACTION_UNCERTAIN",
                       title_of(row["type"], row["target"]), result="no answer",
                       reason="The bank did not answer, so it may have worked. We check before we send it again.",
                       account=self._account(row), outbox_id=row["id"])
        self._on_change()

    async def _settle(self, run: Run, row: dict) -> None:
        """Did it happen? Adopt it if so. Only if we can see that it did not, send the same key again."""
        state = await run.city.run_state(run.run_id)
        case = next((c for c in state["cases"] if c["case_id"] == row["city_case_id"]), None)
        if row["type"] == "CLOSE" and case and case["closed_at"]:
            return await self._finished(run, row, {"status": "ACCEPTED"})
        if row["type"] not in HARMLESS and row["type"] != "CLOSE":
            action = await self._find_unknown_action(run, row, case)
            if action:
                await self._adopt(run, row, action["action_id"], action["ready_at"])
                return await self._note_settled(run, row, f"It had worked: {action['action_id']}")
            if row["type"] == "REQUEST_FREEZE" and not await self._bank_list_checked(run, row):
                return await self._later(row, run.clock.seconds_per_minute / 2)
            done = await self._freeze_already_changed(run, row)
            if done:
                await self._finished(run, row, done)
                return await self._note_settled(run, row, "It had worked: the freeze shows it")
        if not await self._can_still_finish(run, row):
            return await self._give_up(run, row, "TOO_LATE", "It could not have finished before the run ends.")
        await self._note_settled(run, row, "It had not worked, so the same request was sent again")
        case_id = row["city_case_id"] or await self._open_city_case(run, row["case_uid"])
        await db.run("UPDATE outbox SET status = 'SENDING', attempts = attempts + 1 WHERE id = %s", row["id"])
        row["attempts"] += 1
        await self._call(run, row, case_id)

    async def _find_unknown_action(self, run: Run, row: dict, case: dict | None) -> dict | None:
        """An action in the city's file that we have no row for, of the right type and target."""
        known = {r["action_id"] for r in await db.rows(
            "SELECT action_id FROM outbox WHERE run_uid = %s AND action_id IS NOT NULL", run.uid)}
        rivals = await db.rows("SELECT id FROM outbox WHERE case_uid = %s AND type = %s AND status = 'UNCERTAIN'",
                               row["case_uid"], row["type"])
        for action_id in (case or {}).get("action_ids", []):
            if action_id in known:
                continue
            action = await run.city.action(run.run_id, action_id)
            if action["type"] != row["type"]:
                continue
            if len(rivals) == 1 or await self._same_target(run, row, action):
                return action
        return None

    async def _same_target(self, run: Run, row: dict, action: dict) -> bool:
        freeze_id = (action.get("result") or {}).get("freeze_id")
        if not freeze_id:
            return False
        return row["target"] in (freeze_id, (await run.city.freeze(run.run_id, freeze_id))["account_id"])

    async def _bank_list_checked(self, run: Run, row: dict) -> bool:
        """Ask the bank for our requests in this case. True once its answer is here and had no match.

        After a timeout the city never sends the result of a request, so a pending one is asked for again."""
        purpose = f"settle:{row['id']}:{row['attempts']}:"
        listings = await db.rows("SELECT * FROM outbox WHERE case_uid = %s AND type = 'LIST_REQUESTS'"
                                 " AND purpose LIKE %s ORDER BY id", row["case_uid"], purpose + "%")

        async def ask_again() -> bool:
            async with db.tx() as conn:
                await plan(conn, run, row["case_uid"], "LIST_REQUESTS", row["target"], f"{purpose}{len(listings) + 1}",
                           {"type": "LIST_REQUESTS"})
            self._on_change()
            return False

        if not listings:
            return await ask_again()
        listing = listings[-1]
        if listing["status"] == "FAILED":
            return True
        if listing["status"] != "DONE":
            return False
        match = next((r for r in listing["result"]["requests"]
                      if r["account_id"] == row["target"] and r["amount"] == row["body"]["amount"]
                      and parse(r["sent_at"]) >= row["city_at"] - minutes(1)), None)
        if match is None:
            return True
        if match["status"] == "PENDING":
            # It did work. Look again when the result should be there, and then every minute.
            due = max(parse(match["sent_at"]) + minutes(TAKES["REQUEST_FREEZE"]), listing["ready_at"] + minutes(1))
            return await ask_again() if run.now() >= due else False
        await self._finished(run, row, {k: v for k, v in match.items() if k not in ("sent_at", "account_id", "basis")})
        await self._note_settled(run, row, "It had worked: the bank lists the request")
        return False

    async def _freeze_already_changed(self, run: Run, row: dict) -> dict | None:
        if row["type"] not in ("CONFIRM_FREEZE", "RELEASE_FREEZE"):
            return None
        freeze = await run.city.freeze(run.run_id, row["target"])
        if row["type"] == "RELEASE_FREEZE" and freeze["status"] == "RELEASED":
            return {"status": "ACCEPTED", "freeze_id": row["target"]}
        if row["type"] == "CONFIRM_FREEZE" and freeze["kind"] == "PERMANENT" and freeze["status"] == "ACTIVE":
            return {"status": "ACCEPTED", "freeze_id": row["target"], "kind": "PERMANENT"}
        return None

    async def _note_settled(self, run: Run, row: dict, how: str) -> None:
        await settle_failures(run.uid, f"outbox:{row['id']}", how)
        async with db.tx() as conn:
            await step(conn, run.uid, row["case_uid"], run.now(), "ACTION_SETTLED",
                       title_of(row["type"], row["target"]), result=how, account=self._account(row),
                       outbox_id=row["id"])

    async def _overdue(self, run: Run, row: dict) -> None:
        """The result should have come as an event. Read it ourselves."""
        action = await run.city.action(run.run_id, row["action_id"])
        if action["result"] is None:
            return await self._later(row, run.clock.seconds_per_minute)
        await self._finished(run, row, action["result"])

    async def _finished(self, run: Run, row: dict, result: dict) -> None:
        if result.get("reason") == "FREEZE_ENDED":   # perhaps our own first try ended it, and we never heard
            result = await self._freeze_already_changed(run, row) or result
        await self._on_result(run, row, result)
        self._on_change()

    @staticmethod
    def _account(row: dict) -> str | None:
        return row["target"] if bank_of(row["target"]) else None


async def after_restart() -> None:
    """A row that was being sent when we died may have arrived. Find out before sending again."""
    await db.run("UPDATE outbox SET status = 'UNCERTAIN', error = 'RESTARTED', next_try_at = now()"
                 " WHERE status = 'SENDING'")


