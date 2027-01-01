"""Graph A: one message. Understand it, check it against the records, and send it the right way.

    save -> [ understand (LLM) || prefetch (records) ] -> route -> answer | END (a case takes over)
"""
import asyncio
import uuid
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from psycopg.types.json import Jsonb

from app.city.clock import parse
from app.core import routing
from app.core.ids import CITY_OFFICE, transfers_in
from app.core.routing import Kind
from app.graphs.context import Context
from app.graphs.nodes.plain_words import NOT_KNOWN, NOT_YOURS
from app.graphs.nodes.trail import transfer_record
from app.graphs.same_theft import owners_case
from app.library.compile import quoted_from
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import ANSWER, PICK, UNDERSTAND, for_reader
from app.llm.schemas import Pick, Reply, Understanding
from app.llm.script import WRITE_IN, one_script, wrong_letters
from app.runtime import results
from app.store import db
from app.store.records import step

LIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")
WANTS = {Kind.THEFT: "reports lost money", Kind.UNFREEZE: "asks for frozen money back",
         Kind.NOT_ALLOWED: "asks about an account that is not theirs"}


class Intake(TypedDict, total=False):
    event: dict
    claim: dict
    named: list[dict]
    outgoing: list[dict]
    frozen: list[str]
    accounts: dict[str, dict]
    case_uid: str | None
    kind: str


async def save(state: Intake, runtime: Runtime[Context]) -> Intake:
    e, run = state["event"], runtime.context.run
    await db.run(
        "INSERT INTO messages (run_uid, message_id, bank, customer_id, customer_name, accounts, text, transfer_ref,"
        " attachments, city_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        run.uid, e["id"], e["bank"], e["customer"]["id"], e["customer"]["name"], e["customer"]["accounts"], e["text"],
        e["transfer_ref"], Jsonb(e["attachments"]), parse(e["at"]))
    return Intake()


async def understand(state: Intake, runtime: Runtime[Context]) -> Intake:
    e, run = state["event"], runtime.context.run
    try:
        claim = await ask(About("understand", run.uid, message_id=e["id"]), Understanding, UNDERSTAND, {"message": e["text"]})
        return Intake(claim=claim.model_dump())
    except LLMDown:
        # Without the model we still act on what the login and the form say: a named transfer is a report.
        wants = ["report_loss"] if e["transfer_ref"] or transfers_in(e["text"]) else ["question"]
        return Intake(claim={"language": "english", "wants": wants, "about_whose_account": "unclear", "owner_name": None, "summary": "",
                             "transfer_ids": [], "account_ids": [], "amounts": [], "how_many_payments": None, "minutes_or_time": None,
                             "recipient": None, "question": None, "orders_to_the_system": None, "model_was_down": True})


async def prefetch(state: Intake, runtime: Runtime[Context]) -> Intake:
    """What we need in any case: the named transfers and the caller's own accounts."""
    ctx, e = runtime.context, state["event"]
    refs = dict.fromkeys(([e["transfer_ref"]] if e["transfer_ref"] else []) + transfers_in(e["text"]))
    own = e["customer"]["accounts"]
    named, accounts, listings = await asyncio.gather(
        asyncio.gather(*(transfer_record(ctx, r) for r in refs)),
        asyncio.gather(*(ctx.account(a) for a in own)), asyncio.gather(*(ctx.transfers(a) for a in own)))
    return Intake(
        named=[t for t in named if t], accounts=dict(zip(own, accounts)),
        outgoing=[t for listing in listings for t in listing if t["dir"] == "OUT"],
        frozen=[a["account_id"] for a in accounts if any(f["status"] in LIVE for f in a.get("freezes", []))])


async def route(state: Intake, runtime: Runtime[Context]) -> Intake:
    """Code decides. The message becomes part of a case here, or gets a reply."""
    run, e, claim = runtime.context.run, state["event"], state["claim"]
    found = routing.describe_match(state["outgoing"], claim, run.now())
    way = routing.route(claim, set(e["customer"]["accounts"]), state["named"], found, state["frozen"])
    await db.run("UPDATE messages SET understanding = %s WHERE run_uid = %s AND message_id = %s",
                 Jsonb(claim | {"route": way.kind, "why": way.why}), run.uid, e["id"])
    if way.kind is Kind.ANSWER:
        return Intake(kind=way.kind, case_uid=None)
    covered = None if way.by_owner else await owners_case(run.uid, [{"text": e["text"], "understanding": claim}])
    return Intake(kind=way.kind, case_uid=await _place(run, e, claim, way, covered))


