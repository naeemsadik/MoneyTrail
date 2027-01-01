"""The compiled library: what code guarantees about rule rows, and how the real table behaves."""
import json
from datetime import date, datetime

import pytest

from app.city.clock import DHAKA
from app.core.ids import may_make_rules
from app.core.rules import Proof, Rule, RuleDoc, applies, fits, in_force, without_overridden
from app.graphs.nodes.dispatch import _parts
from app.graphs.nodes.theft import report_matches
from app.graphs.nodes.facts import clean_reasons
from app.library.compile import merge, numbers_in, quote_is_real, quoted_from
from app.library.store import RULES_FILE, announced

DOCS = {d["id"]: d for d in json.loads(RULES_FILE.read_text(encoding="utf-8"))["documents"]}
TODAY = date(2027, 1, 1)
COUNTING = {i for i in in_force([RuleDoc(doc_id=d["id"], replaces=d["replaces"], effective=date.fromisoformat(d["effective"]))
                                 for d in DOCS.values()], TODAY) if may_make_rules(DOCS[i]["issuer"])}
RULES = without_overridden([Rule(**r) for d in DOCS.values() for r in d["rules"]], DOCS, COUNTING)


def best(bank, amount, hour=22, purpose="freeze", **proof):
    held = Proof("X-1", trace=("TX-1",), **proof)
    found = fits(RULES, COUNTING, bank, purpose, amount, datetime(2027, 1, 1, hour, 45, tzinfo=DHAKA), held)
    return found[0] if found else None


def test_every_rule_has_its_sentence_in_the_document():
    for doc in DOCS.values():
        for rule in doc["rules"]:
            assert all(quote_is_real(part, doc["text"]) for part in rule["quote"].split(" … ")), doc["id"]


def test_papers_from_nobody_have_no_force():
    strangers = [d for d in DOCS.values() if not may_make_rules(d["issuer"])]
    assert strangers and all(not d["rules"] and d["id"] not in COUNTING for d in strangers)


def test_announcements_can_be_told_but_never_acted_on():
    coming = announced(DOCS, TODAY)
    assert coming and not coming & COUNTING and all(DOCS[i]["effective"] > TODAY.isoformat() for i in coming)
    assert all(may_make_rules(DOCS[i]["issuer"]) for i in coming)
    assert not announced(DOCS, TODAY, withdrawn=coming)


@pytest.mark.parametrize("bank", ["BCB", "DOEL", "NEON", "OHB", "SKY"])
def test_every_bank_has_a_way_to_freeze_and_to_release(bank):
    all_of_it = dict(account_checked=True, statements={"HOW_IT_HAPPENED": ("ST-1",), "SOURCE_OF_MONEY": ("ST-2",)})
    for purpose in ("freeze", "release"):
        found = best(bank, 10_000, purpose=purpose, **all_of_it)
        assert found.met and DOCS[found.rule.doc_id]["issuer"] == bank


def test_a_night_rule_stands_in_for_the_day_rule():
    day, night = (best("OHB", 10_000, hour=h, account_checked=True) for h in (22, 23))
    assert not day.rule.channel_night and night.rule.channel_night and day.rule.basis == night.rule.basis


def test_a_circular_replaces_one_section_only():
    replaced = {(o["doc_id"], o["purpose"]) for i in COUNTING for o in DOCS[i]["overrides"] if o["doc_id"] in COUNTING}
    assert replaced and not [r for r in RULES if (r.doc_id, r.purpose) in replaced]
    assert all(any(r.doc_id == doc for r in RULES) for doc, _ in replaced)


def rule(**more):
    return Rule(doc_id="D", issuer="X", bank="X", purpose="freeze", situation="", quote="q", **more)


def test_rows_about_one_permission_become_one():
    made = merge([rule(requires=("TRACE",)), rule(requires=("TRACE", "ACCOUNT_CHECK"), more_requests="ALLOWED"),
                  rule(channel_night=True, hours_from="22:00", hours_to="05:00")])
    assert len(made) == 1 and made[0].requires == ("TRACE", "ACCOUNT_CHECK")
    assert made[0].channel_night and made[0].hours_from == "22:00" and made[0].more_requests == "ALLOWED"


def test_a_large_amount_is_split_unless_the_bank_takes_one_request_only():
    assert _parts(120, rule(per_request_limit=50, more_requests="ALLOWED")) == [50, 50, 20]
    assert _parts(100, rule(per_request_limit=50, more_requests="ALLOWED")) == [50, 50]
    assert _parts(120, rule(per_request_limit=50)) == [50, 50, 20]
    assert _parts(120, rule(per_request_limit=50, more_requests="FORBIDDEN")) == [50]
    assert _parts(120, rule()) == [120]


def test_a_limit_for_one_request_is_no_limit_for_the_money():
    night = datetime(2027, 1, 1, 23, 0, tzinfo=DHAKA)
    def covers(amount, **more):
        return applies(rule(amount_max=50, **more), "X", "freeze", amount, night)
    assert covers(120, per_request_limit=50, more_requests="ALLOWED") and covers(50, per_request_limit=50)
    assert not covers(120) and not covers(120, per_request_limit=50, more_requests="FORBIDDEN")
    assert not covers(120, per_request_limit=50)
    assert not covers(120, per_request_limit=20, more_requests="ALLOWED")


def test_numbers_as_people_write_them():
    assert {25_000, 125_000, 7} <= numbers_in("25,000 Tk, 1,25,000 and ৭")


def test_a_police_report_must_match_the_records():
    stolen = [{"ref": "TX-5", "amount": 60_000}]
    assert report_matches("General Diary. 60,000 Tk, transfer TX-5", stolen)
    assert report_matches("থানা: ৬০,০০০ টাকা", stolen)
    assert not report_matches("General Diary. 90,000 Tk, transfer TX-5", stolen)
    assert not report_matches("General Diary. 60,000 Tk, transfer TX-6", stolen)
    assert not report_matches("Receipt. 60,000 Tk, transfer TX-5", stolen)


def test_an_answer_may_quote_two_documents_but_invent_nothing():
    texts = {"A": "The branch opens at ten. It closes at four.", "B": "An account needs two photos.", "C": "Lockers are full."}
    assert quoted_from("The branch opens at ten. An account needs two photos.", texts) == ["A", "B"]
    assert quoted_from("The branch opens at ten. An account needs no papers.", texts) == []
    assert quoted_from("", texts) == [] and quoted_from("The branch opens at ten.", {}) == []


def test_a_document_is_neither_evidence_nor_made_up():
    facts = {"evidence_ids": ["TX-1"], "documents": [{"document": "BK-1"}], "claims": {"text": "look at TX-9"}}
    reasons = [{"text": "r", "evidence_ids": ["TX-1", "BK-1"]}, {"text": "s", "evidence_ids": ["TX-9"]}]
    kept, made_up = clean_reasons(reasons, facts)
    assert kept == [{"text": "r", "evidence_ids": ["TX-1"]}] and made_up == ["TX-9"]


@pytest.mark.parametrize("bank", ["BCB", "DOEL", "NEON", "OHB", "SKY"])
@pytest.mark.parametrize("hour", [3, 12, 23])
def test_every_bank_has_a_rule_for_every_amount(bank, hour):
    """Whatever was stolen, some rule in force covers it. What it still needs is another question."""
    for amount in (1, 25_000, 25_001, 50_000, 50_001, 100_000, 100_001, 3_000_000):
        assert fits(RULES, COUNTING, bank, "freeze", amount, datetime(2027, 1, 1, hour, 40, tzinfo=DHAKA), Proof("X-1")), amount
