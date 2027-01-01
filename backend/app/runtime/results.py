"""What a finished action changes. The event and our own check may both bring it: it counts once."""
from datetime import datetime, timedelta

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.city.clock import minutes, parse
from app.core.ids import bank_of
from app.privacy import codes_in
from app.runtime.outbox import title_of
from app.runtime.runs import Run
from app.store import db
from app.store.records import step

# Used only when the rule row does not say how long a temporary freeze lasts.
DEFAULT_TEMPORARY_MINUTES = 30


async def apply(run: Run, row: dict, result: dict) -> None:
    """Store the result, its effect and its step in one transaction, and wake the case."""
    async with db.tx() as conn:
        current = await (await conn.execute("SELECT status FROM outbox WHERE id = %s FOR UPDATE", (row["id"],))).fetchone()
        if current["status"] in ("DONE", "REFUSED"):
            return
        refused = result.get("status") in ("REJECTED", "REFUSED")
        result = await _EFFECTS[row["type"]](conn, run, row, result) or result
        await conn.execute("UPDATE outbox SET status = %s, result = %s, error = %s WHERE id = %s",
                           ("REFUSED" if refused else "DONE", Jsonb(result), result.get("reason"), row["id"]))
        await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (row["case_uid"],))


async def _note(conn: AsyncConnection, run: Run, row: dict, result: str, **more) -> None:
    account = row["target"] if bank_of(row["target"]) else None
    await step(conn, run.uid, row["case_uid"], run.now(), "RESULT", title_of(row["type"], row["target"]),
               result=result, account=more.pop("account", account), outbox_id=row["id"], **more)


async def _watch(conn, run, row, result):
    await conn.execute(
        "INSERT INTO watches (run_uid, case_uid, account_id, ends_at) VALUES (%s, %s, %s, %s)"
        " ON CONFLICT (case_uid, account_id) DO UPDATE SET ends_at = excluded.ends_at",
        (run.uid, row["case_uid"], row["target"], parse(result["ends_at"])))
    await _note(conn, run, row, f"watching until {parse(result['ends_at']):%H:%M}")


async def _ask(conn, run, row, result):
    """An answer is a claim. A one-time code is compared here and then forgotten."""
    status = result["status"]
    if status != "AVAILABLE":
        text = {"LATER": "the caller will send it later, perhaps", "NONE": "the caller does not have it"}[status]
        await _note(conn, run, row, text)
        return None
    if row["target"] == "ONE_TIME_CODE":
        result = {**result, "code_hashes": sorted(codes_in(result.get("text", ""))), "text": "[one-time code]"}
        await conn.execute("UPDATE events SET payload = jsonb_set(payload, '{result}', %s)"
                           " WHERE run_uid = %s AND payload->>'action_id' = %s",
                           (Jsonb(result), run.uid, row["action_id"]))
    await save_evidence(conn, run, row["case_uid"], row["target"], row["body"].get("message_id"), result, run.now())
    await _note(conn, run, row, "answered", evidence=[result["evidence_id"]],
                detail={"private": {"text": result["text"]}})
    return result


