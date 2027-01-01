"""A theft case: follow the money, weigh it, and decide for each account that it reached."""
import asyncio
from datetime import datetime

from langgraph.runtime import Runtime
from psycopg.types.json import Jsonb

from app.city.client import CityError
from app.city.clock import parse
from app.core import signals as sig
from app.core.gate import Act, Certainty, OwnFreeze, certainty, decide, nothing_loose
from app.core.ids import accounts_in, bank_of, transfers_in
from app.core.routing import describe_match, near_by, same_attack
from app.core.rules import Fit, Proof, fits
from app.graphs.context import Context
from app.graphs.nodes import facts as fx
from app.graphs.nodes.state import Tick
from app.graphs.nodes.trail import look_at, trace_to_json, transfer_record, walk
from app.graphs.same_theft import owners_case
from app.library.compile import is_police_report, numbers_in
from app.llm.client import About, LLMDown, ask
from app.llm.prompts import ASSESS, UNDERSTAND
from app.llm.schemas import Assessment, Understanding
from app.runtime.outbox import OPEN
from app.store import db

RENEW_AFTER = 0.4          # the part of a temporary freeze after which we ask for more time
NO_VERDICT = {"case_verdict": "unsure", "signs_of_theft": False, "kind": "other", "reasons": [], "accounts": [],
              "contradictions": [], "unknowns": ["No assessment yet"], "next_info": None, "officer_corrections_used": [],
              "strongest_case_for_innocence": ""}


# --- gather -----------------------------------------------------------------------------------

async def gather(state: Tick, runtime: Runtime[Context]) -> Tick:
    """The disputed transfers, and every account their money touched since."""
    ctx, case = runtime.context, state["case"]
    if case["summary"].get("stands_aside"):
        return Tick()          # a duplicate, or a caller who may not ask: nothing to investigate
    disputed, how = state["disputed"], state.get("how_found") or case["summary"].get("how_found", "")
    searched = state.get("searched")
    if not disputed and case["disputed"]:
        disputed = [t for t in await asyncio.gather(*(transfer_record(ctx, r) for r in case["disputed"])) if t]
    elif not disputed:
        found = await _find_disputed(ctx, state)
        disputed, how, searched = found["disputed"], found["how_found"], found["searched"]
    if not disputed:
        if not case["summary"].get("by_owner", True) and (twin := await owners_case(ctx.run.uid, state["messages"])):
            return await _stand_aside(case, twin)
        return Tick(disputed=[], how_found=how, searched=searched)
    disputed = await _whole_attack(ctx, state, disputed)
    found, accounts, listings = await walk(
        ctx, disputed, [f for f in state["freezes"] if f["case_uid"] == state["case_uid"]] + state["ended_freezes"])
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


async def _whole_attack(ctx: Context, state: Tick, disputed: list[dict]) -> list[dict]:
    """More payments of the same theft: from what the owner told us, and from the assessment."""
    account_id = disputed[0]["from_account"]
    outgoing = [t for t in await ctx.transfers(account_id) if t["dir"] == "OUT"]
    more = [ref for ref in state.get("more_disputed", []) if ref in {t["ref"] for t in outgoing}]
    for message in state["messages"]:
        if account_id in message["accounts"]:
            more += same_attack(outgoing, disputed, message["understanding"] or {})
    new = dict.fromkeys(ref for ref in more if ref not in {t["ref"] for t in disputed})
    return disputed + [t for t in await asyncio.gather(*(transfer_record(ctx, ref) for ref in new)) if t]


async def _stand_aside(case: dict, twin: str) -> Tick:
    """The owner has reported the same theft. Their case does the work, and this one has nothing left to do."""
    aside = {"stands_aside": "DUPLICATE", "covered_by": twin, "why": "The owner of the account has reported this theft."}
    await db.run("UPDATE cases SET summary = summary || %s WHERE case_uid = %s", Jsonb(aside), case["case_uid"])
    return Tick(disputed=[], how_found="", case=case | {"summary": case["summary"] | aside})


async def _find_disputed(ctx: Context, state: Tick) -> Tick:
    """The caller has told us more by now. Look again for the payment they mean."""
    own = {a for m in state["messages"] for a in m["accounts"]}
    summary = state["case"]["summary"]
    by_owner = summary.get("by_owner", True)
    if not by_owner:           # they report for someone else, so look at the accounts they named
        own = {a for m in state["messages"] for a in accounts_in(m["text"])} - own
    for ref in fx.refs_in_answers(state):
        record = await transfer_record(ctx, ref)
        if record and (record["from_account"] in own or not by_owner):
            return Tick(disputed=[record], how_found="the id the caller sent")
    answers = [e["text"] for e in state["evidence"] if e["text"]]
    words = {"messages": [m["text"] for m in state["messages"]], "later_answers": answers}
    nothing = Tick(disputed=[], how_found="", searched=fx.digest(words))
    if not answers and by_owner:
        return nothing         # intake has already searched with the message alone
    if summary.get("searched") == fx.digest(words) or not ctx.run.can_think():
        return nothing | {"searched": summary.get("searched")}       # nobody has said anything new since the last search
    try:
        claim = await ask(About("understand answer", ctx.run.uid, state["case_uid"]), Understanding, UNDERSTAND, words,
                          within=ctx.run.seconds_to_think())
    except LLMDown:
        return nothing | {"searched": None}
    if not by_owner and not claim.amounts:
        return nothing         # a guess here could make us judge a stranger's shopping
    listings = await asyncio.gather(*(_listing(ctx, a) for a in sorted(own)))
    outgoing = [t for listing in listings for t in listing if t["dir"] == "OUT"]
    found = describe_match(outgoing, claim.model_dump(), ctx.run.now())
    records = await asyncio.gather(*(transfer_record(ctx, r) for r in found.refs))
    return nothing | {"disputed": [r for r in records if r], "how_found": found.how}


