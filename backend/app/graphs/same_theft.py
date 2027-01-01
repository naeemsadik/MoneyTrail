"""Is a theft that somebody reports for another person already in the owner's own case?"""
from app.core.routing import same_theft
from app.store import db


async def owners_case(run_uid: str, messages: list[dict]) -> str | None:
    """The one case of this run in which the named owner reported the same theft, or None.

    `messages`: what the reporter wrote, each with `understanding` and `text`."""
    claims = [m["understanding"] or {} for m in messages]
    names = [c["owner_name"] for c in claims if c.get("owner_name")]
    amounts = [a for c in claims for a in c.get("amounts") or []]
    open_cases = await db.rows(
        "SELECT c.case_uid, (c.trace->>'total')::bigint AS total,"
        " array(SELECT DISTINCT customer_name FROM messages m WHERE m.case_uid = c.case_uid) AS owners"
        " FROM cases c WHERE c.run_uid = %s AND c.kind = 'THEFT' AND c.summary->>'stands_aside' IS NULL"
        " AND coalesce(c.summary->>'by_owner', 'true') = 'true'", run_uid)
    found = [c["case_uid"] for c in open_cases
             if same_theft(names, [m["text"] for m in messages], amounts, c["owners"], c["total"])]
    return found[0] if len(found) == 1 else None
