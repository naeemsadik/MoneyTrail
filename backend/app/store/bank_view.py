"""What one bank may see of a case. Every bank route gets its data from here, never from raw rows.

A case can cross banks. Each bank needs enough to act on its own accounts, and no more:

    its own accounts, transfers and freezes    in full
    the other side                             bank name, masked account id, amount, time, status
    the customer's words and files             only the bank the customer wrote to
    what the model wrote about an account      only the bank that holds the account

Names of other banks' customers are also taken out of every text, in case the model used one.
"""
import re
from dataclasses import dataclass
from datetime import timedelta

from app.city.clock import iso
from app.core.ids import ACCOUNT, BANK_NAMES, bank_of
from app.store import db


@dataclass(frozen=True)
class Viewer:
    bank: str
    hidden_names: re.Pattern | None

    def owns(self, account_id: str | None) -> bool:
        return bool(account_id) and bank_of(account_id) == self.bank

    def account(self, account_id: str) -> str:
        """Another bank's account keeps its bank and its last two digits, enough to talk about it."""
        if self.owns(account_id) or not bank_of(account_id):
            return account_id
        prefix, number = account_id.split("-", 1)
        return f"{prefix}-••{number[-2:]}"

    def text(self, text: str | None) -> str | None:
        if not text:
            return text
        text = ACCOUNT.sub(lambda m: self.account(m.group(0)), text)
        return self.hidden_names.sub("[name hidden]", text) if self.hidden_names else text

    def texts(self, items: list | None) -> list[str]:
        return [self.text(i) for i in items or []]

    def whole(self, value):
        """Every text inside a value, however deep: the ids under a reason name other banks' accounts too."""
        if isinstance(value, dict):
            return {k: self.whole(x) for k, x in value.items()}
        if isinstance(value, list):
            return [self.whole(x) for x in value]
        return self.text(value) if isinstance(value, str) else value


async def viewer_for(bank: str, run_uid: str) -> Viewer:
    """Collect the names of everybody in this run who is not this bank's customer."""
    people = await db.rows(
        "SELECT data->>'owner' AS name FROM lookups WHERE run_uid = %s AND data->>'bank' <> %s AND data->>'owner' IS NOT NULL"
        " UNION SELECT customer_name FROM messages WHERE run_uid = %s AND bank <> %s", run_uid, bank, run_uid, bank)
    words = {p["name"] for p in people} | {w for p in people for w in p["name"].split() if len(w) >= 4}
    pattern = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return Viewer(bank, re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE) if words else None)


CASE_COLUMNS = ("SELECT c.*, r.run_id, r.connection, r.status AS run_status, r.seconds_per_minute,"
                " (SELECT coalesce(sum(cost_usd), 0) FROM llm_calls l WHERE l.case_uid = c.case_uid) AS cost_usd,"
                " (SELECT count(*) FROM llm_calls l WHERE l.case_uid = c.case_uid AND l.cost_usd IS NULL) AS cost_missing,"
                " (SELECT min(lapses_at) FROM freezes f WHERE f.run_uid = c.run_uid AND f.case_uid = c.case_uid"
                "   AND f.status IN ('ACTIVE', 'STARTING') AND f.kind = 'TEMPORARY') AS next_lapse,"
                " (SELECT count(DISTINCT CASE WHEN l.case_a = c.case_uid THEN l.case_b ELSE l.case_a END) FROM case_links l"
                "   WHERE c.case_uid IN (l.case_a, l.case_b)) AS linked"
                " FROM cases c JOIN runs r USING (run_uid) JOIN case_banks b USING (case_uid) WHERE b.bank = %s")


def _flags(case: dict, now) -> dict:
    """Urgent: stolen money can still move, or a freeze ends soon. Unsure: no clear verdict."""
    amounts, verdict = case["summary"].get("amounts") or {}, case["verdict"] or {}
    label = verdict.get("case_verdict") or verdict.get("money_is")
    live = case["status"] != "CLOSED"
    suspicious = label == "theft" or verdict.get("signs_of_theft")
    ending = bool(case["next_lapse"] and now and case["next_lapse"] - now < timedelta(minutes=8))
    return {"verdict": label, "urgent": live and (bool(amounts.get("moving") and suspicious) or ending),
            "unsure": label in ("unsure", "unclear") or (live and label is None and not case["summary"].get("stands_aside"))}


