"""Writing down what we know, what we decided, and why: `explain` before we act, `record` at the end."""
from langgraph.runtime import Runtime
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.city.clock import minutes
from app.core.ids import bank_of
from app.core.rules import documents_of
from app.graphs.context import Context
from app.graphs.nodes.closing import secured, summarise
from app.graphs.nodes.state import Tick
from app.store import db
from app.store.records import step

VERDICTS = {"theft": "We think this was a theft", "unsure": "We are not sure yet", "not_theft": "We think this was not a theft",
            "honest": "The money looks honest", "stolen": "The money does not look honest",
            "unclear": "It is not clear where the money came from"}


def _decided(state: Tick) -> dict[str, str]:
    return {f"{d['account_id']}:{d['freeze_id'] or ''}":
               f"{d['row']}|{(d['rule'] or {}).get('doc_id')}|{d['freeze_id']}" for d in state["decisions"]}


async def explain(state: Tick, runtime: Runtime[Context]) -> Tick:
    """The trace, the verdict and the decisions. They come before the actions that follow from them."""
    run, case = runtime.context.run, state["case"]
    refs = [t["ref"] for t in state["disputed"]]
    async with db.tx() as conn:
        # If we died right after this and the node runs again, its steps are already there.
        first = await conn.execute(
            "UPDATE cases SET summary = summary || jsonb_build_object('explained', %s::int) WHERE case_uid = %s"
            " AND coalesce((summary->>'explained')::int, -1) <> %s", (state["tick_no"], case["case_uid"], state["tick_no"]))
        if not first.rowcount:
            return Tick()
        for note in state["notes"]:
            await step(conn, run.uid, case["case_uid"], run.now(), note["type"], note["title"],
                       result=note.get("result"), reason=note.get("reason"))
        new = [ref for ref in refs if ref not in case["disputed"]]
        if new:
            title = "More payments of the same theft" if case["disputed"] else "The disputed payment is clear"
            reason = ("They left the same account at about the same time, and they fit what the caller says."
                      if case["disputed"] else f"Found by {state['how_found']}.")
            await step(conn, run.uid, case["case_uid"], run.now(), "TRANSFER_FOUND", title, result=", ".join(new),
                       reason=reason, evidence=new)
        await _trace_step(conn, run, case, state, summarise(state))
        if state["assessed"]:
            await _verdict_step(conn, run, case, state)
        await _decision_steps(conn, run, case, state, case["summary"].get("decided") or {}, _decided(state))
    return Tick()


async def record(state: Tick, runtime: Runtime[Context]) -> Tick:
    """What the next tick and the portal need to know. One transaction."""
    run, case, amounts = runtime.context.run, state["case"], dict(state["closing"])
    texts = amounts.pop("texts", None)
    down = state["facts_hash"] == "" and bool(state["disputed"] or case["kind"] == "UNFREEZE") and run.can_think()
    summary = {"amounts": amounts, "decided": _decided(state), "claims_hash": state.get("claims_hash"),
               "searched": state.get("searched"), "model_down": down}
    if texts:
        summary["closing_texts"] = texts
    refs = [t["ref"] for t in state["disputed"]]
    banks = {case["bank"], *(state.get("trace") or {}).get("banks", []), *(bank_of(t["from_account"]) for t in state["disputed"])}
    all_signals = [s | {"account_id": a} for a, group in state["signals"].items() for s in group]

    async with db.tx() as conn:
        await conn.execute(
            "UPDATE cases SET disputed = %s, verdict = %s, signals = %s, trace = %s, facts_hash = %s, summary = summary || %s,"
            " status = CASE WHEN status = 'CLOSED' THEN status ELSE %s END,"
            " tick_thread = NULL, failures = 0 WHERE case_uid = %s",
            (refs or case["disputed"], Jsonb(state["verdict"]), Jsonb(all_signals), Jsonb(state.get("trace")),
             state.get("facts_hash"), Jsonb(summary), "SECURED" if secured(amounts) else "OPEN", case["case_uid"]))
        for bank in filter(None, banks):
            await conn.execute("INSERT INTO case_banks VALUES (%s, %s) ON CONFLICT DO NOTHING", (case["case_uid"], bank))
        await _remember_accounts(conn, run, state)
        await _links(conn, run, case, state)
        if down:
            await conn.execute("INSERT INTO timers (case_uid, run_uid, purpose, due_at) VALUES (%s, %s, 'assess again', %s)"
                               " ON CONFLICT (case_uid, purpose) DO UPDATE SET due_at = excluded.due_at",
                               (case["case_uid"], run.uid, run.now() + minutes(1)))
        if state["assessed"] and case["kind"] == "UNFREEZE":
            # The theft case that holds the freeze must hear what the owner said.
            await conn.execute("UPDATE cases SET dirty = true WHERE run_uid = %s AND kind = 'THEFT' AND status <> 'CLOSED'"
                               " AND jsonb_exists(trace->'accounts', %s)", (run.uid, case["subject_account"]))
    return Tick()