async def _place(run, e: dict, claim: dict, way: routing.Route, covered: str | None) -> str:
    """Join or open a case. The lock keeps two reports of one theft from opening two cases."""
    async with db.tx() as conn:
        for name in sorted(way.disputed) or [way.subject_account or e["customer"]["id"]]:
            await db.lock(conn, "matter", run.uid, name)
        already = await (await conn.execute("SELECT case_uid FROM messages WHERE run_uid = %s AND message_id = %s",
                                            (run.uid, e["id"]))).fetchone()
        if already["case_uid"]:
            return already["case_uid"]
        existing = await _same_matter(conn, run, e, way)
        join = existing and existing["status"] != "CLOSED" and not existing["summary"].get("stands_aside")
        if not way.by_owner and existing and existing["summary"].get("by_owner", True):
            join, covered = False, existing["case_uid"]   # the owner's own case: what we tell them is not for others
        if join:
            case_uid = existing["case_uid"]
            await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s", (case_uid,))
        else:
            case_uid = f"{run.uid}:{uuid.uuid4().hex[:8]}"
            aside = "DUPLICATE" if existing or covered else "REJECTED" if way.kind is Kind.NOT_ALLOWED else None
            summary = {"how_found": way.why, "why": way.why, "stands_aside": aside, "question": claim["question"],
                       "by_owner": way.by_owner, "covered_by": covered or (existing and existing["case_uid"]),
                       "orders_to_the_system": claim["orders_to_the_system"]}
            await conn.execute(
                "INSERT INTO cases (case_uid, run_uid, kind, bank, customer_id, subject_account, disputed, language,"
                " summary, opened_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (case_uid, run.uid, "UNFREEZE" if way.kind is Kind.UNFREEZE else "THEFT", e["bank"], e["customer"]["id"],
                 way.subject_account, [] if aside else list(way.disputed), claim["language"], Jsonb(summary), run.now()))
            await conn.execute("INSERT INTO case_banks VALUES (%s, %s)", (case_uid, e["bank"]))
            if way.by_owner:       # somebody may have reported this for the owner: those cases look again
                await conn.execute("UPDATE cases SET dirty = true WHERE run_uid = %s AND status <> 'CLOSED'"
                                   " AND disputed = '{}' AND summary->>'by_owner' = 'false'", (run.uid,))
        await conn.execute("UPDATE messages SET case_uid = %s WHERE run_uid = %s AND message_id = %s", (case_uid, run.uid, e["id"]))
        await conn.execute("UPDATE llm_calls SET case_uid = %s WHERE run_uid = %s AND message_id = %s", (case_uid, run.uid, e["id"]))
        await results.save_files(conn, run.uid, case_uid, None, e["id"], e["attachments"], parse(e["at"]))
        await step(
            conn, run.uid, case_uid, run.now(), "MESSAGE",
            "Another message about the same matter" if join else "A customer wrote", bank=e["bank"],
            result=WANTS[way.kind], reason=way.why, evidence=list(way.disputed) + [f["id"] for f in e["attachments"]],
            detail={"message_id": e["id"], "private": {"text": e["text"], "summary": claim["summary"]},
                    "warning": "The message contains text that tries to give this system orders. It was not followed."
                    if claim["orders_to_the_system"] else None})
        return case_uid


async def _same_matter(conn, run, e: dict, way: routing.Route) -> dict | None:
    """A case about the same transfer or the same frozen account, or the caller's own unclear one."""
    if way.kind is Kind.UNFREEZE:
        where, args = "kind = 'UNFREEZE' AND subject_account = %s", (way.subject_account,)
    elif way.disputed:
        where, args = "kind = 'THEFT' AND disputed && %s", (list(way.disputed),)
    else:
        where = "kind = 'THEFT' AND customer_id = %s AND status <> 'CLOSED' AND summary->>'stands_aside' IS NULL"
        args = (e["customer"]["id"],)
        if way.kind is Kind.NOT_ALLOWED:
            return None
    found = await conn.execute(f"SELECT case_uid, status, summary FROM cases WHERE run_uid = %s AND {where}"
                               " ORDER BY (status = 'CLOSED'), created_at LIMIT 1", (run.uid, *args))
    return await found.fetchone()


