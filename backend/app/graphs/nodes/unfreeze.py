"""An unfreeze case: the owner of a frozen account says the money is honest. Is it?

A freeze that one of our own theft cases made is judged by that case, which hears what the owner
says. A freeze from an earlier shift has no case of ours behind it, so it is judged here.
"""
import asyncio

from langgraph.runtime import Runtime

from app.city.clock import parse
from app.core import signals as sig
from app.core.gate import Act, Certainty
from app.core.ids import bank_of
from app.core.rules import fits
from app.graphs.context import Context
from app.graphs.nodes import facts as fx
from app.graphs.nodes.state import Tick
from app.graphs.nodes.theft import proof_for
from app.graphs.nodes.trail import look_at
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import UNFREEZE
from app.llm.schemas import UnfreezeAssessment
from app.store import db

LIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")
NO_VERDICT = {"money_is": "unclear", "reasons": [], "contradictions": [], "unknowns": ["No assessment yet"],
              "what_would_settle_it": "", "strongest_case_against_release": "", "officer_corrections_used": []}


async def gather(state: Tick, runtime: Runtime[Context]) -> Tick:
    """The frozen account, its freezes, and who paid into it lately."""
    ctx, account_id = runtime.context, state["case"]["subject_account"]
    account, listing = await look_at(ctx, account_id, fresh=True)
    await _remember_freezes(ctx, account)
    freezes = await db.rows("SELECT * FROM freezes WHERE run_uid = %s AND account_id = %s AND status = ANY(%s)",
                            ctx.run.uid, account_id, list(LIVE))
    payers = list(dict.fromkeys(t["other"] for t in listing if t["dir"] == "IN" and bank_of(t.get("other") or "")))[:3]
    seen = dict(zip(payers, await asyncio.gather(*(ctx.account(p) for p in payers))))
    return Tick(
        freezes=[{**f, "lapses_at": f["lapses_at"] and f["lapses_at"].isoformat(), "updated_at": None} for f in freezes],
        accounts={account_id: account, **seen}, listings={account_id: listing},
        trace={"held": {}, "edges": [], "accounts": [account_id]},
        victim={"account": account, "listing": listing})


async def _remember_freezes(ctx: Context, account: dict) -> None:
    """Freezes from an earlier shift are not ours, but they can be the mistake we are asked to fix."""
    for f in account.get("freezes", []):
        await db.run(
            "INSERT INTO freezes (run_uid, freeze_id, account_id, bank, amount, kind, status, basis)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (run_uid, freeze_id)"
            " DO UPDATE SET status = excluded.status, kind = excluded.kind, updated_at = now()",
            ctx.run.uid, f["freeze_id"], f["account_id"], bank_of(f["account_id"]), f["amount"], f["kind"], f["status"],
            f["basis"])


def signals(state: Tick) -> Tick:
    account_id = state["case"]["subject_account"]
    account, listing = state["victim"]["account"], state["victim"]["listing"]
    arrived = [t for t in listing if t["dir"] == "IN"]
    if not arrived:
        return Tick(signals={account_id: []})
    at = max(parse(t["at"]) for t in arrived)
    known = reported_money(state)
    found = sig.account_signals(account, listing, at, set(), len({k["case_uid"] for k in known}))
    for payer in dict.fromkeys(t["other"] for t in arrived[:3] if t.get("other")):
        latest = {next(t["ref"] for t in arrived if t["other"] == payer)}
        found.append(sig.dealings(listing, payer, latest, at))
    return Tick(signals={account_id: [s.as_dict() for s in found]})


def reported_money(state: Tick) -> list[dict]:
    """Money from our theft cases that reached this account, and what those cases think of it."""
    account_id, found = state["case"]["subject_account"], []
    for other in state["others"]:
        trace, verdict = other["trace"] or {}, other["verdict"] or {}
        if other["kind"] != "THEFT" or account_id not in trace.get("accounts", []):
            continue
        view = next((a["involvement"] for a in verdict.get("accounts", []) if a["account_id"] == account_id), "unsure")
        found.append({"case_uid": other["case_uid"], "case_verdict": verdict.get("case_verdict", "unsure"),
                      "involvement": view, "still_there": trace["held"].get(account_id, 0),
                      "arrived": [e["ref"] for e in trace["edges"] if e["target"] == account_id]})
    return found


def blocks_release(reported: dict) -> bool:
    return reported["case_verdict"] != "not_theft" and reported["involvement"] != "ordinary_recipient"


