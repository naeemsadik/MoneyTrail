"""Who is asking, about which transfer, and what kind of case it is. Pure functions.

The login tells us which accounts are the caller's own. Everything else in a message is a claim.
"""
from dataclasses import dataclass
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import combinations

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
        together = adding_up(tonight, sum(amounts)) if not pool else ()
        if together:
            return Found(together, "payments that add up to the amount the caller named")
    for hint, keep in (("time", _near_time(claim, now)), ("recipient", _to_account(claim))):
        narrowed = [t for t in pool if keep and keep(t)]
        if len(pool) > 1 and narrowed and len(narrowed) < len(pool):
            pool, how = narrowed, f"{how} and the {hint}"
    unique = list(dict.fromkeys(t["ref"] for t in pool))
    return Found(tuple(unique), how) if len(unique) == 1 else Found((), f"{len(unique)} payments fit the description")


def adding_up(transfers: list[dict], amount: int) -> tuple[str, ...]:
    """The one group of payments that makes this amount. Nothing if two groups do. Small change is left out."""
    able = sorted((t for t in transfers if t["amount"] >= amount * 0.02), key=lambda t: t["at"])[-10:]
    groups = [g for size in range(1, len(able) + 1) for g in combinations(able, size)
              if abs(sum(t["amount"] for t in g) - amount) <= amount * 0.005]
    return tuple(t["ref"] for t in groups[0]) if len(groups) == 1 else ()


def near_by(outgoing: list[dict], disputed: list[dict]) -> dict[str, dict]:
    """Other payments from the same account at about the same time."""
    known, times = {t["ref"] for t in disputed}, [parse(t["at"]) for t in disputed]
    return {t["ref"]: t for t in outgoing if t["dir"] == "OUT" and t["ref"] not in known
            and any(abs(parse(t["at"]) - at) <= NEAR for at in times)}


def same_attack(outgoing: list[dict], disputed: list[dict], claim: dict) -> tuple[str, ...]:
    """Callers often name one payment of several. Find the others from the amount or the number they told us.

    Only payments close in time count, and those to people the owner never dealt with come first.
    """
    total = sum(t["amount"] for t in disputed)
    first = min(parse(t["at"]) for t in disputed)
    dealt_with = {t.get("other") for t in outgoing if parse(t["at"]) < first - NEAR}
    near = list(near_by(outgoing, disputed).values())
    strangers = [t for t in near if t.get("other") not in dealt_with]
    amounts = claim.get("amounts") or []
    for claimed in sorted({sum(amounts), max(amounts, default=0)}, reverse=True):
        if claimed > total and (more := adding_up(strangers, claimed - total) or adding_up(near, claimed - total)):
            return more
    wanted = (claim.get("how_many_payments") or 0) - len(disputed)
    alike = [t for t in strangers if any(t["amount"] == d["amount"] for d in disputed)]
    for group in (alike, strangers):
        if wanted > 0 and len(group) == wanted:
            return tuple(t["ref"] for t in group)
    return ()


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


def same_theft(names: list[str], texts: list[str], amounts: list[int], owners: list[str], total: int | None) -> bool:
    """A report for somebody else, next to the owner's own case: the name must fit, and the amount must not differ."""
    def called(owner: str) -> bool:
        return any(owner.lower() in text.lower() for text in texts) or any(
            SequenceMatcher(None, owner.lower(), name.lower()).ratio() >= 0.85 for name in names)
    fits = not amounts or not total or any(abs(a - total) <= total * 0.01 for a in [*amounts, sum(amounts)])
    return fits and any(called(owner) for owner in owners if owner)


def route(claim: dict, own: set[str], named: list[dict], found: Found, frozen: list[str]) -> Route:
    """`named`: transfers the caller gave an id for, that exist. `frozen`: own accounts with a live freeze."""
    wants = set(claim["wants"])
    foreign = [a for a in claim.get("account_ids") or [] if a not in own]
    if "cannot_use_money" in wants and frozen and "report_loss" not in wants:
        wants.add("unfreeze")      # most people do not know that their money is frozen, only that it does not come out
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
