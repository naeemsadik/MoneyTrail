"""The bank portal. HTTP only: what a bank may see is decided in store/bank_view.py."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.api.auth import officer
from app.city.clock import DHAKA
from app.core.ids import BANK_NAMES, may_make_rules
from app.library.store import count
from app.store import bank_view, db

router = APIRouter(prefix="/api/bank")


class Notice(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    body: str = Field(min_length=2, max_length=4000)


class Correction(BaseModel):
    step_id: int
    text: str = Field(min_length=5, max_length=1000)


async def _city_now(request: Request, run_uid: str) -> datetime | None:
    run = await request.app.state.engine.runs.get(run_uid)
    return run.now() if run and run.active else None


@router.get("/cases")
async def cases(request: Request, user: dict = Depends(officer)) -> dict:
    nows = {run.uid: run.now() for run in await request.app.state.engine.runs.open_runs() if run.active}
    return {"cases": await bank_view.cases(user["bank"], nows),
            "runs": [{"run_id": r.run_id, "connection": r.connection, "city_now": r.now().isoformat(), "ends_at": r.ends_at.isoformat()}
                     for r in await request.app.state.engine.runs.open_runs() if r.active]}


@router.get("/cases/{case_uid}")
async def case(case_uid: str, request: Request, user: dict = Depends(officer)) -> dict:
    found = await bank_view.case(user["bank"], case_uid, lambda uid: _city_now(request, uid))
    if found is None:
        raise HTTPException(404, "Your bank has no such case.")
    return found


@router.post("/cases/{case_uid}/corrections", status_code=201)
async def correct(case_uid: str, body: Correction, user: dict = Depends(officer)) -> dict:
    """An officer says that a decision was wrong, and why. Later similar cases at this bank get to hear it."""
    found = await db.row(
        "SELECT c.verdict, c.signals, c.kind, s.type FROM cases c JOIN case_banks b USING (case_uid)"
        " JOIN case_steps s ON s.case_uid = c.case_uid AND s.id = %s WHERE c.case_uid = %s AND b.bank = %s"
        " AND coalesce(s.bank, c.bank) = b.bank", body.step_id, case_uid, user["bank"])   # another bank's decision is theirs to judge
    if found is None:
        raise HTTPException(404, "Your bank has no such decision.")
    if found["type"] not in ("VERDICT", "DECISION"):
        raise HTTPException(422, "Only a verdict or a decision can be corrected.")
    own = [s for s in found["signals"] or [] if s.get("points_to")]
    made = await db.row(
        "INSERT INTO corrections (bank, case_uid, step_id, case_kind, signals, text, author) VALUES (%s, %s, %s, %s, %s, %s, %s)"
        " RETURNING id", user["bank"], case_uid, body.step_id, (found["verdict"] or {}).get("kind") or found["kind"].lower(),
        Jsonb(own), body.text.strip(), user["name"])
    return {"id": made["id"]}


@router.get("/corrections")
async def corrections(user: dict = Depends(officer)) -> dict:
    """Each correction, and the later cases in which it was used."""
    found = await db.rows(
        "SELECT k.id, k.case_uid, k.case_kind, k.text, k.author, k.created_at, c.city_case_id, r.run_id,"
        " (SELECT coalesce(jsonb_agg(jsonb_build_object('case_uid', u.case_uid, 'name', concat_ws(' ', u.run_id, u.city_case_id))"
        "   ORDER BY u.created_at DESC), '[]') FROM (SELECT DISTINCT o.case_uid, o.city_case_id, o.created_at, q.run_id"
        "   FROM case_steps s JOIN case_banks b USING (case_uid) JOIN cases o USING (case_uid) JOIN runs q ON q.run_uid = o.run_uid"
        "   WHERE s.type = 'VERDICT' AND b.bank = k.bank AND s.detail->'corrections_used' @> to_jsonb(k.id)) u) AS used_in"
        " FROM corrections k JOIN cases c USING (case_uid) JOIN runs r USING (run_uid) WHERE k.bank = %s ORDER BY k.id DESC",
        user["bank"])
    return {"corrections": [f | {"created_at": f["created_at"].isoformat()} for f in found]}


@router.get("/freezes")
async def freezes(request: Request, user: dict = Depends(officer)) -> dict:
    """Freezes at this bank, whoever asked for them."""
    found = await db.rows(
        "SELECT f.*, r.run_id, r.status AS run_status, c.city_case_id FROM freezes f JOIN runs r USING (run_uid)"
        " LEFT JOIN cases c USING (case_uid) WHERE f.bank = %s ORDER BY f.updated_at DESC LIMIT 300", user["bank"])
    items = []
    for f in found:
        now = await _city_now(request, f["run_uid"])
        viewer = bank_view.Viewer(user["bank"], None)
        items.append(bank_view.freeze_view(f, viewer) | {
            "run_id": f["run_id"], "run_status": f["run_status"], "city_case_id": f["city_case_id"],
            "minutes_left": round((f["lapses_at"] - now).total_seconds() / 60, 1) if now and f["lapses_at"] else None})
    return {"freezes": items}


@router.get("/messages")
async def messages(user: dict = Depends(officer)) -> dict:
    """Messages of this bank's customers that only needed an answer."""
    found = await db.rows(
        "SELECT m.message_id, m.customer_name, m.text, m.reply, m.city_at, m.replied_at, m.understanding, r.run_id,"
        " (SELECT coalesce(sum(cost_usd), 0) FROM llm_calls l WHERE l.run_uid = m.run_uid AND l.message_id = m.message_id) AS cost_usd"
        " FROM messages m JOIN runs r USING (run_uid) WHERE m.bank = %s AND m.case_uid IS NULL"
        " ORDER BY r.created_at DESC, m.city_at DESC LIMIT 200", user["bank"])
    return {"messages": [{
        "id": m["message_id"], "run_id": m["run_id"], "from": m["customer_name"], "text": m["text"], "reply": m["reply"],
        "at": m["city_at"].isoformat(), "replied_at": m["replied_at"] and m["replied_at"].isoformat(),
        "why": (m["understanding"] or {}).get("why"), "sources": (m["understanding"] or {}).get("sources") or [], "cost_usd": float(m["cost_usd"])} for m in found]}


