"""The facts the LLM sees: bank records on one side, claims on the other, and the ids it may use."""
import hashlib
import json

from app.core.ids import transfers_in
from app.graphs.nodes.state import Tick


def claims(state: Tick) -> dict:
    """What people said. The order of callers is kept, so that "caller 1" stays the same person."""
    who = {c: f"caller {i + 1}" for i, c in enumerate(dict.fromkeys(m["customer_id"] for m in state["messages"]))}
    by_message = {m["message_id"]: who[m["customer_id"]] for m in state["messages"]}
    left = {t["from_account"] for t in state["disputed"]}

    def owns(message: dict) -> bool | str:
        return bool(left & set(message["accounts"])) if left else "not known yet"

    return {
        "messages": [{"from": who[m["customer_id"]], "owns_the_account_the_money_left": owns(m), "text": m["text"]}
                     for m in state["messages"]],
        "answers": [
            {"id": e["evidence_id"], "from": by_message.get(e["message_id"], "caller 1"),
             "asked_for": e["info"], "kind": e["kind"].lower(),
             "text": e["text"] if e["text"] is not None else "(this file could not be read yet)"}
            for e in state["evidence"] if e["kind"] in ("STATEMENT", "FILE")],
        "no_answer_to": [a["target"] for a in state["actions"]
                         if a["type"] == "ASK_CALLER" and (a["result"] or {}).get("status") == "NONE"],
    }


def account_facts(account: dict, listing: list[dict], signals: list[dict], keep: int = 14) -> dict:
    """One account: what it is, its signals, and its latest transfers. Older ones only as counts."""
    shown = {k: account[k] for k in ("account_id", "bank", "view", "type", "opened", "owner", "balance", "sim_changed")
             if k in account}
    lines = [
        " ".join(str(part) for part in (
            t["ref"], t["at"][5:16].replace("T", " "), t["dir"], f"{t['amount']:,}", t.get("other") or t["other_bank"],
            f"note: {t['memo']}" if t.get("memo") else "",
            f"dealt before: {t['dealt_before']}" if "dealt_before" in t else "") if part)
        for t in sorted(listing, key=lambda t: t["at"], reverse=True)[:keep]]
    return {**shown, "monthly": account["monthly"][-7:], "latest_transfers": lines, "signals": signals}


def corrections_for(state: Tick, signals: list[dict], keep: int = 3) -> list[dict]:
    """Officer corrections from earlier cases at this bank whose signals look most like these."""
    def leaning(items: list[dict]) -> set[tuple]:
        return {(s["name"], s["points_to"]) for s in items if s.get("points_to")}
    mine = leaning(signals)
    scored = []
    for c in state["corrections"]:
        theirs = leaning(c["signals"])
        alike = len(mine & theirs) / max(len(mine | theirs), 1)
        if alike >= 0.4:
            scored.append((alike, c))
    return [{"number": c["id"], "case_kind": c["case_kind"], "officer_says": c["text"]}
            for _, c in sorted(scored, key=lambda x: (-x[0], -x[1]["id"]))[:keep]]


def digest(facts: dict) -> str:
    """Same facts, same verdict: then there is no need to pay for another one."""
    return hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def clean_reasons(reasons: list[dict], facts: dict) -> tuple[list[dict], list[str]]:
    """Keep only ids of evidence. Returns the ids that are made up: they stand nowhere in the records and documents
    that the model saw. A document's id is not made up, but it is no evidence either."""
    allowed = set(facts["evidence_ids"])
    shown = json.dumps([v for k, v in facts.items() if k != "claims"], ensure_ascii=False, default=str)
    unknown = [i for r in reasons for i in r["evidence_ids"] if i not in allowed and i not in shown]
    kept = [{**r, "evidence_ids": [i for i in r["evidence_ids"] if i in allowed]} for r in reasons]
    return [r for r in kept if r["evidence_ids"] or not unknown], unknown


def refs_in_answers(state: Tick) -> list[str]:
    """Transfer ids the caller gave in an answer. Whether they are real is checked later."""
    return [ref for e in state["evidence"] if e["text"] for ref in transfers_in(e["text"])]
