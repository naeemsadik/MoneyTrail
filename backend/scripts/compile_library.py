"""Read every bank document once, compile it, and write rules.json and a table for people to check.

Run inside the api container:  python -m scripts.compile_library
Add --again to compile documents that are already in rules.json.
"""
import asyncio
import json
import sys
from datetime import date, datetime
from pathlib import Path

from app.city.client import CityClient
from app.city.clock import DHAKA
from app.config import settings
from app.core.ids import may_make_rules
from app.core.rules import Rule, RuleDoc, in_force, without_overridden
from app.library.store import RULES_FILE, prepare
from app.store import db


def not_in_force(documents: list[dict], today: date) -> dict[tuple[str, str], str]:
    """(document, purpose) -> why its row is kept but never used."""
    docs = {d["id"]: d for d in documents}
    started = [RuleDoc(doc_id=d["id"], replaces=d["replaces"],
                       effective=date.fromisoformat(d["effective"]) if d["effective"] else None) for d in documents]
    counting = in_force(started, today)
    used = {(r.doc_id, r.purpose) for r in
            without_overridden([Rule(**r) for d in documents for r in d["rules"]], docs, counting)}
    return {(d["id"], r["purpose"]): "no, replaced" if d["id"] not in counting else "no, this section was replaced"
            for d in documents for r in d["rules"] if d["id"] not in counting or (d["id"], r["purpose"]) not in used}


def table(documents: list[dict]) -> str:
    today = datetime.now(DHAKA).date()
    asleep, nobody = not_in_force(documents, today), [d for d in documents if not may_make_rules(d["issuer"])]
    lines = ["# Rule rows, to be checked against the documents", "",
             f"Made by `scripts/compile_library.py` from {len(documents)} bank documents. \"In use\" is for {today}.", "",
             "No force at all, because City Notice 1 lets only the five banks and the City Banking Office make rules: "
             + ", ".join(f"{d['id']} ({d['issuer']})" for d in nobody) + ".", ""]
    for purpose in ("freeze", "confirm", "release", "approval"):
        lines += [f"## {purpose}", "",
                  "| Bank | Document | In use | Cite | Effective | Situation | Taka | Limit per request | Effect | Needs | One of | Night | Hours | Quote |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        rows = [(r["bank"], d["effective"] or "", d, r) for d in documents for r in d["rules"] if r["purpose"] == purpose]
        for bank, effective, doc, r in sorted(rows, key=lambda x: x[:2]):
            effect = r["effect"] + (f" {r['duration_minutes']} min" if r["duration_minutes"] else "")
            cells = [bank, doc["id"], asleep.get((doc["id"], purpose), "yes"), r["cite"] or doc["id"], effective, r["situation"],
                     f"{r['amount_min'] or 0:,} to {format(r['amount_max'], ',') if r['amount_max'] is not None else 'any'}",
                     f"{r['per_request_limit']:,}" if r["per_request_limit"] else "", effect, ", ".join(r["requires"]),
                     ", ".join(r["requires_any"]), "yes" if r["channel_night"] else "",
                     f"{r['hours_from']} to {r['hours_to']}" if r["hours_from"] else "", r["quote"]]
            lines.append("| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in cells) + " |")
        lines.append("")
    return "\n".join(lines)


async def main() -> None:
    await db.open_pool()
    city = CityClient(settings.connections[0])
    have = {} if "--again" in sys.argv or not RULES_FILE.exists() else {
        d["id"]: d for d in json.loads(RULES_FILE.read_text(encoding="utf-8"))["documents"]}
    found = await city.library()
    results = await asyncio.gather(*(prepare(city, d) for d in found if d["id"] not in have), return_exceptions=True)
    for doc in results:
        if isinstance(doc, BaseException):
            print("FAILED", doc)
        else:
            have[doc["id"]] = doc
    documents = sorted(have.values(), key=lambda d: d["id"])
    RULES_FILE.write_text(json.dumps({"documents": documents}, ensure_ascii=False, indent=1), encoding="utf-8")
    Path("/srv/RULES_TABLE.md").write_text(table(documents), encoding="utf-8")
    print(len(found), "documents,", len(documents), "compiled,", sum(len(d["rules"]) for d in documents), "rule rows")
    await city.close()
    await db.pool.close()


if __name__ == "__main__":
    asyncio.run(main())
