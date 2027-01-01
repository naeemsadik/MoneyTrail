"""A theft case: follow the money, weigh it, and decide for each account that it reached."""
import asyncio

from langgraph.runtime import Runtime

from app.city.client import CityError
from app.city.clock import parse
from app.core import signals as sig
from app.core.gate import OwnFreeze, certainty, decide
from app.core.ids import bank_of
from app.core.routing import describe_match
from app.core.rules import Proof, fits
from app.graphs.context import Context
from app.graphs.nodes import facts as fx
from app.graphs.nodes.state import Tick
from app.graphs.nodes.trail import look_at, trace_to_json, transfer_record, walk
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import ASSESS, UNDERSTAND
from app.llm.schemas import Assessment, Understanding

NO_VERDICT = {"case_verdict": "unsure", "signs_of_theft": False, "kind": "other", "reasons": [], "accounts": [],
              "contradictions": [], "unknowns": ["No assessment yet"], "next_info": None, "officer_corrections_used": [],
              "strongest_case_for_innocence": ""}


# --- gather -----------------------------------------------------------------------------------

async def gather(state: Tick, runtime: Runtime[Context]) -> Tick:
    """The disputed transfers, and every account their money touched since."""
    ctx, case = runtime.context, state["case"]
    if case["summary"].get("stands_aside"):
        return Tick()          # a duplicate, or a caller who may not ask: nothing to investigate
    refs, how = list(case["disputed"]), case["summary"].get("how_found", "")
    if not refs:
        refs, how = await _find_disputed(ctx, state)
    disputed = [t for t in await asyncio.gather(*(transfer_record(ctx, r) for r in refs)) if t]
    if not disputed:
        return Tick(disputed=[], how_found=how)
    found, accounts, listings = await walk(ctx, disputed)
    for account_id in state.get("extra", []):
        if account_id not in accounts:
            try:
                accounts[account_id], listings[account_id] = await look_at(ctx, account_id)
            except CityError:
                continue       # no such account: the claim stays a claim
    victim_account = disputed[0]["from_account"]
    account, listing = await look_at(ctx, victim_account)
    return Tick(disputed=disputed, how_found=how, accounts=accounts, listings=listings, trace=trace_to_json(found),
                victim={"account": account, "listing": listing})


async def _find_disputed(ctx: Context, state: Tick) -> tuple[list[str], str]:
    """The caller has told us more by now. Look again for the payment they mean."""
    own = {a for m in state["messages"] for a in m["accounts"]}
    for ref in fx.refs_in_answers(state):
        record = await transfer_record(ctx, ref)
        if record and record["from_account"] in own:
            return [ref], "the id the caller sent"
    answers = [e["text"] for e in state["evidence"] if e["text"]]
    if not answers:
        return [], ""
    try:
        claim = await ask(About("understand answer", ctx.run.uid, state["case_uid"]), Understanding, UNDERSTAND,
                          {"messages": [m["text"] for m in state["messages"]], "later_answers": answers})
    except LLMDown:
        return [], ""
    listings = await asyncio.gather(*(ctx.transfers(a) for a in sorted(own)))
    outgoing = [t for listing in listings for t in listing if t["dir"] == "OUT"]
    found = describe_match(outgoing, claim.model_dump(), ctx.run.now())
    return list(found.refs), found.how


# --- signals ----------------------------------------------------------------------------------

def signals(state: Tick) -> Tick:
    """Facts about each account that code can work out. "Unknown" where the records are missing."""
    if not state["disputed"]:
        return Tick(signals={})
    at = min(parse(t["at"]) for t in state["disputed"])
    result: dict[str, list[dict]] = {}
    for account_id, account in state["accounts"].items():
        others = {o["customer_id"] for o in state["others"]
                  if o["kind"] == "THEFT" and account_id in ((o["trace"] or {}).get("accounts") or [])}
        reporters = len(others | {state["case"]["customer_id"]}) if account_id in state["trace"]["accounts"] else len(others)
        arrived = [e["ref"] for e in state["trace"]["edges"] if e["target"] == account_id]
        found = sig.account_signals(account, state["listings"][account_id], at, set(arrived), reporters)
        direct = {t["ref"] for t in state["disputed"] if t["to_account"] == account_id}
        if direct:
            found.append(sig.dealings(state["victim"]["listing"], account_id, direct, at))
        result[account_id] = [s.as_dict() for s in found]
    victim = state["victim"]
    result[victim["account"]["account_id"]] = [
        sig.own_habits(victim["listing"], state["disputed"], at).as_dict(),
        sig.sim_change(victim["account"], at).as_dict()]
    return Tick(signals=result)


