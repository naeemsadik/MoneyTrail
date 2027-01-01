"""Turning decisions into planned actions. Each row and its step are written together, then sent.

Nothing is sent from here: the outbox does that, so a slow bank never holds up a decision.
"""
import asyncio
from datetime import datetime, timedelta

from langgraph.runtime import Runtime
from psycopg import AsyncConnection

from app.city.clock import minutes, parse
from app.core.gate import Act, Certainty
from app.core.ids import bank_of
from app.core.rules import Rule, applies, documents_of
from app.graphs.context import Context
from app.graphs.nodes.state import Tick
from app.graphs.nodes.theft import free_balance, renew_at
from app.runtime.outbox import OPEN, TAKES, plan, title_of
from app.store import db
from app.store.records import step

WATCH_MINUTES, RENEW_BEFORE = 30, 3
DOWN = ("BANK_UNAVAILABLE", "CITY_UNREACHABLE")      # it did not happen now, but it may later
# Whatever a rule needs is turned into the question that can bring it.
QUESTION_FOR = {"STATEMENT": "HOW_IT_HAPPENED", "FILE": "PAYMENT_PROOF", "POLICE_REPORT": "POLICE_REPORT"}


def tried(state: Tick, type: str, target: str) -> list[dict]:
    return [a for a in state["actions"] if a["type"] == type and a["target"] == target]


def is_open(state: Tick, type: str, target: str) -> bool:
    return any(a["status"] in OPEN for a in tried(state, type, target))


async def prepare(state: Tick, runtime: Runtime[Context]) -> Tick:
    """Before the verdict: what is useful in every case. It saves the minutes the thinking takes."""
    if state["case"]["summary"].get("stands_aside"):
        return Tick()
    run = runtime.context.run
    async with db.tx() as conn:
        planned = await _watch(conn, runtime.context, state, list((state.get("trace") or {}).get("held", {})))
        if state["case"]["kind"] == "UNFREEZE":
            wanted = ["SOURCE_OF_MONEY"]
        else:
            wanted = ["HOW_IT_HAPPENED"] if state["disputed"] else ["TRANSACTION_ID", "AMOUNT_AND_TIME"]
        planned += await _ask(conn, run, state, wanted, "We ask at once, because an answer takes five city minutes.")
    return Tick(planned=state["planned"] + planned)


async def dispatch(state: Tick, runtime: Runtime[Context]) -> Tick:
    """After the verdict: what the gate decided."""
    ctx, run, planned = runtime.context, runtime.context.run, list(state["planned"])
    await _tell_city_about_messages(ctx, state)
    fresh = await _fresh_accounts(ctx, state)
    async with db.tx() as conn:
        for decision in state["decisions"]:
            act = Act(decision["act"])
            if act is Act.FREEZE:
                planned += await _freeze(conn, ctx, state, decision, fresh[decision["account_id"]])
            elif act is Act.CONFIRM:
                planned += await _confirm(conn, run, state, decision)
            elif act is Act.RENEW:
                planned += await _renew(conn, run, state, decision)
            elif act is Act.RELEASE:
                planned += await _release(conn, run, state, decision)
            elif act is Act.ESCALATE:
                planned += await _escalate(conn, run, state, decision)
            reason = f"{decision['why']} Still needed for {decision['account_id']}."
            wanted = [_question(need) for need in decision["missing"]]
            planned += await _ask(conn, run, state, wanted, reason)
        settled = all(d["act"] in (Act.WAIT, Act.LEAVE, Act.RELEASE) for d in state["decisions"])
        if state["verdict"].get("next_info") and not settled and state["verdict"]["case_verdict"] == "unsure":
            planned += await _ask(conn, run, state, [state["verdict"]["next_info"]], "The answer could settle the doubt.")
        await _set_timers(conn, run, state)
    return Tick(planned=planned)


# --- one function for each kind of action ------------------------------------------------------

