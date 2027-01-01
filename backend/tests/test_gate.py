"""Every combination of verdict, signs, involvement, freeze and rules gives a safe action."""
from datetime import date, datetime, timedelta
from itertools import product

import pytest

from app.city.clock import DHAKA
from app.core.gate import Act, Certainty, OwnFreeze, certainty, decide
from app.core.rules import Proof, Rule, RuleDoc, fits, in_force

NOW = datetime(2027, 1, 1, 23, 10, tzinfo=DHAKA)


def rule(doc="D", purpose="freeze", **more):
    return Rule(doc_id=doc, issuer="X", bank=more.pop("bank", "X"), purpose=purpose, situation="", quote="q", **more)


TEMP = rule("TEMP", effect="TEMPORARY", requires=("TRACE",))
PERM = rule("PERM", effect="PERMANENT", requires=("TRACE", "STATEMENT"))
CONFIRM = rule("CONF", "confirm", effect="PERMANENT", requires=("TRACE", "STATEMENT"))
POOR = Proof("X-1", trace=("TX-1",))
RICH = Proof("X-1", trace=("TX-1",), statements={"HOW_IT_HAPPENED": ("ST-1",)})


def choose(rules, proof, purpose="freeze", amount=100):
    return fits(rules, {r.doc_id for r in rules}, "X", purpose, amount, NOW, proof)


VERDICTS = ("theft", "unsure", "not_theft")
INVOLVEMENT = ("holds_stolen_money", "unsure_with_signs", "unsure", "ordinary_recipient")
FREEZES = (None, OwnFreeze("FZ-1", "TEMPORARY", "ACTIVE"), OwnFreeze("FZ-1", "TEMPORARY", "ACTIVE", ends_soon=True), OwnFreeze("FZ-1", "PERMANENT", "UNDER_REVIEW"),
           OwnFreeze("FZ-1", "PERMANENT", "ACTIVE"))
RULESETS = ([], [TEMP], [PERM], [TEMP, PERM])


@pytest.mark.parametrize("case", product(VERDICTS, (True, False), INVOLVEMENT, FREEZES, RULESETS, (POOR, RICH)))
def test_every_combination(case):
    verdict, signs, involvement, freeze, rules, proof = case
    sure = certainty(verdict, signs, involvement)
    made = decide(sure, freeze, choose(rules, proof), choose([CONFIRM], proof, "confirm"))
    assert made.row and made.why
    if made.act is Act.FREEZE:
        assert made.fit.met and freeze is None
        assert sure is Certainty.SURE or (sure is Certainty.SIGNS and made.fit.rule.effect == "TEMPORARY")
    if made.act is Act.CONFIRM:
        assert sure is Certainty.SURE and made.fit.met and not freeze.settled
    if sure is Certainty.INNOCENT:
        assert made.act is (Act.RELEASE if freeze else Act.LEAVE)
    if verdict != "theft":
        assert made.act is not Act.CONFIRM


def test_sure_takes_the_temporary_freeze_now_and_collects_the_rest():
    made = decide(Certainty.SURE, None, choose([TEMP, PERM], POOR), choose([CONFIRM], POOR, "confirm"))
    assert made.act is Act.FREEZE and made.fit.rule.doc_id == "TEMP" and made.missing == ("STATEMENT",)


@pytest.mark.parametrize("sure,act", [(Certainty.SURE, Act.RENEW), (Certainty.SIGNS, Act.RENEW), (Certainty.DOUBT, Act.ASK)])
def test_a_temporary_freeze_gets_more_time_only_while_there_are_signs(sure, act):
    ending = OwnFreeze("FZ-1", "TEMPORARY", "ACTIVE", ends_soon=True)
    made = decide(sure, ending, choose([TEMP], POOR), choose([CONFIRM], POOR, "confirm"))
    assert made.act is act and made.missing == ("STATEMENT",)
    assert decide(Certainty.SURE, ending, choose([TEMP], RICH), choose([CONFIRM], RICH, "confirm")).act is Act.CONFIRM


def test_approval_is_requested_early():
    big = rule("BIG", effect="PERMANENT", requires=("TRACE", "APPROVAL", "POLICE_REPORT"))
    made = decide(Certainty.SURE, None, choose([big], POOR), [])
    assert made.act is Act.ESCALATE and made.missing == ("POLICE_REPORT",)


def test_amount_limits_are_inclusive():
    small, large = rule("S", amount_max=50_000), rule("L", amount_min=50_001)
    for amount, expected in ((50_000, "S"), (50_001, "L")):
        assert [f.rule.doc_id for f in choose([small, large], RICH, amount=amount)] == [expected]


def test_newer_then_narrower():
    old = rule("OLD", effective=date(2026, 1, 1))
    new = rule("NEW", effective=date(2026, 6, 1))
    narrow = rule("NARROW", amount_max=500, effective=date(2026, 1, 1))
    assert [f.rule.doc_id for f in choose([old, new, narrow], RICH)] == ["NEW", "NARROW", "OLD"]


def test_night_hours_cross_midnight():
    night = rule("N", channel_night=True, hours_from="22:00", hours_to="06:00")
    for hour, expected in ((23, 1), (2, 1), (12, 0)):
        at = NOW.replace(hour=hour)
        assert len(fits([night], {"N"}, "X", "freeze", 1, at, RICH)) == expected


def test_in_force():
    today = NOW.date()
    docs = [RuleDoc(doc_id="A", effective=today - timedelta(90)),
            RuleDoc(doc_id="B", effective=today - timedelta(9), replaces="A"),
            RuleDoc(doc_id="C", effective=today + timedelta(9), replaces="B")]
    assert in_force(docs, today) == {"B"}
    assert in_force(docs, today, withdrawn=["B"]) == set()  # A does not come back to life


def test_an_unknown_need_is_never_met():
    assert not choose([rule("W", requires=("SOMETHING_NEW",))], RICH)[0].met
