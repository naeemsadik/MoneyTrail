"""The gate: what may happen to one account, given the verdict, the rules and the evidence.

Plain code with no exceptions. The LLM judges the story; only this table turns a judgement into
an action, and no doubt ever becomes a permanent freeze.
"""
from dataclasses import dataclass
from enum import StrEnum

from app.core.rules import APPROVAL, Fit


class Certainty(StrEnum):
    SURE = "sure"        # a theft, and this account holds the stolen money
    SIGNS = "signs"      # real signs, but not sure: only a freeze that ends by itself
    DOUBT = "doubt"      # not enough to touch anyone's money
    INNOCENT = "innocent"


class Act(StrEnum):
    FREEZE = "FREEZE"
    CONFIRM = "CONFIRM"
    RENEW = "RENEW"      # more time for a temporary freeze
    RELEASE = "RELEASE"
    ESCALATE = "ESCALATE"
    ASK = "ASK"
    WAIT = "WAIT"
    LEAVE = "LEAVE"      # nothing to do with this account


@dataclass(frozen=True)
class OwnFreeze:
    """A freeze that this case asked for."""
    freeze_id: str
    kind: str            # TEMPORARY, PERMANENT
    status: str          # STARTING, ACTIVE, UNDER_REVIEW
    ends_soon: bool = False

    @property
    def settled(self) -> bool:
        return self.kind == "PERMANENT" and self.status == "ACTIVE"


@dataclass(frozen=True)
class Decision:
    act: Act
    row: str                              # the line of the table that fired
    why: str
    fit: Fit | None = None
    missing: tuple[str, ...] = ()         # what to ask for at the same time
    rejected: tuple[str, ...] = ()        # what we did not do, and why


def certainty(case_verdict: str, signs_of_theft: bool, involvement: str) -> Certainty:
    if case_verdict == "not_theft" or involvement == "ordinary_recipient":
        return Certainty.INNOCENT
    if case_verdict == "theft" and involvement == "holds_stolen_money":
        return Certainty.SURE
    suspicious = involvement in ("holds_stolen_money", "unsure_with_signs")
    if suspicious and (case_verdict == "theft" or signs_of_theft):
        return Certainty.SIGNS
    return Certainty.DOUBT


def nothing_loose(asked: bool) -> Decision:
    """No stolen money lies here that we could still ask for."""
    if asked:
        return Decision(Act.WAIT, "asked: wait for the bank", "The freeze has been requested. The bank has not answered yet.")
    return Decision(Act.WAIT, "nothing left to freeze", "The account has no free money left that we could freeze.")


def decide(
    sure: Certainty, freeze: OwnFreeze | None, freeze_fits: list[Fit], confirm_fits: list[Fit]
) -> Decision:
    """One account that the stolen money reached. `*_fits` come best first from rules.fits()."""
    if sure is Certainty.INNOCENT:
        if freeze:
            return Decision(Act.RELEASE, "innocent: release", "This money is not stolen, so our freeze must end.")
        return Decision(Act.LEAVE, "innocent: no freeze", "Nothing ties this account to a theft.")

    if freeze:
        return _with_freeze(sure, freeze, freeze_fits, confirm_fits)
    return _without_freeze(sure, freeze_fits, confirm_fits)


def _with_freeze(sure: Certainty, freeze: OwnFreeze, freeze_fits: list[Fit], confirm_fits: list[Fit]) -> Decision:
    if freeze.settled:
        return Decision(Act.WAIT, "frozen for good", "The money is frozen and confirmed.")
    best = confirm_fits[0] if confirm_fits else None
    if sure is Certainty.SURE and best and best.met:
        return Decision(Act.CONFIRM, "sure: confirm", "The theft is clear and the rule for confirming is met.", best)
    longer = next((f for f in freeze_fits if f.met and f.rule.effect == "TEMPORARY"), None)
    if freeze.ends_soon and longer and sure in (Certainty.SURE, Certainty.SIGNS):
        return Decision(Act.RENEW, "temporary: ask for more time",
                        "The freeze would end before everything is checked, so we ask the bank to extend it.",
                        longer, _gaps(confirm_fits))
    if sure is not Certainty.SURE:
        return Decision(
            Act.ASK, "temporary stays temporary", "We are not sure, so we do not make this freeze permanent.",
            missing=_gaps(confirm_fits), rejected=("confirm: the theft is not certain enough",))
    return _collect(best, "sure: collect for confirm", "The freeze still needs proof before it can be confirmed.",
                    _gaps(confirm_fits))


def _without_freeze(sure: Certainty, freeze_fits: list[Fit], confirm_fits: list[Fit]) -> Decision:
    if sure is Certainty.DOUBT:
        return Decision(Act.ASK, "doubt: ask and watch", "There is too little to touch this account's money.",
                        rejected=("freeze: no clear signs against this account",))

    met = [f for f in freeze_fits if f.met]
    if sure is Certainty.SIGNS:
        temporary = [f for f in met if f.rule.effect == "TEMPORARY"]
        if temporary:
            return Decision(Act.FREEZE, "signs: temporary freeze",
                            "There are signs of theft. A freeze that ends by itself keeps the money while we check.",
                            temporary[0], _gaps(confirm_fits))
        if met:
            return Decision(Act.ASK, "signs: only a permanent rule is met",
                            "The rule that is met would lock this money for good, and we are not sure.",
                            missing=_gaps(freeze_fits), rejected=("freeze: no permanent freeze on a doubt",))
    elif met:
        lasting = [f for f in met if f.rule.effect != "TEMPORARY"]
        best = (lasting or met)[0]
        gaps = _gaps(confirm_fits) if best.rule.effect == "TEMPORARY" else ()
        return Decision(Act.FREEZE, "sure: freeze", "The theft is clear and the bank's rule is met.", best, gaps)

    if sure is Certainty.SIGNS:
        freeze_fits = [f for f in freeze_fits if f.rule.effect == "TEMPORARY"] or freeze_fits
    return _collect(freeze_fits[0] if freeze_fits else None, "no rule is met: collect",
                    "No rule of this bank is fully met yet.", _gaps(freeze_fits))


def _collect(best: Fit | None, row: str, why: str, gaps: tuple[str, ...]) -> Decision:
    """Something is missing. An approval takes longest, so it is requested as early as possible."""
    if best is None:
        return Decision(Act.WAIT, "no rule applies", "This bank has no rule in force that fits this amount and time.")
    if best.missing == (APPROVAL,):
        return Decision(Act.ESCALATE, "approval needed", "Everything is there except the approval.", best)
    if APPROVAL in best.missing:
        return Decision(Act.ESCALATE, row, why, best, gaps)
    return Decision(Act.ASK, row, why, best, gaps)


def _gaps(found: list[Fit]) -> tuple[str, ...]:
    """What the closest rule still needs. Only the closest: do not ask people for everything."""
    if not found or found[0].met:
        return ()
    return tuple(need for need in found[0].missing if need != APPROVAL)