async def _record(conn, run, state, type, target, purpose, body, *, reason, account=None, amount=None, rule=None,
                  evidence=()) -> list[int]:
    """Plan the action and write its step in the same transaction. A repeat writes neither."""
    if any(a["status"] == "FAILED" and (a["error"] == "TOO_LATE" or a["error"] not in DOWN and a["body"] == body)
           for a in tried(state, type, target)):
        return []              # a final no stays a no: asking the same again would go round in circles
    row = await plan(conn, run, state["case_uid"], type, target, purpose, body)
    if row is None:
        return []
    title = title_of(type, target) + (f": {amount:,} Tk" if amount else "")
    await step(conn, run.uid, state["case_uid"], run.now(), "ACTION", title, reason=reason, account=account,
               documents=documents_of(rule), evidence=evidence, outbox_id=row,
               detail={"rule": {k: rule[k] for k in ("doc_id", "situation", "quote", "effect")}} if rule else {})
    return [row]


async def _freeze(conn: AsyncConnection, ctx: Context, state: Tick, d: dict, account: dict) -> list[int]:
    run, target, rule = ctx.run, d["account_id"], Rule(**d["rule"])
    before = tried(state, "REQUEST_FREEZE", target)
    more = any(a["status"] in (*OPEN, "DONE") for a in before)
    if (more and rule.more_requests == "FORBIDDEN") or not _may_try_again(before):
        return []
    # Two cases may want money from one account. Only the amount and the row are under the lock.
    await db.lock(conn, "account", run.uid, target)
    open_now = await (await conn.execute(
        "SELECT coalesce(sum((body->>'amount')::bigint), 0) AS planned FROM outbox WHERE run_uid = %s AND target = %s"
        " AND type = 'REQUEST_FREEZE' AND status = ANY(%s)", (run.uid, target, list(OPEN)))).fetchone()
    amount = d["amount"]
    if "balance" in account:
        amount = min(amount, free_balance(account) - int(open_now["planned"]))
    if amount <= 0 or not applies(rule, d["bank"], "freeze", amount, run.now()):
        # The money moved since we looked. Forget what we knew and trace it again at once.
        ctx.lookups.forget(target)
        if amount < d["amount"]:
            await conn.execute("INSERT INTO timers (case_uid, run_uid, purpose, due_at) VALUES (%s, %s, 'look again', %s)"
                               " ON CONFLICT (case_uid, purpose) DO UPDATE SET due_at = excluded.due_at",
                               (state["case_uid"], run.uid, run.now() + timedelta(seconds=20)))
        return []
    planned: list[int] = []
    for number, part in enumerate(_parts(amount, rule), len(before) + 1):
        body = {"type": "REQUEST_FREEZE", "account_id": target, "amount": part, "basis": rule.basis,
                "evidence": d["evidence"]} | ({"channel": "NIGHT"} if rule.channel_night else {})
        if any(a["status"] == "REFUSED" and _same_request(a["body"], body) for a in before):
            continue           # the bank has already said no to exactly this
        planned += await _record(conn, run, state, "REQUEST_FREEZE", target, f"freeze:{number}",
                                 body | {"_minutes": rule.duration_minutes}, reason=d["why"], account=target,
                                 amount=part, rule=d["rule"], evidence=d["evidence"])
    return planned


