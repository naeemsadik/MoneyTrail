"""Closing a case. It is final, so it happens late where money is frozen, and honestly everywhere."""
import zlib

from langgraph.runtime import Runtime

from app.city.clock import minutes
from app.core.ids import BANK_NAMES, accounts_in, bank_of
from app.graphs.context import Context
from app.graphs.nodes import facts as fx
from app.graphs.nodes.dispatch import OPEN
from app.graphs.nodes.plain_words import MESSAGES, OTHER_ACCOUNT, RECEIVED
from app.graphs.nodes.state import Tick
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import CLOSE, for_reader
from app.llm.schemas import Closing
from app.llm.script import WRITE_IN, one_script, wrong_letters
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
        "write_to_the_customer_in": WRITE_IN[state["case"]["language"]],
        "customer_owns_the_account": _told_everything(state),
        "messages_of_the_customer": [m["text"] for m in state["messages"]],
        "outcome": outcome_of(state, amounts), **_money(state, amounts),
        "why_not_handled": _why_aside(summary),
        "disputed_transfers": [{k: t[k] for k in ("ref", "at", "amount", "to_bank")} for t in state["disputed"]],
        "frozen_for_good": [{k: f[k] for k in ("account_id", "amount", "basis")} | {"bank": BANK_NAMES[f["bank"]]}
                            for f in mine if f["kind"] == "PERMANENT" and f["status"] == "ACTIVE"],
        "frozen_only_for_a_while": [{k: f[k] for k in ("account_id", "amount", "basis")} for f in mine
                                    if f["kind"] == "TEMPORARY"],
        "documents_we_cited": sorted({a["body"]["basis"] for a in state["actions"]
                                      if a["status"] == "DONE" and a["body"].get("basis")}),
        "verdict": {k: verdict.get(k) for k in ("case_verdict", "money_is", "kind", "unknowns", "contradictions",
                                                "what_would_settle_it") if k in verdict},
        "reasons": [r["text"] for r in verdict.get("reasons", [])],
        "decisions": [f"{d['account_id']}: {d['why']}" for d in state["decisions"]],
        "refused_by_banks": [f"{a['type']} {a['target']}: {(a['result'] or {}).get('reason')}"
                             for a in state["actions"] if a["status"] == "REFUSED"],
        "could_not_be_sent": [f"{a['type']} {a['target']}: {a['error']}" for a in state["actions"] if a["status"] == "FAILED"],
        "questions": summary.get("question"), "answers": summary.get("answer"),
    }


def _money(state: Tick, amounts: dict) -> dict:
    """A theft case is about what was stolen, an unfreeze case about the freezes on one account."""
    if state["case"]["kind"] != "UNFREEZE":
        return {"amounts_in_taka": amounts}
    return {name: [{k: f[k] for k in ("freeze_id", "amount", "kind", "basis")} for f in freezes] for name, freezes in
            (("freezes_that_stay", state["freezes"]), ("freezes_that_ended", state["ended_freezes"]))}


def _why_aside(summary: dict) -> str | None:
    if summary.get("covered_by"):
        return ("This report tells of the same theft as another case of ours. The payment is traced and frozen there, "
                "so this case only records the report. Say nothing about amounts or results: they are in the other case.")
    return summary.get("why") if summary.get("stands_aside") else None


async def _texts(state: Tick, runtime: Runtime[Context], amounts: dict, left: float) -> dict:
    plain, language = template(state, amounts), state["case"]["language"]
    seconds = left * runtime.context.run.clock.seconds_per_minute
    if seconds <= 12:
        return plain
    try:
        found = await ask(About("close", runtime.context.run.uid, state["case_uid"]), Closing, for_reader(CLOSE, language),
                          _facts(state, amounts) | {"short_version": plain["message_to_caller"]}, seconds=min(15, seconds - 6), tries=1, strong=True, effort="low")
    except LLMDown:
        return plain
    if not _told_everything(state):        # for somebody who is not the owner the words are fixed: nothing can slip out
        return plain | {"report_to_bank": found.report_to_bank}
    own = {a for m in state["messages"] for a in m["accounts"]}
    if wrong_letters(found.message_to_caller, language):       # there is no time to ask again
        return plain | {"report_to_bank": found.report_to_bank}
    message = one_script(found.message_to_caller, language)
    for account_id in set(accounts_in(message)) - own:
        message = message.replace(account_id, OTHER_ACCOUNT[language])
    return {"message_to_caller": message, "report_to_bank": found.report_to_bank}


def _told_everything(state: Tick) -> bool:
    """Only the owner of the account that lost the money may hear what we found."""
    if state["case"]["kind"] == "UNFREEZE":
        return True            # opened only for the owner of the frozen account
    left = {t.get("from_account") for t in state["disputed"]} - {None}
    if not left or not state.get("messages"):
        return state["case"]["summary"].get("by_owner", True)
    return any(left & set(m["accounts"]) for m in state["messages"])


def template(state: Tick, amounts: dict) -> dict:
    """Plain words from the record, for when the model is down or there is no time left."""
    outcome = outcome_of(state, amounts)
    saved, stolen = f"{amounts['frozen'] + amounts['returned']:,}", f"{amounts['stolen']:,}"
    said = MESSAGES.get(outcome, MESSAGES["REJECTED"]) if _told_everything(state) else RECEIVED
    report = (f"Outcome {outcome}. Disputed {stolen} Tk; frozen for good {amounts['frozen']:,} Tk; taken as cash "
              f"{amounts['lost']:,} Tk; not visible to us {amounts['unseen']:,} Tk; not frozen {amounts['moving']:,} Tk. "
              f"Transfers: {', '.join(t['ref'] for t in state['disputed']) or 'none identified'}. "
              "Written from the record without the language model.")
    return {"message_to_caller": said[state["case"]["language"]].format(saved=saved, stolen=stolen), "report_to_bank": report}