def _sentence(case: dict, v: Viewer) -> str:
    """What an officer should know in one line. Made by code from the amounts."""
    a, verdict = case["summary"].get("amounts") or {}, case["verdict"] or {}
    if case["summary"].get("stands_aside") == "REJECTED":
        return "Somebody asked about an account that is not theirs. We did not act on it and told them nothing about it."
    if case["summary"].get("stands_aside") == "DUPLICATE":
        return "Another case already covers this matter."
    if case["kind"] == "UNFREEZE":
        end = {"RELEASED": "The money was released.", "RELEASE_REFUSED": "The freeze stays."}.get(case["outcome"], "We are checking where it came from.")
        return f"The owner of {v.account(case['subject_account'])} asks for frozen money back. {end}"
    if not a.get("stolen"):
        return "A customer reports lost money. We do not know yet which payment it was."
    if verdict.get("case_verdict") == "not_theft" and not a["frozen"]:
        return f"{a['stolen']:,} Tk was disputed. We found no theft, so nobody's money is frozen."
    said = "stolen" if verdict.get("case_verdict") == "theft" else "disputed"
    parts = [f"{a['frozen']:,} Tk is frozen for good" if a["frozen"] else "", f"{a['temporary']:,} Tk is frozen for now" if a["temporary"] else "",
             f"{a['returned']:,} Tk came back" if a["returned"] else "", f"{a['lost']:,} Tk was taken as cash" if a["lost"] else "",
             f"{a['unseen']:,} Tk went where we cannot see" if a["unseen"] else "", f"{a['moving']:,} Tk can still move" if a["moving"] else ""]
    return f"{a['stolen']:,} Tk was {said}. " + ", ".join(p for p in parts if p) + "."


def _item(case: dict, v: Viewer, now) -> dict:
    return {
        "case_uid": case["case_uid"], "city_case_id": case["city_case_id"], "run_id": case["run_id"],
        "connection": case["connection"], "run_status": case["run_status"], "kind": case["kind"], "status": case["status"],
        "outcome": case["outcome"], "opened_at": case["opened_at"] and iso(case["opened_at"]),
        "closed_at": case["closed_at"] and iso(case["closed_at"]), "customer_bank": case["bank"],
        "is_own_customer": case["bank"] == v.bank, "amounts": case["summary"].get("amounts"), "sentence": _sentence(case, v),
        "cost_usd": float(case["cost_usd"]), "cost_missing": case["cost_missing"] > 0, "linked": case["linked"],
        "next_lapse": case["next_lapse"] and iso(case["next_lapse"]), **_flags(case, now)}


async def cases(bank: str, nows: dict) -> list[dict]:
    """All cases that concern the bank. Urgent ones first, then open ones, then the newest."""
    found = await db.rows(CASE_COLUMNS + " ORDER BY c.created_at DESC LIMIT 300", bank)
    viewers = {uid: await viewer_for(bank, uid) for uid in {c["run_uid"] for c in found}}
    items = [_item(c, viewers[c["run_uid"]], nows.get(c["run_uid"])) for c in found]
    return sorted(items, key=lambda i: (not i["urgent"], i["status"] == "CLOSED"))


async def case(bank: str, case_uid: str, now_of) -> dict | None:
    """One case as this bank may see it. None if it does not concern the bank: then it does not exist for it."""
    found = await db.row(CASE_COLUMNS + " AND c.case_uid = %s", bank, case_uid)
    if found is None:
        return None
    v, own = await viewer_for(bank, found["run_uid"]), found["bank"] == bank
    steps = await db.rows("SELECT * FROM case_steps WHERE case_uid = %s ORDER BY id", case_uid)
    messages = await db.rows("SELECT * FROM messages WHERE run_uid = %s AND case_uid = %s ORDER BY city_at", found["run_uid"], case_uid)
    evidence = await db.rows("SELECT evidence_id, kind, info, text, city_at FROM evidence WHERE case_uid = %s ORDER BY city_at", case_uid)
    accounts = await db.rows("SELECT data FROM lookups WHERE run_uid = %s AND account_id = ANY(%s)", found["run_uid"],
                             (found["trace"] or {}).get("accounts", []) + [found["subject_account"] or ""])
    freezes = await db.rows("SELECT * FROM freezes WHERE run_uid = %s AND case_uid = %s", found["run_uid"], case_uid)
    now = await now_of(found["run_uid"])
    corrections = await db.rows("SELECT id, step_id, text, author, created_at FROM corrections WHERE case_uid = %s AND bank = %s"
                                " ORDER BY id", case_uid, bank)
    return _item(found, v, now) | {
        "city_now": now and iso(now),
        "customer": {"id": found["customer_id"], "name": messages[0]["customer_name"] if messages else ""} if own else None,
        "messages": [{"id": m["message_id"], "at": iso(m["city_at"]), "from": m["customer_name"], "text": m["text"]}
                     for m in messages] if own else [],
        "evidence": [{"id": e["evidence_id"], "kind": e["kind"], "info": e["info"], "text": v.text(e["text"]), "at": iso(e["city_at"])}
                     for e in evidence] if own else [],
        "message_to_caller": found["message_to_caller"] if own else None,
        "report": v.text(found["report_to_bank"]) if own else None,
        "accounts": [a["data"] for a in accounts if a["data"]["bank"] == bank],
        "freezes": [freeze_view(f, v) for f in freezes], "money_map": money_map(found, freezes, v),
        "steps": [_step(s, v, own) for s in steps], "links": await _links(found, bank),
        "corrections": [c | {"created_at": c["created_at"].isoformat()} for c in corrections]}


def freeze_view(f: dict, v: Viewer) -> dict:
    return {"freeze_id": f["freeze_id"], "account_id": v.account(f["account_id"]), "bank": f["bank"], "amount": f["amount"],
            "kind": f["kind"], "status": f["status"], "case_uid": f["case_uid"], "own": f["bank"] == v.bank,
            "basis": f["basis"] if f["bank"] == v.bank else None, "lapses_at": f["lapses_at"] and iso(f["lapses_at"])}


