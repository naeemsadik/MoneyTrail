"""The state of one case tick. Scratch space: it is thrown away when the tick has been recorded."""
from typing import Any, TypedDict


class Tick(TypedDict, total=False):
    case_uid: str
    tick_no: int
    case: dict                    # the row in `cases`
    messages: list[dict]
    evidence: list[dict]
    freezes: list[dict]           # of this case, and for an unfreeze case: on the frozen account
    ended_freezes: list[dict]     # of this case: lapsed or released
    actions: list[dict]           # this case's outbox rows
    watches: list[dict]
    others: list[dict]            # other cases in the run, with what their money touched
    corrections: list[dict]
    disputed: list[dict]          # records of the disputed transfers
    how_found: str
    searched: str | None          # the words with which we last looked for the payment
    victim: dict                  # the account the money left, with its transfers
    accounts: dict[str, dict]
    listings: dict[str, list[dict]]
    extra: list[str]              # accounts the assessment asked to see
    more_disputed: list[str]      # payments the assessment counts to the same theft
    extra_rounds: int
    trace: dict
    signals: dict[str, list[dict]]
    facts: dict                   # exactly what the LLM was shown
    facts_hash: str
    claims_hash: str              # what people said, and officer corrections
    verdict: dict
    assessed: bool                # a new verdict was made in this tick
    decisions: list[dict]
    planned: list[int]
    closing: dict
    notes: list[dict[str, Any]]   # steps to record at the end of the tick