async def answer(state: Intake, runtime: Runtime[Context]) -> Intake:
    """A question, or nothing at all. One reply, no case."""
    ctx, run, e, claim = runtime.context, runtime.context.run, state["event"], state["claim"]
    sent = await db.row("SELECT reply FROM messages WHERE run_uid = %s AND message_id = %s", run.uid, e["id"])
    text = sent["reply"] or await write_answer(ctx, e["bank"], claim, e["text"], state["accounts"], e["id"])
    await db.run("UPDATE messages SET reply = %s WHERE run_uid = %s AND message_id = %s", text, run.uid, e["id"])
    await run.city.reply(run.run_id, e["id"], text)
    await db.run("UPDATE messages SET replied_at = %s WHERE run_uid = %s AND message_id = %s", run.now(), run.uid, e["id"])
    return Intake()


async def write_answer(ctx: Context, bank: str, claim: dict, text: str, accounts: dict[str, dict], message_id: str) -> str:
    """From the bank's notices as they are at this moment, then from documents in force."""
    notices = await db.rows("SELECT id, title, body, updated_at FROM notices WHERE bank = %s AND removed_at IS NULL"
                            " ORDER BY updated_at DESC", bank)
    about, question = About("answer", ctx.run.uid, message_id=message_id), claim["question"]
    data = {
        "write_to_the_customer_in": WRITE_IN[claim["language"]], "customers_bank": bank, "message": text, "question": question,
        "now_in_the_city": ctx.run.now().strftime("%A %d %B %Y, %H:%M"),
        "notices": [{"id": f"notice-{n['id']}", **{k: n[k] for k in ("title", "body")}, "changed": str(n["updated_at"])}
                    for n in notices],
        "customers_own_accounts": [
            {k: a.get(k) for k in ("account_id", "type", "opened", "balance")}
            | {"frozen_taka": sum(f["amount"] for f in a.get("freezes", []) if f["status"] in LIVE)} for a in accounts.values()],
    }
    try:
        if question:
            data["documents"] = await _documents_for(ctx, bank, question, about)
        # A question is answered only from something we can name. "Not mentioned" must never become "no".
        texts = {d["id"]: d.get("text") or f"{d['title']}\n{d['body']}" for d in data["notices"] + data.get("documents", [])}
        for last_try in (False, True):
            reply = await ask(about, Reply, for_reader(ANSWER, claim["language"]), data)
            sources = [s for s in reply.sources if s in accounts]
            sources += quoted_from(reply.quote, {s: texts[s] for s in reply.sources if s in texts})
            if reply.wants_anothers_figures:
                return NOT_YOURS[claim["language"]]
            good = not wrong_letters(reply.answer, claim["language"]) and (sources or not reply.answered or not question)
            if good or last_try:
                break
            data["try_again_because"] = "The answer had the wrong letters, or the quote was not exactly in the source."
        await db.run("UPDATE messages SET understanding = understanding || %s WHERE run_uid = %s AND message_id = %s",
                     Jsonb({"sources": sources}), ctx.run.uid, message_id)
        if question and not (reply.answered and sources):
            return NOT_KNOWN[claim["language"]]
        return one_script(reply.answer, claim["language"])
    except LLMDown:
        return {"bangla": "আপনার বার্তা পেয়েছি। এই মুহূর্তে উত্তর দিতে পারছি না, অনুগ্রহ করে শাখায় যোগাযোগ করুন।",
                "banglish": "Apnar message peyechi. Ei muhurte uttor dite parchi na, doya kore branch e jogajog korun."}.get(
            claim["language"], "We have your message but cannot answer it right now. Please contact your branch.")


async def _documents_for(ctx: Context, bank: str, question: str, about: About) -> list[dict]:
    library = await ctx.library.for_run(ctx.run)
    useful = [d for d in library.to_answer_from().values()
              if d.get("answers_about") and d["issuer"] in (bank, CITY_OFFICE)]
    listed = [{"id": d["id"], "issuer": d["issuer"], "title": d["title"], "about": d["answers_about"]} for d in useful]
    if not listed:
        return []
    picked = await ask(about, Pick, PICK, {"question": question, "customers_bank": bank, "documents": listed})
    by_id = {d["id"]: d for d in useful}
    shown = ("id", "issuer", "title", "effective", "starts_later", "text")
    return [{k: by_id[i][k] for k in shown} for i in picked.document_ids[:4] if i in by_id]


def build(saver):
    graph = StateGraph(Intake, context_schema=Context)
    for name, node in (("save", save), ("understand", understand), ("prefetch", prefetch), ("route", route), ("answer", answer)):
        graph.add_node(name, node)
    graph.add_edge(START, "save")
    graph.add_edge("save", "understand")
    graph.add_edge("save", "prefetch")
    graph.add_edge(["understand", "prefetch"], "route")
    graph.add_conditional_edges("route", lambda s: "answer" if s["case_uid"] is None else END, ["answer", END])
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=saver)