# --- assess ----------------------------------------------------------------------------------

def build_facts(state: Tick) -> dict:
    """Everything the verdict may rest on."""
    owners_say = [
        {"about_account": o["subject_account"], "owner_says": o["said"],
         "verdict_on_their_money": (o["verdict"] or {}).get("money_is"),
         "reasons": [r["text"] for r in (o["verdict"] or {}).get("reasons", [])]}
        for o in state["others"] if o["kind"] == "UNFREEZE" and o["subject_account"] in state["trace"]["accounts"]]
    victim_id = state["victim"]["account"]["account_id"]
    all_signals = [s for group in state["signals"].values() for s in group]
    facts = {
        "bank_records": {
            "disputed_transfers": [{**t, "memo": None, "note_written_by_sender": t["memo"] or None} for t in state["disputed"]],
            "how_the_transfer_was_found": state["how_found"],
            "where_the_money_went": [
                f"{e['ref']} {e['at'][11:16]} {e['source']} to {e['target']}: {e['amount']:,}, of it disputed {e['stolen']:,}"
                for e in state["trace"]["edges"]],
            "disputed_money_now": {"in_accounts": state["trace"]["held"], "taken_as_cash": state["trace"]["lost"],
                                   "returned": state["trace"]["returned"], "no_longer_visible": state["trace"]["unseen"]},
            "callers_account": fx.account_facts(state["victim"]["account"], state["victim"]["listing"],
                                                state["signals"][victim_id], keep=20),
            "other_accounts": [fx.account_facts(a, state["listings"][i], state["signals"][i])
                               for i, a in sorted(state["accounts"].items())],
        },
        "claims": fx.claims(state) | {"owners_of_accounts_on_the_trail": owners_say},
        "officer_corrections": fx.corrections_for(state, all_signals),
    }
    records = {t["ref"] for t in state["disputed"]} | {e["ref"] for e in state["trace"]["edges"]}
    records |= {i for s in all_signals for i in s["evidence"]} | set(state["accounts"]) | {victim_id}
    records |= {t["ref"] for l in state["listings"].values() for t in l[:14]}
    records |= {t["ref"] for t in state["victim"]["listing"][:20]}
    return facts | {"evidence_ids": sorted(records | {e["evidence_id"] for e in state["evidence"]})}


def what_matters(state: Tick, facts: dict) -> dict:
    """If this is the same as last time, so is the verdict. Balances, the clock and strangers'
    everyday payments are left out: they change every minute and decide nothing."""
    return {
        "disputed": [t["ref"] for t in state["disputed"]],
        "moved": [(e["ref"], e["stolen"]) for e in state["trace"]["edges"]],
        "leanings": {a: [(s["name"], s["points_to"]) for s in group] for a, group in state["signals"].items()},
        "claims": facts["claims"], "corrections": facts["officer_corrections"],
    }


async def assess(state: Tick, runtime: Runtime[Context]) -> Tick:
    """Ask the model only if the facts changed since its last verdict."""
    case, run = state["case"], runtime.context.run
    if not state["disputed"]:
        return Tick(verdict=case["verdict"] or NO_VERDICT, facts_hash=case["facts_hash"] or "")
    facts = build_facts(state)
    fingerprint = fx.digest(what_matters(state, facts))
    if case["verdict"] and case["facts_hash"] == fingerprint:
        return Tick(verdict=case["verdict"], facts_hash=fingerprint, extra=[])
    allowed, problem = set(facts["evidence_ids"]), ""
    for _ in range(2):
        try:
            found = await ask(About("assess", run.uid, state["case_uid"]), Assessment, ASSESS + problem, facts,
                              strong=True, seconds=25)
        except LLMDown as down:
            kept = case["verdict"] or NO_VERDICT | {"unknowns": [f"The model did not answer ({down})"]}
            note = {"type": "LLM_DOWN", "title": "The assessment failed", "result": str(down),
                    "reason": "Without a judgement nothing new is frozen. We try again shortly."}
            return Tick(verdict=kept, facts_hash="", extra=[], notes=state["notes"] + [note])
        verdict, unknown = _checked(found.model_dump(), allowed, set(state["trace"]["accounts"]))
        if not unknown:
            break
        problem = f"\n\nYour last answer used ids that are not in `evidence_ids`: {sorted(set(unknown))}. Use only listed ids."
    else:
        verdict |= {"case_verdict": "unsure", "signs_of_theft": False}
        verdict["unknowns"] = verdict["unknowns"] + ["The model named evidence that does not exist, so we do not rely on it"]
    extra = []
    if state["extra_rounds"] < 2 and verdict["case_verdict"] == "unsure":
        extra = [a for a in found.look_up_accounts if bank_of(a) and a not in state["accounts"]
                 and a != state["victim"]["account"]["account_id"]][:3]
    return Tick(verdict=verdict, facts_hash=fingerprint, assessed=True, extra=extra,
                extra_rounds=state["extra_rounds"] + 1)


