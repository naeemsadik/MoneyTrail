"""Closing a case. It is final, so it happens late where money is frozen, and honestly everywhere."""
import zlib

from langgraph.runtime import Runtime

from app.city.clock import minutes
from app.core.ids import BANK_NAMES, accounts_in, bank_of
from app.graphs.context import Context
from app.graphs.nodes import facts as fx
from app.graphs.nodes.dispatch import OPEN
from app.graphs.nodes.state import Tick
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import CLOSE
from app.llm.schemas import Closing
from app.runtime.outbox import plan
from app.store import db
from app.store.records import step

LAST_CALL = 0.7     # from here on a case is closed whatever is still open


def summarise(state: Tick) -> dict:
    """The amounts of the case, in one place. The portal and the closing both use exactly these."""
    trace = state.get("trace") or {}
    held = trace.get("held", {})
    mine = [f for f in state["freezes"] if f["case_uid"] == state["case_uid"]]
    good = sum(f["amount"] for f in mine if f["kind"] == "PERMANENT" and f["status"] == "ACTIVE")
    temporary = sum(f["amount"] for f in mine) - good
    return {
        "stolen": trace.get("total", 0), "frozen": good, "temporary": temporary,
        "lost": trace.get("lost", 0), "returned": trace.get("returned", 0), "unseen": trace.get("unseen", 0),
        "moving": max(0, sum(held.values()) - good - temporary)}


def secured(amounts: dict) -> bool:
    return amounts["frozen"] > 0 and amounts["moving"] == 0 and amounts["temporary"] == 0


def outcome_of(state: Tick, amounts: dict) -> str:
    aside = state["case"]["summary"].get("stands_aside")
    if aside:
        return aside
    if state["case"]["kind"] == "UNFREEZE":
        return "RELEASE_REFUSED" if state["freezes"] else "RELEASED"
    verdict = state["verdict"]
    if verdict["case_verdict"] == "not_theft" or not state["disputed"]:
        return "REJECTED"
    saved = amounts["frozen"] + amounts["returned"]
    if amounts["stolen"] and saved >= amounts["stolen"]:
        return "RECOVERED"
    if saved:
        return "PARTIAL"
    return "LOST" if verdict["case_verdict"] == "theft" or verdict["signs_of_theft"] else "REJECTED"


def ready_to_close(state: Tick, amounts: dict, left: float, moment: float) -> str | None:
    """Why the case can be closed now, or None. `moment`: minutes before the end that are its turn."""
    waiting = [a for a in state["actions"] if a["status"] in OPEN and a["type"] not in ("WATCH_ACCOUNT", "LIST_REQUESTS")]
    if left <= LAST_CALL:
        return "The run is about to end."
    if state["planned"] or waiting:
        return None            # something is on its way, and a closed case could not use it
    if state["case"]["summary"].get("stands_aside"):
        return "There is nothing for this case to do."
    live = [f for f in state["freezes"] if f["case_uid"] == state["case_uid"]]
    if state["case"]["kind"] == "UNFREEZE":
        if not state["freezes"]:
            return "The money is free again."
        later = any((a["result"] or {}).get("status") == "LATER" for a in state["actions"])
        decided = all(d["act"] == "WAIT" and not d["row"].startswith("our own") for d in state["decisions"])
        if decided or (not later and all(d["act"] == "ASK" for d in state["decisions"])):
            return "The request has been decided."
    elif not live:
        if not state["disputed"] and not state["case"]["summary"].get("by_owner", True):
            return "The report has arrived, but it names no payment that we can find."
        if state["verdict"]["case_verdict"] == "not_theft":
            return "It is not a theft, and we hold nobody's money."
        gone = amounts["stolen"] and not amounts["moving"] and not amounts["unseen"]
        if gone and state["verdict"]["case_verdict"] == "theft":
            return "None of the money can be reached any more."
    return "The run is about to end, so this case is closed while it still can be." if left <= moment else None


