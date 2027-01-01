"""Bank rules: which are in force, which one fits, and what exactly is still missing.

Pure functions over rule rows. The rows were compiled from the bank documents beforehand.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Iterable, Literal

from pydantic import BaseModel

from app.city.clock import DHAKA

Purpose = Literal["freeze", "confirm", "release", "approval"]
Effect = Literal["TEMPORARY", "PERMANENT", "UNKNOWN"]

# What a rule can ask for. STATEMENT alone means any answer from the caller.
TRACE, ACCOUNT_CHECK, STATEMENT, FILE = "TRACE", "ACCOUNT_CHECK", "STATEMENT", "FILE"
POLICE_REPORT, APPROVAL = "POLICE_REPORT", "APPROVAL"


class Rule(BaseModel, frozen=True):
    """One permission that one bank document gives."""
    doc_id: str
    issuer: str
    bank: str                              # the bank it binds, or ALL
    purpose: Purpose
    situation: str
    amount_min: int | None = None          # Taka, inclusive
    amount_max: int | None = None
    per_request_limit: int | None = None
    effect: Effect = "UNKNOWN"
    duration_minutes: int | None = None
    requires: tuple[str, ...] = ()         # all of these
    requires_any: tuple[str, ...] = ()     # and one of these
    channel_night: bool = False            # send channel: NIGHT
    hours_from: str | None = None          # HH:MM, city time; may run past midnight
    hours_to: str | None = None
    issued: date | None = None
    effective: date | None = None
    replaces: str | None = None
    quote: str                             # the exact sentence behind this row

    def width(self) -> float:
        """How wide its amounts are. A narrower rule is more specific."""
        return (self.amount_max if self.amount_max is not None else float("inf")) - (self.amount_min or 0)


class RuleDoc(BaseModel, frozen=True):
    """What decides whether a document counts today."""
    doc_id: str
    effective: date | None = None
    replaces: str | None = None


@dataclass(frozen=True)
class Proof:
    """The evidence we hold for ONE account in one case. Ids only, all of them checked."""
    account_id: str
    trace: tuple[str, ...] = ()                       # transfers that brought stolen money here
    account_checked: bool = False                     # looked up in this run
    statements: dict[str, tuple[str, ...]] = field(default_factory=dict)  # info asked for -> ST- ids
    files: tuple[str, ...] = ()
    police_reports: tuple[str, ...] = ()
    approval: str | None = None                       # approved for this account and amount

    def ids_for(self, need: str) -> tuple[str, ...]:
        if need == TRACE:
            return self.trace
        if need == ACCOUNT_CHECK:
            return (self.account_id,) if self.account_checked else ()
        if need == STATEMENT:
            return tuple(i for ids in self.statements.values() for i in ids)
        if need.startswith(f"{STATEMENT}:"):
            return self.statements.get(need.split(":", 1)[1], ())
        if need == FILE:
            return self.files
        if need == POLICE_REPORT:
            return self.police_reports
        if need == APPROVAL:
            return (self.approval,) if self.approval else ()
        return ()                                     # a need we do not know is never met


@dataclass(frozen=True)
class Fit:
    """How one rule stands against the evidence we hold."""
    rule: Rule
    missing: tuple[str, ...]
    evidence: tuple[str, ...]

    @property
    def met(self) -> bool:
        return not self.missing


def in_force(docs: Iterable[RuleDoc], today: date, withdrawn: Iterable[str] = ()) -> set[str]:
    """Documents that count today: effective, not withdrawn, and not replaced.

    A document stays replaced even if its successor is later replaced or withdrawn. Otherwise
    a rule change tonight could bring a rule from years ago back to life.
    """
    started = [d for d in docs if d.effective is None or d.effective <= today]
    replaced = {d.replaces for d in started if d.replaces}
    return {d.doc_id for d in started} - replaced - set(withdrawn)


def _clock(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour) % 24, int(minute))


def applies(rule: Rule, bank: str, purpose: Purpose, amount: int, now: datetime) -> bool:
    if rule.bank not in (bank, "ALL") or rule.purpose != purpose:
        return False
    if rule.amount_min is not None and amount < rule.amount_min:
        return False
    if rule.amount_max is not None and amount > rule.amount_max:
        return False
    if rule.hours_from and rule.hours_to:
        start, end, at = _clock(rule.hours_from), _clock(rule.hours_to), now.astimezone(DHAKA).time()
        return start <= at < end if start < end else at >= start or at < end
    return True


def fit(rule: Rule, proof: Proof) -> Fit:
    missing = [need for need in rule.requires if not proof.ids_for(need)]
    if rule.requires_any and not any(proof.ids_for(need) for need in rule.requires_any):
        missing.append("|".join(rule.requires_any))
    wanted = (TRACE, *rule.requires, *rule.requires_any)   # the trace always goes along
    evidence = dict.fromkeys(i for need in wanted for i in proof.ids_for(need))
    return Fit(rule, tuple(missing), tuple(evidence))


def fits(
    rules: Iterable[Rule], counting: set[str], bank: str, purpose: Purpose, amount: int, now: datetime, proof: Proof
) -> list[Fit]:
    """Every rule that could apply, best first: met, then specific, then newest."""
    found = [
        fit(rule, proof) for rule in rules
        if rule.doc_id in counting and applies(rule, bank, purpose, amount, now)
    ]
    def newness(f: Fit) -> int:
        return -(f.rule.effective or date.min).toordinal()
    return sorted(found, key=lambda f: (len(f.missing), f.rule.bank == "ALL", f.rule.width(), newness(f), f.rule.doc_id))