async def assess(state: Tick, runtime: Runtime[Context]) -> Tick:
    case, run, account_id = state["case"], runtime.context.run, state["case"]["subject_account"]
    found_signals = state["signals"][account_id]
    library = await runtime.context.library.for_run(run)
    facts = {
        "bank_records": {
            "frozen_account": fx.account_facts(state["victim"]["account"], state["victim"]["listing"], found_signals, keep=30),
            "freezes": [{k: f[k] for k in ("freeze_id", "amount", "kind", "status", "basis")}
                        | {"made_by": "a case of tonight" if f["case_uid"] else "an earlier shift"} for f in state["freezes"]],
            "latest_payers": [{k: a.get(k) for k in ("account_id", "bank", "type", "opened", "owner", "monthly")}
                              for i, a in state["accounts"].items() if i != account_id],
            "reported_stolen_money_that_came_here": [
                {k: r[k] for k in ("case_verdict", "involvement", "still_there", "arrived")} for r in reported_money(state)],
        },
        "claims": fx.claims(state),
        "what_the_banks_documents_say_about_judging": library.guidance({bank_of(account_id)}),
        "officer_corrections": fx.corrections_for(state, found_signals),
    }
    ids = {t["ref"] for t in state["victim"]["listing"][:30]} | set(state["accounts"])
    facts["evidence_ids"] = sorted(ids | {e["evidence_id"] for e in state["evidence"]})
    fingerprint = fx.digest({"claims": facts["claims"], "freezes": [(f["freeze_id"], f["status"]) for f in state["freezes"]],
                             "reported": facts["bank_records"]["reported_stolen_money_that_came_here"],
                             "corrections": facts["officer_corrections"]})
    if not state["freezes"] and case["verdict"]:
        return Tick(verdict=case["verdict"], facts_hash=case["facts_hash"])
    if case["verdict"] and case["facts_hash"] == fingerprint:
        return Tick(verdict=case["verdict"], facts_hash=fingerprint)
    if not run.can_think():         # the last minutes belong to closing
        return Tick(verdict=case["verdict"] or NO_VERDICT, facts_hash=case["facts_hash"] or "none")
    try:
        found = await ask(About("assess", run.uid, state["case_uid"]), UnfreezeAssessment, UNFREEZE, facts,
                          strong=True, seconds=25, effort="low", within=run.seconds_to_think())
    except LLMDown as down:
        note = {"type": "LLM_DOWN", "title": "The assessment failed", "result": str(down),
                "reason": "Without a judgement we do not release anything. We try again shortly."}
        return Tick(verdict=case["verdict"] or NO_VERDICT, facts_hash="", notes=state["notes"] + ([] if case["summary"].get("model_down") else [note]))
    verdict = found.model_dump()
    verdict["reasons"], unknown = fx.clean_reasons(verdict["reasons"], set(facts["evidence_ids"]))
    if unknown and not verdict["reasons"]:
        verdict["money_is"] = "unclear"
    return Tick(verdict=verdict, facts_hash=fingerprint, assessed=True)


async def gate(state: Tick, runtime: Runtime[Context]) -> Tick:
    """Release only what the records support. A story alone is never enough, and neither is silence."""
    run, account_id = runtime.context.run, state["case"]["subject_account"]
    library = await runtime.context.library.for_run(run)
    money_is, reported = state["verdict"]["money_is"], [r for r in reported_money(state) if blocks_release(r)]
    supported = [i for r in state["verdict"]["reasons"] for i in r["evidence_ids"]]
    decisions = []
    for freeze in state["freezes"]:
        proof = proof_for(state, account_id, 0, sig.frozen_payment(state["victim"]["listing"], freeze["amount"]))
        act, row, why, rejected = Act.ASK, "unclear: keep and ask", "The records do not settle where this money came from.", \
            ["release: a story alone is not enough"]
        missing: tuple[str, ...] = ()
        release_fits = fits(library.rules, library.counting, freeze["bank"], "release", freeze["amount"], run.now(), proof)
        if freeze["case_uid"] and freeze["case_uid"] != state["case_uid"]:
            act, row = Act.WAIT, "our own freeze: the theft case decides"
            why, rejected = "This freeze belongs to an open case. That case now weighs what the owner says.", []
        elif reported:
            act, row = Act.WAIT, "reported stolen money: keep"
            why, rejected = "Money that was reported stolen reached this account.", ["release: reported money is under the freeze"]
        elif money_is == "stolen":
            act, row = Act.WAIT, "the story does not fit the records: keep"
            why, rejected = "The records contradict the explanation for this money.", ["release: contradicted by the records"]
        elif money_is == "honest" and supported:
            if release_fits and not release_fits[0].met:
                row, why, missing = "honest: collect for release", "The bank's rule for a release needs more.", release_fits[0].missing
            else:
                act, row, rejected = Act.RELEASE, "honest: release", []
                why = "The records support where this money came from, and no theft is connected to it."
        decisions.append({
            "account_id": account_id, "bank": freeze["bank"], "act": act.value, "row": row, "why": why,
            "certainty": {"honest": Certainty.INNOCENT, "stolen": Certainty.SIGNS}.get(money_is, Certainty.DOUBT).value,
            "amount": freeze["amount"], "freeze_id": freeze["freeze_id"],
            "rule": release_fits[0].rule.model_dump(mode="json") if release_fits else None,
            "evidence": _release_evidence(state, supported, release_fits), "missing": list(missing), "rejected": rejected})
    return Tick(decisions=decisions)


def _release_evidence(state: Tick, supported: list[str], release_fits: list) -> list[str]:
    """What decided it, the account check, and the owner's own statement."""
    own = {e["evidence_id"] for e in state["evidence"]}
    account_id = state["case"]["subject_account"]
    into = {t["ref"] for t in state["victim"]["listing"] if t["dir"] == "IN"}
    wanted = list(release_fits[0].evidence) if release_fits else []
    return list(dict.fromkeys(wanted + [i for i in supported if i in own | into] + [account_id] + sorted(own)))