def _step(s: dict, v: Viewer, own_customer: bool) -> dict:
    """A step at another bank shows that it happened and how it ended, not that bank's reasons."""
    mine = s["bank"] == v.bank or (s["bank"] is None and own_customer)
    detail, private = s["detail"], s["detail"].get("private") or {}
    shown = {"id": s["id"], "at": iso(s["city_at"]), "real_at": s["real_at"].isoformat(), "type": s["type"], "bank": s["bank"],
             "title": v.text(s["title"]), "result": v.text(s["result"]), "mine": mine, "reason": None, "documents": [], "evidence": [],
             "unknowns": [], "rule": None, "rejected": [], "missing": [], "certainty": None, "warning": None}
    if s["type"] == "VERDICT":
        shown |= {"signals": {a: v.whole(items) for a, items in (detail.get("signals") or {}).items() if v.owns(a)},
                  "corrections_used": detail.get("corrections_used") if own_customer else [],
                  "accounts": [
                      {"account_id": a["account_id"], "involvement": a["involvement"],
                       "reasons": v.whole(a["reasons"]),
                       "innocent": v.text(a["strongest_innocent_explanation"])}
                      for a in private.get("accounts") or [] if v.owns(a["account_id"])]}
    if not mine:
        return shown
    shown |= {"reason": v.text(s["reason"]), "documents": s["documents"], "evidence": [v.account(e) for e in s["evidence"]],
              "unknowns": v.texts(s["unknowns"]), "rule": detail.get("rule"), "rejected": v.texts(detail.get("rejected")),
              "missing": detail.get("missing") or [], "certainty": detail.get("certainty"), "warning": detail.get("warning")}
    if own_customer and private:
        shown["private"] = {
            "text": v.text(private.get("text")), "kind": private.get("kind"),
            "reasons": v.whole(private.get("reasons") or []),
            "contradictions": v.texts(private.get("contradictions")),
            "other_side": v.text(private.get("strongest_case_for_innocence") or private.get("strongest_case_against_release"))}
    return shown


def money_map(case: dict, freezes: list[dict], v: Viewer) -> dict:
    """Where the money went, bank by bank. Accounts get neutral keys, so a masked id cannot be looked up."""
    trace = case["trace"] or {}
    edges = trace.get("edges") or []
    keys: dict[str, str] = {}
    def key(account: str) -> str:
        return keys.setdefault(account, f"n{len(keys)}")
    links = [{"from": key(e["source"]), "to": key(e["target"]), "amount": e["stolen"], "at": e["at"], "ref": e["ref"]}
             for e in edges]
    first = {e["source"] for e in edges if e["ref"] in case["disputed"]}
    nodes = []
    for account, name in keys.items():
        held = trace["held"].get(account, 0)
        here = [f for f in freezes if f["account_id"] == account and f["status"] in ("ACTIVE", "STARTING", "UNDER_REVIEW")]
        good = sum(f["amount"] for f in here if f["kind"] == "PERMANENT" and f["status"] == "ACTIVE")
        kind = "cash" if account == "CASH" else "unseen" if account.startswith("?") else "victim" if account in first else "account"
        bank = "CASH" if kind == "cash" else account[1:] if kind == "unseen" else bank_of(account)
        nodes.append({
            "key": name, "kind": kind, "bank": bank, "bank_name": BANK_NAMES.get(bank, "Cash"), "own": v.owns(account),
            "label": {"cash": "Taken as cash", "unseen": "Cannot be seen"}.get(kind) or v.account(account),
            "amount": trace.get("lost", 0) if kind == "cash" else trace.get("returned", 0) if kind == "victim"
            else sum(e["stolen"] for e in edges if e["target"] == account) if kind == "unseen" else held,
            "frozen": good, "temporary": sum(f["amount"] for f in here) - good})
    return {"nodes": nodes, "edges": links}


async def _links(case: dict, bank: str) -> list[dict]:
    """The bank may open a linked case only if that case concerns it too. Otherwise it just knows there is one."""
    found = await db.rows(
        "SELECT l.account_id, c.case_uid, c.city_case_id, c.kind, c.status, c.bank,"
        " EXISTS (SELECT 1 FROM case_banks b WHERE b.case_uid = c.case_uid AND b.bank = %s) AS visible"
        " FROM case_links l JOIN cases c ON c.case_uid = CASE WHEN l.case_a = %s THEN l.case_b ELSE l.case_a END"
        " WHERE l.case_a = %s OR l.case_b = %s ORDER BY c.case_uid", bank, case["case_uid"], case["case_uid"], case["case_uid"])
    v = Viewer(bank, None)
    return [{"account_id": f["account_id"] and v.account(f["account_id"]), "case_uid": f["case_uid"] if f["visible"] else None,
             "city_case_id": f["city_case_id"] if f["visible"] else None, "kind": f["kind"], "status": f["status"],
             "customer_bank": f["bank"]} for f in found]