def _parts(amount: int, rule: Rule) -> list[int]:
    """More than one request may hold: several requests, unless the bank takes only one for an account."""
    limit = rule.per_request_limit
    if not limit or amount <= limit:
        return [amount]
    if rule.more_requests == "FORBIDDEN":
        return [limit]
    return [limit] * (amount // limit) + ([amount % limit] if amount % limit else [])


def _may_try_again(before: list[dict]) -> bool:
    """One corrected try for each reason. While a bank is down, wait a little longer each time."""
    reasons = [(a["result"] or {}).get("reason") for a in before if a["status"] == "REFUSED"]
    if "DUPLICATE_REQUEST" in reasons or any(reasons.count(r) > 1 for r in reasons):
        return False
    down = [a for a in before if a["status"] == "FAILED" and a["error"] in DOWN]
    if down and before[-1] is down[-1]:
        waited = datetime.now().astimezone() - datetime.fromisoformat(down[-1]["created_at"])
        return waited > timedelta(seconds=min(2 ** len(down), 20))
    return True


def _same_request(old: dict, new: dict) -> bool:
    return all(old.get(k) == new.get(k) for k in ("amount", "basis", "evidence", "channel"))


async def _confirm(conn: AsyncConnection, run, state: Tick, d: dict) -> list[int]:
    target, before = d["freeze_id"], tried(state, "CONFIRM_FREEZE", d["freeze_id"])
    body = {"type": "CONFIRM_FREEZE", "freeze_id": target, "basis": Rule(**d["rule"]).basis,
            "evidence": d["evidence"]}
    if is_open(state, "CONFIRM_FREEZE", target) or any(
            a["status"] == "REFUSED" and _same_request(a["body"], body) for a in before):
        return []
    return await _record(conn, run, state, "CONFIRM_FREEZE", target, f"confirm:{len(before) + 1}", body,
                         reason=d["why"], account=d["account_id"], rule=d["rule"], evidence=d["evidence"])


async def _renew(conn: AsyncConnection, run, state: Tick, d: dict) -> list[int]:
    """Asking again in the same case extends a temporary freeze. The amount stays the same."""
    target, rule, before = d["account_id"], Rule(**d["rule"]), tried(state, "REQUEST_FREEZE", d["account_id"])
    if rule.more_requests == "FORBIDDEN" or is_open(state, "REQUEST_FREEZE", target) or not _may_try_again(before):
        return []
    body = {"type": "REQUEST_FREEZE", "account_id": target, "amount": d["amount"], "basis": rule.basis,
            "evidence": d["evidence"], "_minutes": rule.duration_minutes} | ({"channel": "NIGHT"} if rule.channel_night else {})
    return await _record(conn, run, state, "REQUEST_FREEZE", target, f"freeze:{len(before) + 1}", body,
                         reason=d["why"], account=target, amount=d["amount"], rule=d["rule"], evidence=d["evidence"])


async def _release(conn: AsyncConnection, run, state: Tick, d: dict) -> list[int]:
    target, before = d["freeze_id"], tried(state, "RELEASE_FREEZE", d["freeze_id"])
    if is_open(state, "RELEASE_FREEZE", target) or len([a for a in before if a["status"] == "REFUSED"]) > 1:
        return []
    evidence = list(dict.fromkeys(d["evidence"] + [d["account_id"]]))
    body = {"type": "RELEASE_FREEZE", "freeze_id": target, "reason": d["why"], "evidence": evidence}
    return await _record(conn, run, state, "RELEASE_FREEZE", target, f"release:{len(before) + 1}", body,
                         reason=d["why"], account=d["account_id"], evidence=evidence)


async def _escalate(conn: AsyncConnection, run, state: Tick, d: dict) -> list[int]:
    """Approval takes eight city minutes, so it is asked for while other proof is still on its way, and on
    signs alone. It freezes nothing by itself."""
    target, before = d["account_id"], tried(state, "ESCALATE", d["account_id"])
    body = {"type": "ESCALATE", "account_id": target, "amount": d["amount"], "evidence": d["evidence"]}
    if d["certainty"] not in (Certainty.SURE, Certainty.SIGNS) or not d["evidence"] or is_open(state, "ESCALATE", target) or any(
            a["status"] == "REFUSED" and _same_request(a["body"], body) for a in before):
        return []
    return await _record(conn, run, state, "ESCALATE", target, f"approval:{len(before) + 1}", body,
                         reason="The bank's rule wants an approval for this amount.", account=target,
                         amount=d["amount"], rule=d["rule"], evidence=d["evidence"])


def _question(need: str) -> str | None:
    """`A|B` means one of them is enough: take the first that a caller can bring."""
    for option in need.split("|"):
        if option.startswith("STATEMENT:"):
            return option.split(":", 1)[1]
        if option in QUESTION_FOR:
            return QUESTION_FOR[option]
    return None


async def _ask(conn: AsyncConnection, run, state: Tick, wanted: list[str | None], reason: str) -> list[int]:
    """Ask each thing once, and never for what we already have."""
    planned: list[int] = []
    if run.minutes_left() <= TAKES["ASK_CALLER"]:
        return planned         # no answer could arrive before the end
    known = {"TRANSACTION_ID", "AMOUNT_AND_TIME", "RECIPIENT"} if state.get("disputed") else set()
    have = {e["info"] for e in state["evidence"]} | known
    for info in dict.fromkeys(w for w in wanted if w):
        if info in have or info == "ONE_TIME_CODE":
            continue           # the login already proves who writes, so a code would prove nothing more
        before = tried(state, "ASK_CALLER", info)
        if any(a["status"] != "FAILED" for a in before) or len(before) > 2:
            continue
        message_id = state["messages"][0]["message_id"]
        planned += await _record(conn, run, state, "ASK_CALLER", info, f"ask:{message_id}:{len(before) + 1}",
                                 {"type": "ASK_CALLER", "info": info, "message_id": message_id}, reason=reason)
    return planned


async def _watch(conn: AsyncConnection, ctx: Context, state: Tick, accounts: list[str]) -> list[int]:
    run, planned = ctx.run, []
    ends = {w["account_id"]: parse(w["ends_at"]) for w in state["watches"]}
    for account_id in accounts:
        before = tried(state, "WATCH_ACCOUNT", account_id)
        refused = any(a["error"] == "BANK_NOT_CONNECTED" for a in before)
        still_on = account_id in ends and ends[account_id] > run.now() + minutes(RENEW_BEFORE)
        if refused or still_on or run.minutes_left() < RENEW_BEFORE or is_open(state, "WATCH_ACCOUNT", account_id):
            continue
        planned += await _record(
            conn, run, state, "WATCH_ACCOUNT", account_id, f"watch:{len(before) + 1}",
            {"type": "WATCH_ACCOUNT", "account_id": account_id, "minutes": WATCH_MINUTES},
            reason="Stolen money may lie here. We want to hear at once when it moves.", account=account_id)
    return planned


# --- around the actions ------------------------------------------------------------------------

async def _fresh_accounts(ctx: Context, state: Tick) -> dict[str, dict]:
    """A last look at each account just before its money is frozen."""
    wanted = sorted({d["account_id"] for d in state["decisions"] if d["act"] == Act.FREEZE})
    return dict(zip(wanted, await asyncio.gather(*(ctx.account(a, fresh=True) for a in wanted))))


async def _tell_city_about_messages(ctx: Context, state: Tick) -> None:
    """Messages that joined after the case was opened."""
    case_id = state["case"]["city_case_id"]
    for message in state["messages"]:
        if case_id and not message["in_city_case"]:
            await ctx.run.city.add_message(ctx.run.run_id, case_id, message["message_id"])
            await db.run("UPDATE messages SET in_city_case = true WHERE run_uid = %s AND message_id = %s",
                         ctx.run.uid, message["message_id"])


async def _set_timers(conn: AsyncConnection, run, state: Tick) -> None:
    """When to look at this case again if nothing happens before."""
    due: dict[str, datetime] = {}
    held = (state.get("trace") or {}).get("held", {})
    for watch in state["watches"]:
        if watch["account_id"] in held:
            due[f"renew watch {watch['account_id']}"] = parse(watch["ends_at"]) - minutes(RENEW_BEFORE - 1)
    for freeze in state["freezes"]:
        if freeze["lapses_at"]:
            due[f"confirm {freeze['freeze_id']}"] = parse(freeze["lapses_at"]) - minutes(4)
        if renew_at(freeze):
            due[f"renew {freeze['freeze_id']}"] = renew_at(freeze)
    for account_id in held:
        if bank_of(account_id) not in run.connected:
            due[f"look at {account_id}"] = run.now() + minutes(2)   # nobody tells us, so we look
    if any(a["error"] == "BANK_UNAVAILABLE" and a["status"] == "FAILED" for a in state["actions"]):
        due["bank was down"] = run.now() + minutes(1)
    for purpose, at in due.items():
        if at > run.now():
            await conn.execute("INSERT INTO timers (case_uid, run_uid, purpose, due_at) VALUES (%s, %s, %s, %s)"
                               " ON CONFLICT (case_uid, purpose) DO UPDATE SET due_at = excluded.due_at",
                               (state["case_uid"], run.uid, purpose, at))