async def close(state: Tick, runtime: Runtime[Context]) -> Tick:
    run, amounts = runtime.context.run, summarise(state)
    if any(a["type"] == "CLOSE" and a["status"] in OPEN + ("DONE",) for a in state["actions"]):
        return Tick(closing=amounts)
    # Cases take turns in the last minutes, so that they do not all hit the rate limit together.
    moment = run.closing_window() - (zlib.crc32(state["case_uid"].encode()) % 100) / 100 * 1.5
    left = run.minutes_left()
    why = ready_to_close(state, amounts, left, moment)
    await _wake_for_closing(run, state["case_uid"], moment)
    summary = state["case"]["summary"]
    texts = summary.get("closing_texts") or {}
    # Texts that were written early stay good only while the outcome, the amounts and the rules are the same.
    key = fx.digest({"o": outcome_of(state, amounts), "a": {k: v for k, v in amounts.items() if k != "moving"},
                     "f": [(f["freeze_id"], f["kind"], f["basis"]) for f in state["freezes"]]})
    if not why:
        if not secured(amounts) or texts.get("key") == key:
            return Tick(closing=amounts)
        # Everything is safe and there is time: write the texts now, so closing later is quick.
        return Tick(closing=amounts | {"texts": {"key": key, **(await _texts(state, runtime, amounts, left))}})
    if texts.get("key") != key:
        texts = {"key": key, **(await _texts(state, runtime, amounts, left))}
    body = {"outcome": outcome_of(state, amounts), "message_to_caller": texts["message_to_caller"],
            "report_to_bank": texts["report_to_bank"], "evidence": _evidence(state)}
    async with db.tx() as conn:
        tries = len([a for a in state["actions"] if a["type"] == "CLOSE"])
        row = await plan(conn, run, state["case_uid"], "CLOSE", "case", f"close:{tries + 1}", body)
        if row:
            await step(conn, run.uid, state["case_uid"], run.now(), "ACTION", f"Close the case: {body['outcome']}",
                       reason=why, evidence=body["evidence"], outbox_id=row)
    return Tick(closing=amounts | {"texts": texts}, planned=state["planned"] + ([row] if row else []))


async def _wake_for_closing(run, case_uid: str, moment: float) -> None:
    async with db.tx() as conn:
        for purpose, at in (("close", run.ends_at - minutes(moment)), ("last call", run.ends_at - minutes(LAST_CALL))):
            if at > run.now():
                await conn.execute("INSERT INTO timers (case_uid, run_uid, purpose, due_at) VALUES (%s, %s, %s, %s)"
                                   " ON CONFLICT DO NOTHING", (case_uid, run.uid, purpose, at))


def _evidence(state: Tick) -> list[str]:
    """Ids the city knows: our trace, accounts we looked up, and what the callers sent."""
    trace = state.get("trace") or {}
    refs = [e["ref"] for e in trace.get("edges", []) if bank_of(e["target"])]
    return list(dict.fromkeys(refs + list(state["accounts"]) + [e["evidence_id"] for e in state["evidence"]]))[:30]


def _facts(state: Tick, amounts: dict) -> dict:
    """Only what was really done. The texts can then not promise more."""
    mine = [f for f in state["freezes"] if f["case_uid"] == state["case_uid"]]
    summary, verdict = state["case"]["summary"], state.get("verdict") or {}
    return {
        "language_of_the_customer": state["case"]["language"],
        "customer_owns_the_account": _told_everything(state),
        "messages_of_the_customer": [m["text"] for m in state["messages"]],
        "outcome": outcome_of(state, amounts), "amounts_in_taka": amounts,
        "why_not_handled": summary.get("why") if summary.get("stands_aside") else None,
        "disputed_transfers": [{k: t[k] for k in ("ref", "at", "amount", "to_bank")} for t in state["disputed"]],
        "frozen_for_good": [{k: f[k] for k in ("account_id", "amount", "basis")} | {"bank": BANK_NAMES[f["bank"]]}
                            for f in mine if f["kind"] == "PERMANENT" and f["status"] == "ACTIVE"],
        "frozen_only_for_a_while": [{k: f[k] for k in ("account_id", "amount", "basis")} for f in mine
                                    if f["kind"] == "TEMPORARY"],
        "verdict": {k: verdict.get(k) for k in ("case_verdict", "money_is", "kind", "unknowns", "contradictions",
                                                "what_would_settle_it") if k in verdict},
        "reasons": [r["text"] for r in verdict.get("reasons", [])],
        "decisions": [f"{d['account_id']}: {d['why']}" for d in state["decisions"]],
        "refused_by_banks": [f"{a['type']} {a['target']}: {(a['result'] or {}).get('reason')}"
                             for a in state["actions"] if a["status"] == "REFUSED"],
        "could_not_be_sent": [f"{a['type']} {a['target']}: {a['error']}" for a in state["actions"] if a["status"] == "FAILED"],
        "questions": summary.get("question"), "answers": summary.get("answer"),
    }


