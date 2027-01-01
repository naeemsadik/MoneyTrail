from datetime import datetime

from app.city.clock import DHAKA
from app.core.routing import Found, Kind, describe_match, route, same_attack, same_theft

NOW = datetime(2027, 1, 1, 23, 10, tzinfo=DHAKA)


def out(ref, at, amount, other="NB-1"):
    return {"ref": ref, "at": f"2027-01-01T{at}:00+06:00", "amount": amount, "dir": "OUT", "other": other}


def claim(**more):
    return {"wants": ["report_loss"], "amounts": [], "account_ids": [], "about_whose_account": "own", **more}


NAMED = [{"ref": "TX-1", "from_account": "BC-1", "to_account": "NB-1"}]
NOTHING = Found((), "0 payments fit the description")


def test_one_match_is_used_and_two_are_not():
    one = [out("TX-1", "23:01", 85_000), out("TX-2", "22:00", 500)]
    assert describe_match(one, claim(amounts=[85_000]), NOW).refs == ("TX-1",)
    two = one + [out("TX-3", "20:00", 85_000)]
    assert describe_match(two, claim(amounts=[85_000]), NOW).refs == ()
    assert describe_match(two, claim(amounts=[85_000], minutes_or_time="23:00"), NOW).refs == ("TX-1",)


def test_several_amounts_and_sums():
    both = [out("TX-1", "23:01", 20_000), out("TX-2", "23:03", 30_000)]
    assert set(describe_match(both, claim(amounts=[20_000, 30_000]), NOW).refs) == {"TX-1", "TX-2"}
    assert set(describe_match(both, claim(amounts=[50_000]), NOW).refs) == {"TX-1", "TX-2"}


def test_a_wrong_hint_does_not_empty_the_list():
    assert describe_match([out("TX-1", "23:01", 900)], claim(amounts=[900], minutes_or_time="11:00"), NOW).refs == ("TX-1",)


def test_anyone_can_report_but_only_the_owner_is_told():
    assert route(claim(), {"BC-1"}, NAMED, NOTHING, []).by_owner
    for stranger in ("SK-9", "NB-1"):
        way = route(claim(), {stranger}, NAMED, NOTHING, [])
        assert way.kind is Kind.THEFT and not way.by_owner


def test_only_the_owner_can_unfreeze():
    wish = claim(wants=["unfreeze"])
    assert route(wish, {"BC-1"}, [], NOTHING, ["BC-1"]).subject_account == "BC-1"
    assert route({**wish, "account_ids": ["NB-7"]}, {"BC-1"}, [], NOTHING, []).kind is Kind.NOT_ALLOWED
    assert route(wish, {"BC-1"}, [], NOTHING, []).kind is Kind.ANSWER


def test_money_that_does_not_come_out_is_an_unfreeze_request_only_if_it_is_frozen():
    wish = claim(wants=["cannot_use_money"])
    assert route(wish, {"BC-1"}, [], NOTHING, ["BC-1"]).kind is Kind.UNFREEZE
    assert route(wish, {"BC-1"}, [], NOTHING, []).kind is Kind.ANSWER
    assert route(claim(wants=["report_loss", "cannot_use_money"]), {"BC-1"}, [], NOTHING, ["BC-1"]).kind is Kind.THEFT


def test_unclear_payment_still_opens_a_case():
    made = route(claim(), {"BC-1"}, [], NOTHING, [])
    assert made.kind is Kind.THEFT and made.disputed == ()


def test_a_report_for_somebody_else_matches_the_owners_case_by_name_and_amount():
    owner = ["Salma Begum"]
    assert same_theft([], ["my mother Salma Begum lost money"], [40_000], owner, 40_000)
    assert same_theft(["Solma Begum"], ["আমার মা"], [], owner, 40_000)
    assert same_theft([], ["salma begum"], [15_000, 25_000], owner, 40_000)
    assert not same_theft([], ["Salma Begum"], [9_000], owner, 40_000)
    assert not same_theft(["Karim Uddin"], ["my uncle"], [40_000], owner, 40_000)


def test_the_other_payments_of_one_attack():
    def paid(ref, at, amount, other, day="2027-01-01"):
        return {**out(ref, at, amount, other), "at": f"{day}T{at}:00+06:00"}
    usual = [paid("TX-0", "12:00", 400, "SHOP", "2026-12-20"), paid("TX-9", "22:58", 400, "SHOP")]
    three = [paid("TX-1", "23:03", 20_000, "A"), paid("TX-2", "23:04", 22_000, "B"), paid("TX-3", "23:05", 18_000, "C")]
    assert set(same_attack(usual + three, three[:1], claim(amounts=[60_000]))) == {"TX-2", "TX-3"}
    assert set(same_attack(usual + three, three[:1], claim(how_many_payments=3))) == {"TX-2", "TX-3"}
    assert same_attack(usual + three, three[:1], claim(amounts=[20_000])) == ()
    assert same_attack(usual + three, three[:1], claim(amounts=[90_000])) == ()
    assert same_attack(usual + three, three[:1], claim()) == ()
    twice = [paid("TX-4", "23:19", 25_000, "D"), paid("TX-5", "23:20", 25_000, "E"), paid("TX-6", "23:30", 700, "F")]
    assert same_attack(usual + twice, twice[:1], claim(how_many_payments=2)) == ("TX-5",)
