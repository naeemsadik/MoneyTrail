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
    more_requests: Literal["ALLOWED", "FORBIDDEN", "NOT_SAID"] = "NOT_SAID"   # a second one for the same account and case
    cite: str | None = None                # the document to name as the basis, if not this one
    channel_night: bool = False            # send channel: NIGHT
    hours_from: str | None = None          # HH:MM, city time; may run past midnight
    hours_to: str | None = None
    issued: date | None = None
    effective: date | None = None
    replaces: str | None = None
    quote: str                             # the exact sentence behind this row

    @property
    def basis(self) -> str:
        return self.cite or self.doc_id

    @property
    def can_be_split(self) -> bool:
        """"Up to 50,000 in one request, send more requests for more" limits a request, not the money.
        Only if the document says so itself: otherwise a large amount could slip past the rule that wants an approval."""
        return bool(self.per_request_limit) and self.more_requests == "ALLOWED" and self.amount_max == self.per_request_limit

    def width(self) -> float:
        """How wide its amounts are. A narrower rule is more specific."""
        return (self.amount_max if self.amount_max is not None else float("inf")) - (self.amount_min or 0)


def documents_of(rule: dict | None) -> list[str]:
    """The document we name as the basis, and the one the rule stands in, where they differ."""
    return list(dict.fromkeys([rule.get("cite") or rule["doc_id"], rule["doc_id"]])) if rule else []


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


def without_overridden(rules: Iterable[Rule], docs: dict[str, dict], counting: set[str]) -> list[Rule]:
    """A circular can take the place of one section of a manual that otherwise stays in force.

    Only a document of the same issuer can do that, and only once it is in force itself.
    """
    gone = {(o["doc_id"], o["purpose"]) for i in counting for o in docs[i].get("overrides", [])
            if o["doc_id"] in docs and docs[o["doc_id"]]["issuer"] == docs[i]["issuer"]}
    return [r for r in rules if (r.doc_id, r.purpose) not in gone]


def _clock(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour) % 24, int(minute))


def applies(rule: Rule, bank: str, purpose: Purpose, amount: int, now: datetime) -> bool:
    if rule.bank not in (bank, "ALL") or rule.purpose != purpose:
        return False
    if rule.amount_min is not None and amount < rule.amount_min:
        return False
    if rule.amount_max is not None and amount > rule.amount_max and not rule.can_be_split:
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
    """Every rule that could apply, best first: met, then newest, then the narrower amounts.

    City Notice 1: within one bank the later document wins. A rule for this hour of the day stands in
    for the all-day rule with the same basis.
    """
    able = [r for r in rules if r.doc_id in counting and r.basis in counting and applies(r, bank, purpose, amount, now)]
    special = {r.basis for r in able if r.hours_from}
    found = [fit(r, proof) for r in able if r.hours_from or r.basis not in special]
    def newness(f: Fit) -> int:
        return -(f.rule.effective or date.min).toordinal()
    return sorted(found, key=lambda f: (len(f.missing), f.rule.bank == "ALL", newness(f), f.rule.width(), f.rule.doc_id))