async def _texts(state: Tick, runtime: Runtime[Context], amounts: dict, left: float) -> dict:
    seconds = left * runtime.context.run.clock.seconds_per_minute
    if seconds > 12:
        try:
            found = await ask(About("close", runtime.context.run.uid, state["case_uid"]), Closing, CLOSE,
                              _facts(state, amounts), seconds=min(15, seconds - 6), tries=1, strong=True, effort="low")
        except LLMDown:
            return template(state, amounts)
        own = {a for m in state["messages"] for a in m["accounts"]}
        if set(accounts_in(found.message_to_caller)) <= own:
            return found.model_dump()
        # It named somebody else's account to the customer. Then the plain words go out instead.
        return template(state, amounts) | {"report_to_bank": found.report_to_bank}
    return template(state, amounts)


def _told_everything(state: Tick) -> bool:
    """Only the owner of the account that lost the money may hear what we found."""
    if state["case"]["kind"] == "UNFREEZE":
        return True            # opened only for the owner of the frozen account
    left = {t.get("from_account") for t in state["disputed"]} - {None}
    if not left or not state.get("messages"):
        return state["case"]["summary"].get("by_owner", True)
    return any(left & set(m["accounts"]) for m in state["messages"])


RECEIVED = ("Thank you. We have received your report and our fraud team has it. Please ask the owner of the account to "
            "contact their own bank at once, through the official hotline or a branch.",
            "ধন্যবাদ। আপনার অভিযোগ আমরা পেয়েছি এবং আমাদের ফ্রড টিম তা দেখছে। অ্যাকাউন্টের মালিককে এখনই তাঁর ব্যাংকের হটলাইন বা শাখায় "
            "যোগাযোগ করতে বলুন।")


def template(state: Tick, amounts: dict) -> dict:
    """Plain words from the record, for when the model is down or there is no time left."""
    outcome, bangla = outcome_of(state, amounts), state["case"]["language"] == "bangla"
    saved, stolen = f"{amounts['frozen'] + amounts['returned']:,}", f"{amounts['stolen']:,}"
    said = {
        "RECOVERED": (f"We found your {stolen} Tk and it is frozen for good. Your bank will contact you about getting it back.",
                      f"আপনার {stolen} টাকা আমরা খুঁজে পেয়েছি এবং স্থায়ীভাবে আটকে রেখেছি। টাকা ফেরতের বিষয়ে আপনার ব্যাংক যোগাযোগ করবে।"),
        "PARTIAL": (f"We could save {saved} Tk of your {stolen} Tk. The rest was gone before it could be stopped. Please file a police report.",
                    f"আপনার {stolen} টাকার মধ্যে {saved} টাকা আমরা বাঁচাতে পেরেছি। বাকিটা আগেই চলে গেছে। অনুগ্রহ করে থানায় অভিযোগ করুন।"),
        "LOST": ("We are sorry. We followed your money but could not stop it in time. Please file a police report and contact your bank.",
                 "আমরা দুঃখিত। আপনার টাকার পথ অনুসরণ করেছি, কিন্তু সময়মতো আটকাতে পারিনি। অনুগ্রহ করে থানায় অভিযোগ করুন ও ব্যাংকে যোগাযোগ করুন।"),
        "RELEASED": ("The money in your account is free again. We are sorry for the trouble.",
                     "আপনার অ্যাকাউন্টের টাকা এখন আবার ব্যবহার করতে পারবেন। অসুবিধার জন্য আমরা দুঃখিত।"),
        "RELEASE_REFUSED": ("We could not confirm where the money came from, so the freeze stays for now. Please bring proof to your branch.",
                            "টাকার উৎস আমরা নিশ্চিত করতে পারিনি, তাই আপাতত টাকা আটকে থাকছে। অনুগ্রহ করে প্রমাণসহ শাখায় যোগাযোগ করুন।"),
        "DUPLICATE": ("This is already being handled in another case. You do not need to do anything.",
                      "বিষয়টি আরেকটি কেসে দেখা হচ্ছে। আপনাকে কিছু করতে হবে না।"),
    }.get(outcome, ("We checked your request and could not act on it. Please contact your bank's branch if you have more proof.",
                    "আপনার অনুরোধ আমরা যাচাই করেছি, কিন্তু ব্যবস্থা নিতে পারিনি। আরও প্রমাণ থাকলে ব্যাংকের শাখায় যোগাযোগ করুন।"))
    if not _told_everything(state):
        said = RECEIVED
    report = (f"Outcome {outcome}. Disputed {stolen} Tk; frozen for good {amounts['frozen']:,} Tk; taken as cash "
              f"{amounts['lost']:,} Tk; not visible to us {amounts['unseen']:,} Tk; not frozen {amounts['moving']:,} Tk. "
              f"Transfers: {', '.join(t['ref'] for t in state['disputed']) or 'none identified'}. "
              "Written from the record without the language model.")
    return {"message_to_caller": said[1 if bangla else 0], "report_to_bank": report}