async def _trace_step(conn: AsyncConnection, run, case: dict, state: Tick, amounts: dict) -> None:
    trace = state.get("trace")
    before = {e["ref"] for e in (case["trace"] or {}).get("edges", [])}
    if not trace or not trace["edges"] or {e["ref"] for e in trace["edges"]} == before:
        return
    new = [e for e in trace["edges"] if e["ref"] not in before]
    places = [f"{amount:,} Tk in {account}" for account, amount in trace["held"].items()]
    places += [f"{amounts['lost']:,} Tk taken as cash"] if amounts["lost"] else []
    places += [f"{amounts['returned']:,} Tk back with the owner"] if amounts["returned"] else []
    places += [f"{amounts['unseen']:,} Tk beyond what we can see"] if amounts["unseen"] else []
    await step(conn, run.uid, case["case_uid"], run.now(), "TRACE", "Followed the money", result="; ".join(places),
               reason="Where stolen and own money mix, we assume that the stolen money leaves first, except for small "
                      "everyday payments that the account's own money covers.",
               evidence=[e["ref"] for e in new],
               unknowns=["The trail ends at a bank that is not connected"] if amounts["unseen"] else [],
               detail={"edges": new})


def _view(verdict: dict | None) -> tuple | None:
    """What matters in a verdict: the label, and what we think of each account."""
    if not verdict:
        return None
    return (verdict.get("case_verdict") or verdict.get("money_is"),
            tuple(sorted((a["account_id"], a["involvement"]) for a in verdict.get("accounts", []))))


async def _verdict_step(conn: AsyncConnection, run, case: dict, state: Tick) -> None:
    """The model's own words go into `private`: they may name people, so only the caller's bank reads them."""
    verdict = state["verdict"]
    label = verdict.get("case_verdict") or verdict.get("money_is")
    evidence = list(dict.fromkeys(i for r in verdict["reasons"] for i in r["evidence_ids"]))
    used = verdict.get("officer_corrections_used") or []
    offered = {c["id"] for c in state["corrections"]}
    used = [n for n in used if n in offered]
    same = _view(case["verdict"]) == _view(verdict)
    title = "We looked again, and our view is the same" if same else VERDICTS[label]
    await step(conn, run.uid, case["case_uid"], run.now(), "VERDICT", title, evidence=evidence,
               result=(verdict.get("kind") or label).replace("_", " "),
               unknowns=verdict["unknowns"],
               detail={"private": {k: verdict.get(k) for k in (
                   "reasons", "accounts", "contradictions", "strongest_case_for_innocence",
                   "strongest_case_against_release", "what_would_settle_it", "kind", "next_info")},
                   "signs_of_theft": verdict.get("signs_of_theft"), "corrections_used": used,
                   "signals": {a: [s for s in group if s["points_to"]] for a, group in state["signals"].items()}})


async def _decision_steps(conn: AsyncConnection, run, case: dict, state: Tick, old: dict, new: dict) -> None:
    """Only decisions that changed: the same line every minute would bury the ones that matter."""
    for key, decision in zip(new, state["decisions"]):
        if old.get(key) == new[key]:
            continue
        rule = decision["rule"] or {}
        await step(
            conn, run.uid, case["case_uid"], run.now(), "DECISION", f"{decision['account_id']}: {decision['act'].lower()}",
            result=decision["row"], reason=decision["why"], account=decision["account_id"],
            documents=documents_of(rule), evidence=decision["evidence"],
            detail={"certainty": decision["certainty"], "amount": decision["amount"], "missing": decision["missing"],
                    "rejected": decision["rejected"],
                    "rule": {k: rule.get(k) for k in ("doc_id", "situation", "quote", "effect")} if rule else None})


async def _remember_accounts(conn: AsyncConnection, run, state: Tick) -> None:
    """What each bank told us about its accounts. The portal shows it to that bank only."""
    victim = (state.get("victim") or {}).get("account")
    for account in [*state["accounts"].values(), *([victim] if victim else [])]:
        kept = {k: account.get(k) for k in ("account_id", "bank", "view", "type", "opened", "owner", "balance", "sim_changed")}
        await conn.execute("INSERT INTO lookups (run_uid, account_id, data, city_at) VALUES (%s, %s, %s, %s)"
                           " ON CONFLICT (run_uid, account_id) DO UPDATE SET data = excluded.data, city_at = excluded.city_at",
                           (run.uid, account["account_id"], Jsonb(kept), run.now()))


async def _links(conn: AsyncConnection, run, case: dict, state: Tick) -> None:
    """Cases whose money reached the same account belong together, but stay separate cases."""
    twin = case["summary"].get("covered_by")
    if twin:
        await _link(conn, run, case["case_uid"], twin, "", "Both cases are about the same theft or freeze.")
    mine = set((state.get("trace") or {}).get("accounts", []))
    for other in state["others"]:
        theirs = set((other["trace"] or {}).get("accounts") or []) | {other["subject_account"]} - {None}
        for account_id in sorted(mine & theirs):
            await _link(conn, run, case["case_uid"], other["case_uid"], account_id,
                        "Money from both cases reached the same account.")


async def _link(conn: AsyncConnection, run, case_uid: str, other_uid: str, account_id: str, why: str) -> None:
    first, second = sorted((case_uid, other_uid))
    made = await conn.execute("INSERT INTO case_links (run_uid, case_a, case_b, account_id) VALUES (%s, %s, %s, %s)"
                              " ON CONFLICT DO NOTHING", (run.uid, first, second, account_id))
    if not made.rowcount:
        return
    for uid in (first, second):
        await step(conn, run.uid, uid, run.now(), "LINK", "Linked to another case", account=account_id or None,
                   result=account_id or None, reason=why, detail={"case": second if uid == first else first})
    if account_id:             # the other case may weigh what we know about this account
        await conn.execute("UPDATE cases SET dirty = true WHERE case_uid = %s AND status <> 'CLOSED'", (other_uid,))
