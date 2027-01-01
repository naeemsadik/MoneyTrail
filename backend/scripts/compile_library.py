"""Read every bank document once, compile it, and write rules.json and a table for people to check.

Run inside the api container:  python -m scripts.compile_library
Add --again to compile documents that are already in rules.json.
"""
import asyncio
import json
import sys
from pathlib import Path

from app.city.client import CityClient
from app.config import settings
from app.library.store import RULES_FILE, prepare
from app.store import db


def table(documents: list[dict]) -> str:
    lines = ["# Rule rows, to be checked against the documents", ""]
    for purpose in ("freeze", "confirm", "release", "approval"):
        lines += [f"## {purpose}", "",
                  "| Bank | Document | Effective | Replaces | Situation | Taka | Limit | Effect | Needs | One of | Night | Hours | Quote |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        rows = [(r["bank"], d["effective"] or "", d, r) for d in documents for r in d["rules"] if r["purpose"] == purpose]
        for bank, effective, doc, r in sorted(rows, key=lambda x: x[:2]):
            effect = r["effect"] + (f" {r['duration_minutes']} min" if r["duration_minutes"] else "")
            cells = [bank, doc["id"], effective, doc["replaces"] or "", r["situation"],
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