async def save_evidence(
    conn: AsyncConnection, run: Run, case_uid: str, info: str, message_id: str | None, answer: dict, at: datetime
) -> None:
    """One statement, and one row for each file that came with it."""
    await conn.execute(
        "INSERT INTO evidence (run_uid, evidence_id, case_uid, kind, info, message_id, text, city_at)"
        " VALUES (%s, %s, %s, 'STATEMENT', %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (run.uid, answer["evidence_id"], case_uid, info, message_id, answer.get("text", ""), at))
    await save_files(conn, run.uid, case_uid, info, message_id, answer.get("attachments") or [], at)


async def save_files(
    conn: AsyncConnection, run_uid: str, case_uid: str | None, info: str | None, message_id: str | None,
    files: list[dict], at: datetime,
) -> None:
    for file in files:
        await conn.execute(
            "INSERT INTO evidence (run_uid, evidence_id, case_uid, kind, info, message_id, url, city_at)"
            " VALUES (%s, %s, %s, 'FILE', %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (run_uid, file["id"], case_uid, info, message_id, file["url"], at))


async def _request_freeze(conn, run, row, result):
    if result["status"] == "REJECTED":
        return await _note(conn, run, row, f"refused: {result['reason']}", documents=[row["body"]["basis"]])
    lapses_at = None
    if result["kind"] == "TEMPORARY":
        lapses_at = run.now() + await _lasts(conn, row["body"])
    await conn.execute(
        "INSERT INTO freezes (run_uid, freeze_id, case_uid, account_id, bank, amount, kind, status, basis, lapses_at, active_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s, %s, %s)"
        " ON CONFLICT (run_uid, freeze_id) DO UPDATE SET kind = excluded.kind, status = 'ACTIVE',"
        " basis = excluded.basis, lapses_at = excluded.lapses_at, amount = excluded.amount,"
        " extended_at = excluded.active_at, updated_at = now()",
        (run.uid, result["freeze_id"], row["case_uid"], row["target"], bank_of(row["target"]), row["body"]["amount"],
         result["kind"], row["body"]["basis"], lapses_at, run.now()))
    await _note(conn, run, row, f"{row['body']['amount']:,} Tk frozen, {result['kind'].lower()}"
                + (", an earlier freeze was extended" if result.get("renewed") else ""),
                documents=[row["body"]["basis"]], evidence=row["body"]["evidence"], detail={"freeze_id": result["freeze_id"]})


async def _lasts(conn: AsyncConnection, body: dict) -> timedelta:
    """How long a temporary freeze lasts. What a bank really did counts more than what its document says."""
    written = minutes(body.get("_minutes") or DEFAULT_TEMPORARY_MINUTES)
    seen = await (await conn.execute(
        "SELECT min(ended_at - coalesce(extended_at, active_at)) AS time FROM freezes f"
        " WHERE basis = %s AND kind = 'TEMPORARY' AND status = 'LAPSED' AND NOT EXISTS (SELECT 1 FROM run_documents d"
        " WHERE d.run_uid = f.run_uid AND d.doc_id = f.basis AND d.withdrawn_at IS NOT NULL)", (body["basis"],))).fetchone()
    return min(seen["time"] or written, written)


async def _freeze_row(conn, run, freeze_id) -> dict | None:
    return await (await conn.execute("SELECT * FROM freezes WHERE run_uid = %s AND freeze_id = %s",
                                     (run.uid, freeze_id))).fetchone()


async def _confirm_freeze(conn, run, row, result):
    freeze = await _freeze_row(conn, run, row["target"])
    account = freeze["account_id"] if freeze else None
    if result["status"] == "REJECTED":
        return await _note(conn, run, row, f"refused: {result['reason']}", account=account,
                           documents=[row["body"]["basis"]])
    await conn.execute("UPDATE freezes SET kind = 'PERMANENT', status = 'ACTIVE', basis = %s, lapses_at = NULL,"
                       " updated_at = now() WHERE run_uid = %s AND freeze_id = %s",
                       (row["body"]["basis"], run.uid, row["target"]))
    await _note(conn, run, row, "the freeze is now permanent", account=account,
                documents=[row["body"]["basis"]], evidence=row["body"]["evidence"])


async def _release_freeze(conn, run, row, result):
    freeze = await _freeze_row(conn, run, row["target"])
    account = freeze["account_id"] if freeze else None
    if result["status"] == "REJECTED":
        return await _note(conn, run, row, f"refused: {result['reason']}", account=account)
    await conn.execute("UPDATE freezes SET status = 'RELEASED', lapses_at = NULL, ended_at = %s, updated_at = now()"
                       " WHERE run_uid = %s AND freeze_id = %s", (run.now(), run.uid, row["target"]))
    await _note(conn, run, row, "the money is free again", account=account, evidence=row["body"]["evidence"])


async def _escalate(conn, run, row, result):
    if result["status"] == "REFUSED":
        return await _note(conn, run, row, f"refused: {result.get('reason', 'no reason given')}")
    await conn.execute(
        "INSERT INTO evidence (run_uid, evidence_id, case_uid, kind, account_id, amount, city_at)"
        " VALUES (%s, %s, %s, 'APPROVAL', %s, %s, %s) ON CONFLICT DO NOTHING",
        (run.uid, result["evidence_id"], row["case_uid"], row["target"], row["body"]["amount"], run.now()))
    await _note(conn, run, row, f"approved for {row['body']['amount']:,} Tk", evidence=[result["evidence_id"]])


async def _send_code(conn, run, row, result):
    await _note(conn, run, row, "a code went to the phone registered on the account")


async def _list_requests(conn, run, row, result):
    await _note(conn, run, row, f"the banks list {len(result['requests'])} request(s) in this case")


async def _close(conn, run, row, result):
    body = row["body"]
    await conn.execute(
        "UPDATE cases SET status = 'CLOSED', closed_at = %s, outcome = %s, message_to_caller = %s,"
        " report_to_bank = %s WHERE case_uid = %s",
        (run.now(), body["outcome"], body["message_to_caller"], body["report_to_bank"], row["case_uid"]))
    await conn.execute("DELETE FROM timers WHERE case_uid = %s", (row["case_uid"],))
    await _note(conn, run, row, body["outcome"], evidence=body["evidence"])


_EFFECTS = {
    "WATCH_ACCOUNT": _watch, "ASK_CALLER": _ask, "REQUEST_FREEZE": _request_freeze, "CONFIRM_FREEZE": _confirm_freeze,
    "RELEASE_FREEZE": _release_freeze, "ESCALATE": _escalate, "SEND_CODE": _send_code,
    "LIST_REQUESTS": _list_requests, "CLOSE": _close,
}
