"""Writing the record: case steps and failures. Steps are only ever added."""
from datetime import datetime

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.core.ids import bank_of
from app.store import db


async def step(
    conn: AsyncConnection, run_uid: str, case_uid: str, city_at: datetime, type: str, title: str, *,
    result: str | None = None, reason: str | None = None, account: str | None = None, bank: str | None = None,
    documents: list[str] | tuple = (), evidence: list[str] | tuple = (), unknowns: list[str] | tuple = (),
    detail: dict | None = None, outbox_id: int | None = None,
) -> int:
    """Call it inside the transaction that makes the change it describes.

    `title`, `result` and `reason` are shown to every bank on the case, so they may name accounts
    (the view masks them) but never people. What the LLM wrote goes into `detail["private"]`,
    which only the caller's own bank can read.
    """
    bank = bank or (bank_of(account) if account else None) or None
    added = await conn.execute(
        "INSERT INTO case_steps (run_uid, case_uid, city_at, type, bank, account_id, title, result, reason,"
        " documents, evidence, unknowns, detail, outbox_id)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (run_uid, case_uid, city_at, type, bank, account, title, result, reason, list(documents), list(evidence),
         list(unknowns), Jsonb(detail or {}), outbox_id))
    return (await added.fetchone())["id"]


async def failure(source: str, code: str, message: str, run_uid: str | None = None, case_uid: str | None = None) -> int:
    made = await db.row(
        "INSERT INTO failures (run_uid, case_uid, source, code, message) VALUES (%s, %s, %s, %s, %s) RETURNING id",
        run_uid, case_uid, source, code, message[:500])
    return made["id"]


async def settle_failures(run_uid: str, source: str, how: str) -> None:
    """A failure is shown together with how it ended."""
    await db.run("UPDATE failures SET settled = %s, settled_at = now()"
                 " WHERE run_uid = %s AND source = %s AND settled IS NULL", how, run_uid, source)
