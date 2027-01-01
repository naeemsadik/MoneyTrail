"""First node of a tick: everything we know about the case, from the tables."""
import asyncio

from langgraph.runtime import Runtime

from app.graphs.context import Context
from app.graphs.nodes.state import Tick
from app.library.compile import read_pdf
from app.llm.client import About, LLMDown
from app.store import db


async def load(state: Tick, runtime: Runtime[Context]) -> Tick:
    run, case_uid = runtime.context.run, state["case_uid"]
    case = await db.row("SELECT * FROM cases WHERE case_uid = %s", case_uid)
    messages, actions, watches, others, corrections = await asyncio.gather(
        db.rows("SELECT * FROM messages WHERE run_uid = %s AND case_uid = %s ORDER BY city_at, message_id", run.uid, case_uid),
        db.rows("SELECT id, type, target, purpose, body, status, action_id, ready_at, result, error, city_at, created_at"
                " FROM outbox WHERE case_uid = %s ORDER BY id", case_uid),
        db.rows("SELECT account_id, ends_at FROM watches WHERE case_uid = %s", case_uid),
        db.rows("SELECT case_uid, kind, status, customer_id, subject_account, disputed, verdict, trace FROM cases"
                " WHERE run_uid = %s AND case_uid <> %s", run.uid, case_uid),
        db.rows("SELECT id, case_kind, signals, text FROM corrections WHERE bank = %s ORDER BY id DESC LIMIT 30", case["bank"]))
    freezes = await db.rows(
        "SELECT * FROM freezes WHERE run_uid = %s AND (case_uid = %s OR account_id = %s)"
        " AND status IN ('STARTING', 'ACTIVE', 'UNDER_REVIEW')",
        run.uid, case_uid, case["subject_account"] if case["kind"] == "UNFREEZE" else None)
    ended = await db.rows("SELECT * FROM freezes WHERE run_uid = %s AND case_uid = %s AND status IN ('LAPSED', 'RELEASED')",
                          run.uid, case_uid)
    owners = [o for o in others if o["kind"] == "UNFREEZE"]
    for owner in owners:       # what the owners of accounts on the trail say, for a theft case to weigh
        said = await db.rows(
            "SELECT text FROM messages WHERE run_uid = %s AND case_uid = %s UNION ALL"
            " SELECT text FROM evidence WHERE case_uid = %s AND text IS NOT NULL", run.uid, owner["case_uid"], owner["case_uid"])
        owner["said"] = [s["text"] for s in said]
    return Tick(
        case=_plain(case), messages=_plain(messages), actions=_plain(actions), watches=_plain(watches),
        others=_plain(others), corrections=_plain(corrections), freezes=_plain(freezes),
        ended_freezes=_plain(ended),
        evidence=_plain(await _read_evidence(runtime.context, case_uid)),
        extra=[], more_disputed=[], extra_rounds=0, notes=[], decisions=[], planned=[], assessed=False,
        accounts={}, listings={}, disputed=[], signals={}, closing={})


async def _read_evidence(ctx: Context, case_uid: str) -> list[dict]:
    """Read files that nobody has read yet. If the model is down, the file waits for the next tick."""
    found = await db.rows("SELECT * FROM evidence WHERE case_uid = %s ORDER BY city_at, evidence_id", case_uid)
    unread = [e for e in found if e["kind"] == "FILE" and e["read_at"] is None]

    async def read(file: dict) -> None:
        data = await ctx.run.city.download(ctx.run.run_id, file["url"])
        try:
            seen = await read_pdf(data, About("read file", ctx.run.uid, case_uid))
        except LLMDown:
            return
        file["text"] = seen.text if not seen.document_kind else f"[{seen.document_kind}]\n{seen.text}"
        await db.run("UPDATE evidence SET text = %s, read_at = now() WHERE run_uid = %s AND evidence_id = %s",
                     file["text"], ctx.run.uid, file["evidence_id"])

    await asyncio.gather(*(read(f) for f in unread))
    return found


def _plain(value):
    """Times as text, so the checkpoint holds plain JSON only."""
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value.isoformat() if hasattr(value, "isoformat") else value