async def _listing(ctx: Context, account_id: str) -> list[dict]:
    try:
        return await ctx.transfers(account_id)
    except CityError:
        return []              # the account they named does not exist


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

def build_facts(state: Tick, guidance: list[dict]) -> dict:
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
        "what_the_banks_documents_say_about_judging": guidance,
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
    library = await runtime.context.library.for_run(run)
    banks = {bank_of(a) for a in [*state["accounts"], state["victim"]["account"]["account_id"]]}
    facts = build_facts(state, library.guidance(banks))
    fingerprint = fx.digest(what_matters(state, facts))
    said = fx.digest({"claims": facts["claims"], "corrections": facts["officer_corrections"]})
    # Once all the money is frozen for good, only new words can change our mind, not new transfers.
    settled = case["status"] == "SECURED" and case["summary"].get("claims_hash") == said
    if not run.can_think():     # the last minutes belong to closing
        return Tick(verdict=case["verdict"] or NO_VERDICT, facts_hash=case["facts_hash"] or "none", claims_hash=said, extra=[])
    if case["verdict"] and case["facts_hash"] and (case["facts_hash"] == fingerprint or settled):
        return Tick(verdict=case["verdict"], facts_hash=fingerprint, claims_hash=said, extra=[])
    problem = ""
    for _ in range(2):
        try:
            found = await ask(About("assess", run.uid, state["case_uid"]), Assessment, ASSESS + problem, facts,
                              strong=True, seconds=25, effort="low", within=run.seconds_to_think())
        except LLMDown as down:
            return _no_judgement(state, str(down))
        verdict, unknown = _checked(found.model_dump(), facts, set(state["trace"]["accounts"]))
        if not unknown:
            break
        problem = f"\n\nYour last answer used ids that are not in `evidence_ids`: {sorted(set(unknown))}. Use only listed ids."
    else:
        return _no_judgement(state, "the model named evidence that does not exist")
    extra, more = [], []
    if state["extra_rounds"] < 2 and verdict["case_verdict"] == "theft":
        more = [ref for ref in found.other_stolen_payments if ref in near_by(state["victim"]["listing"], state["disputed"])]
    if state["extra_rounds"] < 2 and verdict["case_verdict"] == "unsure":
        extra = [a for a in found.look_up_accounts if bank_of(a) and a not in state["accounts"]
                 and a != state["victim"]["account"]["account_id"]][:3]
    return Tick(verdict=verdict, facts_hash=fingerprint, claims_hash=said, assessed=True, extra=extra, more_disputed=more,
                extra_rounds=state["extra_rounds"] + 1)


def _no_judgement(state: Tick, problem: str) -> Tick:
    """No answer, or one we cannot rely on. An earlier verdict stays, and we ask again."""
    case = state["case"]
    kept = case["verdict"] or NO_VERDICT | {"unknowns": [f"There is no assessment yet ({problem})"]}
    note = {"type": "LLM_DOWN", "title": "The assessment failed", "result": problem,
            "reason": "Without a judgement nothing new is frozen. We try again shortly."}
    return Tick(verdict=kept, facts_hash="", extra=[],
                notes=state["notes"] + ([] if case["summary"].get("model_down") else [note]))


def _checked(verdict: dict, facts: dict, on_trail: set[str]) -> tuple[dict, list[str]]:
    verdict["reasons"], unknown = fx.clean_reasons(verdict["reasons"], facts)
    accounts = []
    for account in verdict["accounts"]:
        if account["account_id"] not in on_trail:
            continue
        account["reasons"], more = fx.clean_reasons(account["reasons"], facts)
        unknown += more
        accounts.append(account)
    verdict["accounts"] = accounts
    return verdict, unknown


def wants_more(state: Tick) -> str:
    return "gather" if state.get("extra") or state.get("more_disputed") else "gate"


# --- gate -----------------------------------------------------------------------------------

