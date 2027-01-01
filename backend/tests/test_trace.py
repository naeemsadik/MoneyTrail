from datetime import datetime, timedelta

from app.core.trace import CASH, Frozen, Transfer, beyond, trace

START = datetime(2027, 1, 1, 23, 0)


def t(ref, minute, source, target, amount):
    return Transfer(ref, START + timedelta(minutes=minute), amount, source, target)


SPLIT = [
    t("T1", 2, "V", "M", 85_000),
    t("T2", 3, "M", "A", 60_000),
    t("T3", 4, "M", "B", 60_000),
    t("T4", 5, "A", CASH, 10_000),
]


def test_money_splits_and_some_is_cashed():
    found = trace(SPLIT, ["T1"])
    assert found.held == {"A": 50_000, "B": 25_000}
    assert found.lost == 10_000 and found.total == 85_000


def test_order_and_duplicates_do_not_matter():
    assert trace(list(reversed(SPLIT)) + SPLIT, ["T1"]) == trace(SPLIT, ["T1"])


def test_same_minute_follows_cause_not_id():
    found = trace(
        [t("TX-9", 1, "V", "M", 85_000), t("TX-2", 1, "M", "A", 50_000), t("TX-1", 1, "A", CASH, 50_000)], ["TX-9"]
    )
    assert found.held == {"M": 35_000} and found.lost == 50_000


def test_money_never_leaves_cash_again():
    found = trace([t("T1", 1, "V", "M", 100), t("T2", 2, "M", CASH, 100), t("T3", 3, CASH, "Z", 70)], ["T1"])
    assert found.held == {} and found.lost == 100


def test_money_that_comes_home_is_returned():
    found = trace([t("T1", 1, "V", "M", 100), t("T2", 2, "M", "V", 40), t("T3", 3, "V", "S", 90)], ["T1"])
    assert found.held == {"M": 60} and found.returned == 40


def test_loop_in_one_minute_keeps_every_taka():
    found = trace([t("T5", 1, "V", "M", 100), t("T2", 1, "A", "M", 100), t("T3", 1, "M", "A", 100)], ["T5"])
    assert sum(found.held.values()) == 100


def test_trail_ends_at_an_account_we_cannot_see():
    seen_twice = [t("T2", 2, "M", beyond("DOEL"), 60), t("T2", 2, "M", "D", 60), t("T3", 3, "D", beyond("SKY"), 20)]
    found = trace([t("T1", 1, "V", "M", 100), *seen_twice], ["T1"])
    assert found.held == {"M": 40, "D": 40} and found.unseen == 20


def test_earlier_transfers_carry_nothing():
    found = trace([t("T0", 0, "M", "S", 500), t("T1", 1, "V", "M", 100)], ["T1"])
    assert found.held == {"M": 100}


def test_frozen_money_does_not_leave():
    records = [t("T1", 0, "V", "A", 100), t("T2", 10, "A", CASH, 60)]
    since = START + timedelta(minutes=5)
    assert trace(records, ["T1"]).lost == 60
    safe = trace(records, ["T1"], [Frozen("A", 100, since)])
    assert safe.held == {"A": 100} and safe.lost == 0
    part = trace(records, ["T1"], [Frozen("A", 70, since)])
    assert part.held == {"A": 70} and part.lost == 30


def test_a_freeze_that_ended_still_kept_the_money_while_it_lasted():
    """Money that left during the freeze was the owner's own. After it, the stolen money leaves first again."""
    records = [t("T1", 0, "V", "A", 50_000), t("T2", 20, "A", "B", 245), t("T3", 40, "A", "B", 1_000)]
    held = Frozen("A", 50_000, START + timedelta(minutes=10), START + timedelta(minutes=30))
    assert trace(records, ["T1"], [held]).held == {"A": 49_000, "B": 1_000}


def test_a_small_everyday_payment_is_the_accounts_own_money():
    """300 Tk of its own, then 25,000 stolen. It buys something for 224 and sends 25,000 on."""
    records = [t("T0", -60, "X", "A", 300), t("T1", 0, "V", "A", 25_000), t("T2", 1, "A", "SHOP", 224), t("T3", 2, "A", "B", 25_000)]
    assert trace(records, ["T1"], balances={"A": 76}).held == {"B": 25_000}
    assert trace(records, ["T1"]).held == {"B": 24_776, "SHOP": 224}       # the bank shows no balance: the careful guess
    poor = [t("T1", 0, "V", "A", 25_000), t("T2", 1, "A", "SHOP", 224)]
    assert trace(poor, ["T1"], balances={"A": 24_776}).held == {"A": 24_776, "SHOP": 224}   # nothing of its own


def test_a_large_payment_takes_the_stolen_money_even_from_a_rich_account():
    records = [t("T1", 0, "V", "A", 25_000), t("T2", 1, "A", "B", 25_000)]
    assert trace(records, ["T1"], balances={"A": 90_000}).held == {"B": 25_000}
