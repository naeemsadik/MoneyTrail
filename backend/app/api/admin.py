"""The admin panel, for the service's own team: who has access, what happens, what failed, what it costs.

The admin runs the service and is not a bank. So there are no customer names, messages or reasons here.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.auth import admin
from app.store import db, private_check

router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


@router.get("/banks")
async def banks() -> dict:
    found = await db.rows(
        "SELECT b.bank, b.name, b.status, b.changed_at,"
        " (SELECT count(*) FROM case_banks cb WHERE cb.bank = b.bank) AS cases,"
        " (SELECT count(*) FROM freezes f WHERE f.bank = b.bank AND f.case_uid IS NOT NULL) AS freezes,"
        " (SELECT count(*) FROM notices n WHERE n.bank = b.bank AND n.removed_at IS NULL) AS notices"
        " FROM banks b ORDER BY b.name")
    people = await db.rows("SELECT id, name, email, bank, status, created_at FROM users WHERE role = 'OFFICER' ORDER BY id")
    return {"banks": [b | {"changed_at": b["changed_at"] and b["changed_at"].isoformat(), "officers": [
        {**p, "created_at": p["created_at"].isoformat()} for p in people if p["bank"] == b["bank"]]} for b in found]}


@router.post("/banks/{bank}/{action}")
async def change_bank(bank: str, action: str) -> dict:
    """Suspending closes the portal of a bank. Its cases go on: nobody's money waits for a click."""
    status = {"approve": "APPROVED", "suspend": "SUSPENDED"}.get(action)
    if status is None or not await db.run("UPDATE banks SET status = %s, changed_at = now() WHERE bank = %s", status, bank):
        raise HTTPException(404, "No such bank or action.")
    return {"bank": bank, "status": status}


@router.post("/officers/{user_id}/{action}")
async def change_officer(user_id: int, action: str) -> dict:
    """Approving the first officer of a bank also opens the bank's portal. A suspended bank stays suspended."""
    if action == "reject":
        await db.run("DELETE FROM sessions WHERE user_id = %s", user_id)
        done = await db.run("DELETE FROM users WHERE id = %s AND role = 'OFFICER'", user_id)
    elif action == "approve":
        done = await db.run("UPDATE users SET status = 'APPROVED' WHERE id = %s AND role = 'OFFICER'", user_id)
        await db.run("UPDATE banks SET status = 'APPROVED', changed_at = now() WHERE status IN ('NONE', 'PENDING')"
                     " AND bank = (SELECT bank FROM users WHERE id = %s)", user_id)
    else:
        done = 0
    if not done:
        raise HTTPException(404, "No such officer or action.")
    return {"id": user_id, "action": action}


@router.get("/private-data")
async def private_data() -> dict:
    """Searches our log, the database and the saved graph states for private data. Only counts come back."""
    return await private_check.search()