@router.get("/notices")
async def notices(user: dict = Depends(officer)) -> dict:
    found = await db.rows("SELECT id, title, body, author, created_at, updated_at FROM notices"
                          " WHERE bank = %s AND removed_at IS NULL ORDER BY updated_at DESC", user["bank"])
    return {"notices": [n | {"created_at": n["created_at"].isoformat(), "updated_at": n["updated_at"].isoformat()} for n in found]}


@router.post("/notices", status_code=201)
async def add_notice(body: Notice, user: dict = Depends(officer)) -> dict:
    return await db.row("INSERT INTO notices (bank, title, body, author) VALUES (%s, %s, %s, %s) RETURNING id",
                        user["bank"], body.title.strip(), body.body.strip(), user["name"])


@router.put("/notices/{notice_id}")
async def replace_notice(notice_id: int, body: Notice, user: dict = Depends(officer)) -> dict:
    changed = await db.run("UPDATE notices SET title = %s, body = %s, author = %s, updated_at = now()"
                           " WHERE id = %s AND bank = %s AND removed_at IS NULL",
                           body.title.strip(), body.body.strip(), user["name"], notice_id, user["bank"])
    if not changed:
        raise HTTPException(404, "Your bank has no such notice.")
    return {"id": notice_id}


@router.delete("/notices/{notice_id}")
async def remove_notice(notice_id: int, user: dict = Depends(officer)) -> dict:
    if not await db.run("UPDATE notices SET removed_at = now() WHERE id = %s AND bank = %s AND removed_at IS NULL",
                        notice_id, user["bank"]):
        raise HTTPException(404, "Your bank has no such notice.")
    return {"id": notice_id}


@router.get("/documents")
async def documents(request: Request, user: dict = Depends(officer)) -> dict:
    """The bank's own documents and the city-wide ones, read only, with the rules we took from them."""
    library = request.app.state.engine.library
    shown = [d for d in library.docs.values() if d["issuer"] == user["bank"] or d["issuer"] not in BANK_NAMES]
    in_use = count(library.docs, datetime.now(DHAKA).date())
    return {"documents": [
        {k: d[k] for k in ("id", "issuer", "title", "issued", "effective", "replaces", "format", "text")}
        | {"has_force": may_make_rules(d["issuer"]), "in_use": d["id"] in in_use}
        | {"rules": [{k: r[k] for k in ("purpose", "situation", "effect", "requires", "requires_any", "quote")} for r in d["rules"]]}
        for d in sorted(shown, key=lambda d: (d["issuer"] != user["bank"], d["title"]))]}