def proof_for(state: Tick, account_id: str, amount: int, trace: tuple[str, ...] | None = None) -> Proof:
    """The evidence of THIS case for THIS account. Ids come from the tables, never from the model."""
    if trace is None:
        trace = tuple(e["ref"] for e in state["trace"]["edges"] if e["target"] == account_id)
    statements: dict[str, tuple[str, ...]] = {}
    for e in state["evidence"]:
        if e["kind"] == "STATEMENT":
            statements[e["info"]] = statements.get(e["info"], ()) + (e["evidence_id"],)
    files = [e for e in state["evidence"] if e["kind"] == "FILE"]
    approval = next((e["evidence_id"] for e in state["evidence"] if e["kind"] == "APPROVAL"
                     and e["account_id"] == account_id and e["amount"] >= amount), None)
    return Proof(
        account_id,
        trace=trace,
        account_checked=account_id in state["accounts"],
        statements=statements,
        files=tuple(f["evidence_id"] for f in files),
        police_reports=tuple(f["evidence_id"] for f in files if report_matches(f["text"] or "", state["disputed"])),
        approval=approval)


def report_matches(text: str, disputed: list[dict]) -> bool:
    """A police report counts only if it names the stolen amount and our transfer, as the records have them."""
    refs, named = {t["ref"] for t in disputed}, set(transfers_in(text))
    amounts = {t["amount"] for t in disputed} | {sum(t["amount"] for t in disputed)}
    return is_police_report(text) and bool(amounts & numbers_in(text)) and (not named or bool(refs & named))


async def gate(state: Tick, runtime: Runtime[Context]) -> Tick:
    """One decision for each account where money of this case lies, or where we hold a freeze."""
    if not state["disputed"]:
        return Tick(decisions=[])
    run = runtime.context.run
    library = await runtime.context.library.for_run(run)
    verdict, decisions = state["verdict"], []
    involvement = {a["account_id"]: a["involvement"] for a in verdict["accounts"]}
    mine = [f for f in state["freezes"] if f["case_uid"] == state["case_uid"]]
    for account_id in sorted(set(state["trace"]["held"]) | {f["account_id"] for f in mine}):
        bank, now = bank_of(account_id), run.now()
        sure = certainty(verdict["case_verdict"], verdict["signs_of_theft"], involvement.get(account_id, "unsure"))
        freezes = [f for f in mine if f["account_id"] == account_id]
        # Each freeze we hold gets its own decision, and so does stolen money there that is still loose.
        loose, asked = _loose_money(state, account_id, freezes)
        for freeze in freezes + ([None] if loose or not freezes else []):
            amount = freeze["amount"] if freeze else loose
            proof = proof_for(state, account_id, amount)

            def rules_for(purpose):
                return fits(library.rules, library.counting, bank, purpose, amount, now, proof) if amount else []

            held = OwnFreeze(freeze["freeze_id"], freeze["kind"], freeze["status"],
                             renew_at(freeze) is not None and now >= renew_at(freeze)) if freeze else None
            made = decide(sure, held, rules_for("freeze"), confirm_rules(rules_for)) \
                if amount or sure is Certainty.INNOCENT else nothing_loose(asked > 0)
            used = made.fit or (next(iter(rules_for("release")), None) if made.act is Act.RELEASE else None)
            decisions.append({
                "account_id": account_id, "bank": bank, "act": made.act.value, "row": made.row, "why": made.why,
                "certainty": sure.value, "amount": amount, "freeze_id": freeze["freeze_id"] if freeze else None,
                "rule": used.rule.model_dump(mode="json") if used else None,
                "evidence": list(used.evidence) if used else list(proof.trace),
                "missing": list(made.missing), "rejected": list(made.rejected)})
    return Tick(decisions=decisions)


def renew_at(freeze: dict) -> datetime | None:
    """When to ask for more time. Early, because a renewal takes six minutes, and because one bank ended a
    freeze after two thirds of the time that its own circular promises."""
    if freeze["kind"] != "TEMPORARY" or not freeze["lapses_at"]:
        return None
    start = parse(freeze["extended_at"] or freeze["active_at"])
    return start + (parse(freeze["lapses_at"]) - start) * RENEW_AFTER


def confirm_rules(rules_for) -> list[Fit]:
    """Some banks never mention confirming. Then a freeze under review needs what a new lasting freeze needs."""
    return rules_for("confirm") or [f for f in rules_for("freeze") if f.rule.effect != "TEMPORARY"]


def _loose_money(state: Tick, account_id: str, freezes: list[dict]) -> tuple[int, int]:
    """Stolen money there that we neither hold nor have asked for, and what we have asked for.
    Never more than the account has free."""
    asked = sum(a["body"]["amount"] for a in state["actions"] if a["type"] == "REQUEST_FREEZE"
                and a["target"] == account_id and a["status"] in OPEN)
    loose = state["trace"]["held"].get(account_id, 0) - sum(f["amount"] for f in freezes) - asked
    account = state["accounts"].get(account_id, {})
    if "balance" in account:
        loose = min(loose, free_balance(account) - asked)
    return max(0, loose), asked


def free_balance(account: dict) -> int:
    """`balance` still contains frozen money, so live freezes are taken off."""
    live = sum(f["amount"] for f in account["freezes"] if f["status"] in ("STARTING", "ACTIVE", "UNDER_REVIEW"))
    return account["balance"] - live