@router.get("/overview")
async def overview(request: Request) -> dict:
    """Runs, activity, failures and cost, straight from the tables."""
    engine = request.app.state.engine
    runs = await db.rows(
        "SELECT r.run_uid, r.run_id, r.connection, r.status, r.starts_at, r.ends_at, r.seconds_per_minute, r.created_at,"
        " (SELECT count(*) FROM messages m WHERE m.run_uid = r.run_uid) AS messages,"
        " (SELECT count(*) FROM cases c WHERE c.run_uid = r.run_uid) AS cases,"
        " (SELECT count(*) FROM cases c WHERE c.run_uid = r.run_uid AND c.status = 'CLOSED') AS closed,"
        " (SELECT count(*) FROM events e WHERE e.run_uid = r.run_uid AND e.status = 'NEW') AS waiting_events,"
        " (SELECT array_agg(bank ORDER BY bank) FROM run_banks b WHERE b.run_uid = r.run_uid AND connected_at IS NOT NULL) AS banks,"
        " (SELECT coalesce(sum(cost_usd), 0) FROM llm_calls l WHERE l.run_uid = r.run_uid) AS cost_usd"
        " FROM runs r ORDER BY r.created_at DESC LIMIT 30")
    for r in runs:
        run = await engine.runs.get(r["run_uid"]) if r["status"] != "ENDED" else None
        r["city_now"] = run.now().isoformat() if run and run.active else None
        r["cost_usd"] = float(r["cost_usd"])
        for k in ("starts_at", "ends_at", "created_at"):
            r[k] = r[k] and r[k].isoformat()
    activity = await db.rows(
        "SELECT s.id, s.city_at, s.type, s.bank, s.title, s.result, c.city_case_id, r.run_id, c.bank AS customer_bank"
        " FROM case_steps s JOIN cases c USING (case_uid) JOIN runs r ON r.run_uid = s.run_uid ORDER BY s.id DESC LIMIT 80")
    failures = await db.rows(
        "SELECT f.id, f.source, f.code, f.message, f.settled, f.at, r.run_id, c.city_case_id FROM failures f"
        " LEFT JOIN runs r USING (run_uid) LEFT JOIN cases c USING (case_uid) ORDER BY f.id DESC LIMIT 100")
    refusals = await db.rows(
        "SELECT o.id, o.type, o.target, o.error, o.body->>'basis' AS basis, o.city_at, r.run_id, c.city_case_id FROM outbox o"
        " JOIN runs r ON r.run_uid = o.run_uid JOIN cases c USING (case_uid) WHERE o.status = 'REFUSED' ORDER BY o.id DESC LIMIT 60")
    return {
        "runs": runs, "activity": [a | {"city_at": a["city_at"].isoformat()} for a in activity],
        "failures": [f | {"at": f["at"].isoformat()} for f in failures],
        "refusals": [f | {"city_at": f["city_at"].isoformat()} for f in refusals], "cost": await _cost(),
        "cities": [{"name": c.name} for c in engine.runs.cities.values()]}


async def _cost() -> dict:
    """What the model cost: in all, by purpose, and for each case as one number."""
    total = await db.row("SELECT coalesce(sum(cost_usd), 0) AS usd, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS failed,"
                         " count(*) FILTER (WHERE cost_usd IS NULL) AS price_missing,"
                         " coalesce(sum(input_tokens), 0) AS input_tokens, coalesce(sum(cached_tokens), 0) AS cached_tokens,"
                         " coalesce(sum(output_tokens), 0) AS output_tokens FROM llm_calls")
    purposes = await db.rows("SELECT purpose, model, count(*) AS calls, count(*) FILTER (WHERE NOT ok) AS failed,"
                             " sum(cost_usd) AS usd, round(avg(ms)) AS avg_ms FROM llm_calls GROUP BY purpose, model ORDER BY 5 DESC NULLS LAST")
    cases = await db.rows("SELECT c.case_uid, c.city_case_id, c.kind, c.outcome, c.status, c.bank, r.run_id, count(*) AS calls, sum(l.cost_usd) AS usd"
                          " FROM llm_calls l JOIN cases c USING (case_uid) JOIN runs r ON r.run_uid = c.run_uid"
                          " GROUP BY c.case_uid, r.run_id, r.created_at ORDER BY r.created_at DESC, 9 DESC NULLS LAST LIMIT 100")
    outside = await db.row("SELECT coalesce(sum(cost_usd) FILTER (WHERE run_uid IS NULL), 0) AS library,"
                           " coalesce(sum(cost_usd) FILTER (WHERE run_uid IS NOT NULL AND case_uid IS NULL), 0) AS questions FROM llm_calls")
    def money(r: dict) -> dict:
        return {k: float(v) if k in ("usd", "library", "questions", "avg_ms") and v is not None else v for k, v in r.items()}
    return {"total": money(total), "purposes": [money(p) for p in purposes], "cases": [money(c) for c in cases], "outside": money(outside)}
