"""Who is asking, about which transfer, and what kind of case it is. Pure functions.

The login tells us which accounts are the caller's own. Everything else in a message is a claim.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.city.clock import DHAKA, parse

NEAR = timedelta(minutes=45)
TONIGHT = timedelta(hours=12)


class Kind(StrEnum):
    THEFT = "THEFT"            # a report of stolen money, by the owner or by someone else
    UNFREEZE = "UNFREEZE"      # the caller's own account is frozen
    NOT_ALLOWED = "NOT_ALLOWED"  # it concerns an account that is not theirs
    ANSWER = "ANSWER"          # a question or nothing: a reply, no case


@dataclass(frozen=True)
class Route:
    kind: Kind
    why: str
    disputed: tuple[str, ...] = ()
    subject_account: str | None = None
    by_owner: bool = True      # False: the caller may be told only that the report has arrived


@dataclass(frozen=True)
class Found:
    """Transfers that fit the caller's description, and how we came to them."""
    refs: tuple[str, ...]
    how: str


def describe_match(outgoing: list[dict], claim: dict, now: datetime) -> Found:
    """Find the disputed transfer among the caller's own outgoing ones, from what they told us.

    Each hint may narrow the list but never empty it: people get times and names wrong. Anything
    but one clear result is no result, and then we ask.
    """
    recent = [t for t in outgoing if parse(t["at"]) > now - timedelta(days=3)]
    tonight = [t for t in recent if parse(t["at"]) > now - TONIGHT]
    amounts = claim.get("amounts") or []
    if not amounts:
        pool, how = tonight, "the only payment from the account tonight"
    else:
        matches = [[t for t in recent if abs(t["amount"] - a) <= a * 0.01] for a in amounts]
        if len(amounts) > 1 and all(len(m) == 1 for m in matches):
            return Found(tuple(dict.fromkeys(m[0]["ref"] for m in matches)), "the amounts the caller named")
        pool, how = [t for m in matches for t in m], "the amount the caller named"
        if not pool and len(tonight) > 1 and len(amounts) == 1 and sum(t["amount"] for t in tonight) == amounts[0]:
            return Found(tuple(t["ref"] for t in tonight), "tonight's payments add up to the amount the caller named")
    for hint, keep in (("time", _near_time(claim, now)), ("recipient", _to_account(claim))):
        narrowed = [t for t in pool if keep and keep(t)]
        if len(pool) > 1 and narrowed and len(narrowed) < len(pool):
            pool, how = narrowed, f"{how} and the {hint}"
    unique = list(dict.fromkeys(t["ref"] for t in pool))
    return Found(tuple(unique), how) if len(unique) == 1 else Found((), f"{len(unique)} payments fit the description")


def _near_time(claim: dict, now: datetime):
    try:
        hour, minute = (int(part) for part in (claim.get("minutes_or_time") or "").split(":"))
        named = now.astimezone(DHAKA).replace(hour=hour, minute=minute, second=0)
    except ValueError:
        return None
    return lambda t: abs((parse(t["at"]) - named + timedelta(hours=12)) % timedelta(days=1) - timedelta(hours=12)) <= NEAR


def _to_account(claim: dict):
    named = set(claim.get("account_ids") or [])
    return (lambda t: t.get("other") in named) if named else None


def route(claim: dict, own: set[str], named: list[dict], found: Found, frozen: list[str]) -> Route:
    """`named`: transfers the caller gave an id for, that exist. `frozen`: own accounts with a live freeze."""
    wants = set(claim["wants"])
    foreign = [a for a in claim.get("account_ids") or [] if a not in own]
    if "unfreeze" in wants:
        if frozen:
            about = [a for a in frozen if a in (claim.get("account_ids") or [])]
            return Route(Kind.UNFREEZE, "The frozen account belongs to the caller.", subject_account=(about or frozen)[0])
        if "report_loss" not in wants:
            if foreign or claim.get("about_whose_account") == "someone_else":
                return Route(Kind.NOT_ALLOWED, "The caller does not own the account they want unfrozen.")
            return Route(Kind.ANSWER, "None of the caller's accounts is frozen.")
    if "report_loss" in wants:
        ours = [t["ref"] for t in named if t["from_account"] in own]
        if ours:
            return Route(Kind.THEFT, "The named transfer left an account the caller owns.", tuple(ours))
        # City Notice 2: anyone may report a theft from someone else's account. Their word moves
        # nothing by itself: the records decide, and the caller learns nothing about that account.
        if named:
            return Route(Kind.THEFT, "The named transfer left an account that is not the caller's. Only the records count.",
                         tuple(t["ref"] for t in named), by_owner=False)
        if claim.get("about_whose_account") == "someone_else":
            return Route(Kind.THEFT, "The caller reports a theft from somebody else's account.", by_owner=False)
        if found.refs:
            return Route(Kind.THEFT, f"Found in the caller's own account by {found.how}.", found.refs)
        return Route(Kind.THEFT, f"The payment is not clear yet: {found.how}.")
    return Route(Kind.ANSWER, "The message needs an answer, not an action.")
