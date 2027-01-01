"""Taking events in: push and catch-up go through the same door.

An event is stored once. Nothing slow happens here: no LLM and no call to the city.
"""
import json
import logging

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.city.clock import parse
from app.privacy import codes_in, keyed_hash, redact
from app.store import db

log = logging.getLogger("inbox")


def payload_hash(event: dict) -> str:
    return keyed_hash(json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


async def accept(connection: str, event: dict) -> tuple[str, list[str]]:
    """Store a pushed event. Returns its run and the older runs it replaced.

    A restarted Test Runner counts again from R-1 and from n = 1. So the same number with
    different content is not a duplicate: it is the first sign of a new run with an old name.
    """
    run_id, n, digest = event["run_id"], event["n"], payload_hash(event)
    async with db.tx() as conn:
        await db.lock(conn, "run", connection, run_id)
        latest = await (await conn.execute(
            "SELECT r.run_uid, r.generation, r.status, e.payload_hash FROM runs r"
            " LEFT JOIN events e ON e.run_uid = r.run_uid AND e.n = %s"
            " WHERE r.connection = %s AND r.run_id = %s ORDER BY r.generation DESC LIMIT 1",
            (n, connection, run_id))).fetchone()
        if latest and not _is_new_run(latest, event, digest):
            if latest["payload_hash"] is None:
                await _insert(conn, latest["run_uid"], event, digest)
            return latest["run_uid"], []

        generation = latest["generation"] + 1 if latest else 1
        run_uid = f"{connection}:{run_id}:{generation}"
        await conn.execute(
            "INSERT INTO runs (run_uid, connection, run_id, generation) VALUES (%s, %s, %s, %s)",
            (run_uid, connection, run_id, generation))
        await _insert(conn, run_uid, event, digest)
        return run_uid, [latest["run_uid"]] if latest and latest["status"] != "ENDED" else []


def _is_new_run(latest: dict, event: dict, digest: str) -> bool:
    if latest["payload_hash"] not in (None, digest):
        return True
    return event["kind"] == "BANK_JOINED" and latest["status"] == "ENDED"


async def catch_up(run_uid: str, events: list[dict], overlap: int | None) -> tuple[int, bool]:
    """Store what the push missed. Returns how many were new, and whether the run is still ours.

    `overlap` is the number of an event we already have. If the city now tells it differently,
    it is playing another run under the same name, and these events are not ours.
    """
    added = 0
    async with db.tx() as conn:
        if overlap is not None:
            known = await (await conn.execute(
                "SELECT payload_hash FROM events WHERE run_uid = %s AND n = %s", (run_uid, overlap))).fetchone()
            told = next((e for e in events if e["n"] == overlap), None)
            if told is None or known["payload_hash"] != payload_hash(told):
                return 0, False
        for event in events:
            added += await _insert(conn, run_uid, event, payload_hash(event))
    return added, True


async def _insert(conn: AsyncConnection, run_uid: str, event: dict, digest: str) -> int:
    clean = redact(event)
    if event["kind"] == "BANK_JOINED":
        # The token is kept apart from the event, and only until the bank is connected.
        await conn.execute(
            "INSERT INTO run_banks (run_uid, bank, token) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (run_uid, event["bank"], event["token"]))
    if event.get("info") == "ONE_TIME_CODE":
        clean["code_hashes"], clean["text"] = sorted(codes_in(event.get("text", ""))), "[one-time code]"
    done = await conn.execute(
        "INSERT INTO events (run_uid, n, kind, city_at, payload, payload_hash) VALUES (%s, %s, %s, %s, %s, %s)"
        " ON CONFLICT DO NOTHING",
        (run_uid, event["n"], event["kind"], parse(event["at"]), Jsonb(clean), digest))
    return done.rowcount


async def last_without_gap(run_uid: str) -> tuple[int, bool]:
    """The highest n with no number missing before it, and whether something is missing after it."""
    found = await db.row(
        "SELECT coalesce(max(n) FILTER (WHERE n = place), 0) AS solid, coalesce(max(n), 0) AS top"
        " FROM (SELECT n, row_number() OVER (ORDER BY n) AS place FROM events WHERE run_uid = %s) numbered",
        run_uid)
    return found["solid"], found["top"] > found["solid"]