def _checked(verdict: dict, allowed: set[str], on_trail: set[str]) -> tuple[dict, list[str]]:
    verdict["reasons"], unknown = fx.clean_reasons(verdict["reasons"], allowed)
    accounts = []
    for account in verdict["accounts"]:
        if account["account_id"] not in on_trail:
            continue
        account["reasons"], more = fx.clean_reasons(account["reasons"], allowed)
        unknown += more
        accounts.append(account)
    verdict["accounts"] = accounts
    return verdict, unknown


def wants_more(state: Tick) -> str:
    return "gather" if state.get("extra") else "gate"


# --- gate -----------------------------------------------------------------------------------

def proof_for(state: Tick, account_id: str, amount: int) -> Proof:
    """The evidence of THIS case for THIS account. Ids come from the tables, never from the model."""
    statements: dict[str, tuple[str, ...]] = {}
    for e in state["evidence"]:
        if e["kind"] == "STATEMENT":
            statements[e["info"]] = statements.get(e["info"], ()) + (e["evidence_id"],)
    files = [e for e in state["evidence"] if e["kind"] == "FILE"]
    approval = next((e["evidence_id"] for e in state["evidence"] if e["kind"] == "APPROVAL"
                     and e["account_id"] == account_id and e["amount"] >= amount), None)
    return Proof(
        account_id,
        trace=tuple(e["ref"] for e in state["trace"]["edges"] if e["target"] == account_id),
        account_checked=account_id in state["accounts"],
        statements=statements,
        files=tuple(f["evidence_id"] for f in files),
        police_reports=tuple(f["evidence_id"] for f in files if f["info"] == "POLICE_REPORT"),
        approval=approval)


def own_freeze(state: Tick, account_id: str) -> dict | None:
    found = [f for f in state["freezes"] if f["account_id"] == account_id and f["case_uid"] == state["case_uid"]]
    return found[-1] if found else None


async def gate(state: Tick, runtime: Runtime[Context]) -> Tick:
    """One decision for each account where money of this case lies, or where we hold a freeze."""
    if not state["disputed"]:
        return Tick(decisions=[])
    run = runtime.context.run
    library = await runtime.context.library.for_run(run)
    verdict, decisions = state["verdict"], []
    involvement = {a["account_id"]: a["involvement"] for a in verdict["accounts"]}
    frozen_at = {f["account_id"] for f in state["freezes"] if f["case_uid"] == state["case_uid"]}
    for account_id in sorted(set(state["trace"]["held"]) | frozen_at):
        freeze = own_freeze(state, account_id)
        amount = freeze["amount"] if freeze else _can_freeze(state, account_id)
        proof = proof_for(state, account_id, amount)
        bank, now = bank_of(account_id), run.now()
        sure = certainty(verdict["case_verdict"], verdict["signs_of_theft"], involvement.get(account_id, "unsure"))
        made = decide(
            sure, OwnFreeze(freeze["freeze_id"], freeze["kind"], freeze["status"]) if freeze else None,
            fits(library.rules, library.counting, bank, "freeze", amount, now, proof) if amount else [],
            fits(library.rules, library.counting, bank, "confirm", amount, now, proof))
        decisions.append({
            "account_id": account_id, "bank": bank, "act": made.act.value, "row": made.row, "why": made.why,
            "certainty": sure.value, "amount": amount, "freeze_id": freeze["freeze_id"] if freeze else None,
            "rule": made.fit.rule.model_dump(mode="json") if made.fit else None,
            "evidence": list(made.fit.evidence) if made.fit else list(proof.trace),
            "missing": list(made.missing), "rejected": list(made.rejected)})
    return Tick(decisions=decisions)


def _can_freeze(state: Tick, account_id: str) -> int:
    """Stolen money there, but never more than the account has free. Checked again under the lock."""
    held, account = state["trace"]["held"].get(account_id, 0), state["accounts"].get(account_id, {})
    return max(0, min(held, free_balance(account))) if "balance" in account else held


def free_balance(account: dict) -> int:
    """`balance` still contains frozen money, so live freezes are taken off."""
    live = sum(f["amount"] for f in account["freezes"] if f["status"] in ("STARTING", "ACTIVE", "UNDER_REVIEW"))
    return account["balance"] - live
