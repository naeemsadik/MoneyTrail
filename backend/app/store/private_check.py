"""Searches our own log and every table for what must never be there, when the admin asks.

Looks for phone numbers, bank tokens and one-time codes, and our own keys and passwords.
It answers with counts and table names, never with the text it found.
The logs of the web server and the database are outside this process: scripts/check_private_logs.sh reads those too.
"""
import os
from pathlib import Path

from app.config import settings
from app.privacy import KEPT_LOG, PHONE
from app.store import db

TOKEN_OR_CODE = r'"(token|code)\\*": *\\*"[^"\\]{4,}'

# Bangla digits become ASCII digits. In a saved graph state the text stands between bytes that are not text:
# PostgreSQL writes those as \ooo, and a Bangla digit as three of them.
_ROW = "translate((SELECT string_agg(value, ' | ') FROM jsonb_each_text(to_jsonb(t))), '০১২৩৪৫৬৭৮৯', '0123456789')"   # the | keeps two columns from reading as one number
_BLOB = "encode(t.blob, 'escape')"
for _digit in range(10):
    _BLOB = f"replace({_BLOB}, '\\340\\247\\{0o246 + _digit:o}', '{_digit}')"
_BLOB = f"regexp_replace({_BLOB}, '\\\\[0-7]{{3}}', ' ', 'g')"

# Planted examples. If the search does not find exactly these, its zeros mean nothing.
_SAMPLES = ["call 01XXX-110234", "০১৭১২-৩৪৫৬৭৮", "+880 1712 345 678", '{"code": "123456"}', '{"token": "abcdef"}', "a transfer of 85,000 Tk at 23:01"]


def _secrets() -> list[str]:
    """Our own keys and passwords. Short values are left out: they are ordinary words."""
    passfile = Path(os.getenv("PGPASSFILE") or "none")
    found = [settings.openai_api_key, settings.privacy_secret, *(c.key for c in settings.connections),
             *(os.getenv(name, "") for name in ("ADMIN_PASSWORD", "BCB_PASSWORD", "NEON_PASSWORD")),
             *(line.split(":")[-1] for line in (passfile.read_text().split() if passfile.is_file() else []))]
    return [s for s in found if len(s) >= 8]


async def _count(text: str, source: str, *args) -> dict:
    """How many rows of the source there are, and how many hold each kind of private data. PostgreSQL does the work."""
    return await db.row(
        "SELECT count(*) AS lines, count(*) FILTER (WHERE text ~ %s) AS phones, count(*) FILTER (WHERE text ~ %s) AS codes,"
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM unnest(%s::text[]) s WHERE strpos(text, s) > 0)) AS keys"
        f" FROM (SELECT {text} AS text FROM {source}) x", PHONE.pattern, TOKEN_OR_CODE, _secrets(), *args)


async def _works() -> bool:
    samples = _SAMPLES + [f"key={_secrets()[0]}"]
    wanted = {"lines": 7, "phones": 3, "codes": 2, "keys": 1}
    return (await _count(_ROW, "unnest(%s::text[]) AS v(value), LATERAL (SELECT v.value) t", samples) == wanted
            and await _count(_BLOB, "unnest(%s::text[]) AS v(value), LATERAL (SELECT '\\xab'::bytea || convert_to(v.value, 'UTF8') AS blob) t",
                             samples) == wanted)


async def search() -> dict:
    if not await _works():
        raise RuntimeError("the search for private data does not find its own examples")
    places = [{"name": "Log of the service", "what": "lines since its last start", "found_in": []} | await _count(
        _ROW, "unnest(%s::text[]) AS v(value), LATERAL (SELECT v.value) t", list(KEPT_LOG))]
    tables = [r["name"] for r in await db.rows("SELECT quote_ident(tablename) AS name FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
    for name, what, chosen in (("Database", "rows", [t for t in tables if not t.startswith("checkpoint")]),
                               ("Saved graph states", "parts", [t for t in tables if t.startswith("checkpoint")])):
        place = {"name": name, "what": f"{what} in {len(chosen)} tables", "lines": 0, "phones": 0, "codes": 0, "keys": 0, "found_in": []}
        for table in chosen:
            found = await _count(_BLOB if table in ("checkpoint_blobs", "checkpoint_writes") else _ROW, f"{table} t")
            for key, number in found.items():
                place[key] += number
            if found["phones"] or found["codes"] or found["keys"]:
                place["found_in"].append(table)
        places.append(place)
    tokens = await db.row("SELECT count(token) FILTER (WHERE r.status <> 'ENDED') AS in_use, count(token) FILTER (WHERE r.status = 'ENDED')"
                          " AS left_over FROM run_banks JOIN runs r USING (run_uid)")
    return {"places": places, "tokens": tokens, "clean": not tokens["left_over"] and not any(p["found_in"] or p["phones"] or p["codes"] or p["keys"] for p in places)}
