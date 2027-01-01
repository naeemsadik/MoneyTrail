"""Signals: what the records say about an account, each with the ids behind it.

Pure functions. Where records are missing a signal is "unknown", which is not the same as "no".
"""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

from app.city.clock import DHAKA, parse

QUICK = timedelta(minutes=15)       # "sent on within minutes"
TONIGHT = timedelta(hours=12)
RECENT_SIM_CHANGE = timedelta(hours=72)   # City Notice 2
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Signal:
    name: str
    value: Any
    evidence: tuple[str, ...] = ()
    points_to: str = ""             # "theft", "innocence" or "" where it only informs

    def as_dict(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}


def account_signals(
    account: dict, transfers: list[dict] | None, stolen_at: datetime, stolen_refs: set[str], reporters: int,
) -> list[Signal]:
    """`account` and `transfers` are the city's own answers for one account that the money reached."""
    account_id = account["account_id"]
    found = [_age(account, stolen_at), _usual_traffic(account, transfers, stolen_at)]
    found.append(Signal("separate_reporters", reporters, tuple(sorted(stolen_refs)), "theft" if reporters > 1 else ""))
    if transfers is not None:
        found += [_sent_on(transfers, stolen_at), _cashed_out(transfers, stolen_at), _payers(transfers, stolen_at)]
    if account["view"] == "FULL":
        held = [f["freeze_id"] for f in account["freezes"] if f["basis"]]
        found.append(Signal("freezes_on_the_account", len(held), (account_id,) if held else ()))
    else:
        found.append(Signal("owner_and_balance", UNKNOWN))
    return found + [sim_change(account, stolen_at)]


def _age(account: dict, at: datetime) -> Signal:
    days = (at.astimezone(DHAKA).date() - date.fromisoformat(account["opened"][:10])).days
    lean = "theft" if days < 90 else "innocence" if days > 730 else ""
    return Signal("account_age_days", days, (account["account_id"],), lean)


def _usual_traffic(account: dict, transfers: list[dict] | None, at: datetime) -> Signal:
    """Tonight's incoming money against the usual month. Old, steady, busy accounts are rarely mules."""
    month = at.astimezone(DHAKA).strftime("%Y-%m")
    earlier = [m["in"] for m in account["monthly"] if m["month"] < month]
    if not earlier:
        return Signal("usual_month_in_taka", "no earlier months", (account["account_id"],), "theft")
    usual = int(median(earlier))
    if transfers is None:
        return Signal("usual_month_in_taka", usual, (account["account_id"],))
    tonight = sum(t["amount"] for t in _tonight(transfers, at) if t["dir"] == "IN")
    lean = "theft" if tonight > 2 * max(usual, 1) else "innocence" if tonight < usual / 2 else ""
    return Signal("usual_month_in_taka", {"usual_month": usual, "months": len(earlier), "tonight": tonight},
                  (account["account_id"],), lean)


def _tonight(transfers: list[dict], at: datetime) -> list[dict]:
    return [t for t in transfers if parse(t["at"]) > at - TONIGHT]


def _sent_on(transfers: list[dict], at: datetime) -> Signal:
    """How much of what arrived since the theft left again within minutes?"""
    arrived = [t for t in transfers if t["dir"] == "IN" and parse(t["at"]) >= at]
    left = [t for t in transfers if t["dir"] == "OUT" and parse(t["at"]) >= at]
    total = sum(t["amount"] for t in arrived)
    if not total:
        return Signal("sent_on_within_minutes_percent", UNKNOWN)
    quick = [o for o in left if any(timedelta(0) <= parse(o["at"]) - parse(i["at"]) <= QUICK for i in arrived)]
    share = min(100, round(100 * sum(o["amount"] for o in quick) / total))
    return Signal("sent_on_within_minutes_percent", share, tuple(o["ref"] for o in quick),
                  "theft" if share >= 50 else "")


def frozen_payment(listing: list[dict], amount: int) -> tuple[str, ...]:
    """Which payment does an older freeze hold? One of that amount, or else the latest that add up to it."""
    arrived = sorted((t for t in listing if t["dir"] == "IN"), key=lambda t: t["at"], reverse=True)
    exact = [t["ref"] for t in arrived if t["amount"] == amount]
    if exact:
        return (exact[0],)
    refs, total = [], 0
    for t in arrived:
        if total >= amount:
            break
        refs.append(t["ref"])
        total += t["amount"]
    return tuple(refs)


def _cashed_out(transfers: list[dict], at: datetime) -> Signal:
    cash = [t for t in transfers if t["dir"] == "OUT" and t["other_bank"] == "CASH" and parse(t["at"]) >= at]
    return Signal("cashed_out_since_taka", sum(t["amount"] for t in cash), tuple(t["ref"] for t in cash),
                  "theft" if cash else "")


def _payers(transfers: list[dict], at: datetime) -> Signal:
    """Many payers over time look like a shop or an employer. Many new ones tonight do not."""
    old = {t.get("other") for t in transfers if t["dir"] == "IN" and parse(t["at"]) < at - TONIGHT and t.get("other")}
    new = {t.get("other") for t in _tonight(transfers, at) if t["dir"] == "IN" and t.get("other")} - old
    return Signal("different_payers", {"before_tonight": len(old), "new_tonight": len(new)}, (),
                  "innocence" if len(old) >= 8 and len(new) <= 1 else "theft" if len(new) >= 3 and not old else "")


def sim_change(account: dict, at: datetime) -> Signal:
    if account["view"] != "FULL":
        return Signal("sim_changed", UNKNOWN)
    if not account["sim_changed"]:
        return Signal("sim_changed", "no", (account["account_id"],))
    changed = parse(account["sim_changed"])
    recent = at - RECENT_SIM_CHANGE <= changed
    return Signal("sim_changed", account["sim_changed"], (account["account_id"],), "theft" if recent else "")


def dealings(victim_transfers: list[dict], other: str, stolen_refs: set[str], at: datetime) -> Signal:
    """Earlier payments between the two people, in both directions."""
    earlier = [t for t in victim_transfers if t.get("other") == other and t["ref"] not in stolen_refs and parse(t["at"]) < at]
    if not earlier:
        return Signal("earlier_dealings", "none: first payment between them", tuple(sorted(stolen_refs)), "theft")
    sent = [t for t in earlier if t["dir"] == "OUT"]
    value = {"paid_to_them": len(sent), "paid_by_them": len(earlier) - len(sent),
             "first": min(t["at"] for t in earlier)[:10], "last": max(t["at"] for t in earlier)[:10],
             "typical_amount": int(median(t["amount"] for t in earlier)),
             "notes": sorted({t["memo"] for t in earlier if t.get("memo")})[:5]}
    return Signal("earlier_dealings", value, tuple(t["ref"] for t in earlier[:8]), "innocence")


def own_habits(victim_transfers: list[dict], stolen: list[dict], at: datetime) -> Signal:
    """Is this payment unlike what the owner normally does?"""
    usual = [t["amount"] for t in victim_transfers if t["dir"] == "OUT" and parse(t["at"]) < at - TONIGHT]
    if not usual:
        return Signal("owners_usual_payment_taka", UNKNOWN)
    size = max(t["amount"] for t in stolen)
    typical, largest = int(median(usual)), max(usual)
    return Signal("owners_usual_payment_taka", {"typical": typical, "largest": largest, "disputed": size},
                  tuple(t["ref"] for t in stolen), "theft" if size > 1.5 * largest else "")
