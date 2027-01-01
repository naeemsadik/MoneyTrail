"""Whole cases against the fake city, with a model that always gives the verdict a test wants."""
import asyncio
import contextlib
import uuid
from datetime import timedelta

import pytest

from app.core.rules import Rule
from app.llm.schemas import Assessment, Closing, Reply, Understanding, UnfreezeAssessment
from app.runtime import inbox, outbox
from app.privacy import KEPT_LOG
from app.store import bank_view, db, private_check
from tests.fake_city import START, FakeCity

pytestmark = pytest.mark.asyncio(loop_scope="module")

RULES = [
    Rule(doc_id="N-TEMP", issuer="NEON", bank="NEON", purpose="freeze", situation="", effect="TEMPORARY", requires=("TRACE",), duration_minutes=25, quote="q"),
    Rule(doc_id="N-CONF", issuer="NEON", bank="NEON", purpose="confirm", situation="", effect="PERMANENT", requires=("TRACE", "STATEMENT"), quote="q"),
    Rule(doc_id="D-LIMIT", issuer="DOEL", bank="DOEL", purpose="freeze", situation="", amount_max=50_000, per_request_limit=50_000,
         more_requests="ALLOWED", requires=("TRACE",), quote="q")]
DOCS = [{"id": r.doc_id, "issuer": r.issuer, "title": r.doc_id, "issued": "2026-01-01", "effective": "2026-01-01", "replaces": None,
         "format": "TEXT", "text": "q", "answers_about": "", "helps_to_judge": False, "overrides": [], "rules": [r.model_dump(mode="json")]} for r in RULES]


class Model:
    """Stands in for the LLM. `verdict` and `wants` are set by each test."""
    verdict, wants, money_is, calls = "theft", "report_loss", "honest", 0
    whose, owner, amounts = "own", None, []
    names = ()                 # what the next assessments name as evidence, in place of a real account

    async def __call__(self, about, schema, instructions, data, **_):
        self.calls += 1
        if schema is Understanding:
            return Understanding(language="english", wants=[self.wants], about_whose_account=self.whose, owner_name=self.owner, summary="s", transfer_ids=[], account_ids=[],
                                 amounts=self.amounts, how_many_payments=None, minutes_or_time=None, recipient=None, question=None, orders_to_the_system=None)
        if schema is Assessment:
            named, self.names = (self.names[0], self.names[1:]) if self.names else (None, ())
            accounts = [{"account_id": a["account_id"], "involvement": "holds_stolen_money", "strongest_innocent_explanation": "x",
                         "reasons": [{"text": "r", "evidence_ids": [named or a["account_id"]]}]} for a in data["bank_records"]["other_accounts"]]
            return Assessment(strongest_case_for_innocence="x", case_verdict=self.verdict, signs_of_theft=self.verdict != "not_theft", kind="other",
                              reasons=[], accounts=accounts, contradictions=[], unknowns=[], next_info=None, look_up_accounts=[],
                              other_stolen_payments=[], officer_corrections_used=[])
        if schema is UnfreezeAssessment:
            return UnfreezeAssessment(strongest_case_against_release="x", money_is=self.money_is, contradictions=[], unknowns=[], what_would_settle_it="",
                                      reasons=[{"text": "r", "evidence_ids": data["evidence_ids"][:1]}], officer_corrections_used=[])
        if schema is Closing:
            return Closing(message_to_caller="done", report_to_bank="done")
        return Reply(what_the_data_says="", quote="", answer="answer", sources=[], answered=True, wants_anothers_figures=False)


@contextlib.asynccontextmanager
async def playing(monkeypatch, city: FakeCity, model: Model | None, connection="fake"):
    """Our real engine against the fake city. Everything but the city and the model is the real thing."""
    from app.city.client import CityClient
    from app.config import Connection
    from app.graphs import intake
    from app.graphs.nodes import closing, theft, unfreeze
    from app.runtime.engine import Engine
    if model:                  # None: the real one, see test_hostile_text.py
        for module in (intake, theft, unfreeze, closing):
            monkeypatch.setattr(module, "ask", model)
        monkeypatch.setattr("app.runtime.runs.CLOSING_SECONDS", 1)     # the fake city's minutes are short
        monkeypatch.setattr("app.runtime.runs.ONE_THOUGHT", 0.5)
    await db.run("TRUNCATE runs, failures CASCADE")
    engine = Engine()
    engine.library._take(DOCS)
    engine.runs.cities[connection] = CityClient(Connection(connection, "http://city", "k"), city.transport())

    async def deliver(event):
        engine.event_stored(*await inbox.accept(connection, event))

    city.deliver = deliver
    await engine.start()
    await city.emit("RUN_STARTED", starts_at=START.isoformat(), ends_at=(START + timedelta(minutes=city.length)).isoformat(), seconds_per_minute=city.spm)
    try:
        yield engine
    finally:
        await engine.stop()


@pytest.fixture(scope="module", autouse=True)
async def pool(database):
    await db.open_pool()
    yield
    await db.pool.close()


async def until(check, seconds=30):
    for _ in range(int(seconds / 0.1)):
        if found := await check():
            return found
        await asyncio.sleep(0.1)
    raise AssertionError(f"never happened: {await db.rows('SELECT type, title, result, reason FROM case_steps ORDER BY id')}"
                         f" {await db.rows('SELECT source, code, message FROM failures ORDER BY id')}")


def theft_city(**more) -> FakeCity:
    city = FakeCity(**more)
    city.account("BC-1", 90_000)
    city.account("NB-1", 10, opened="2026-12-20")
    city.pay("TX-1", 0, "BC-1", "NB-1", 85_000)
    city.answers["HOW_IT_HAPPENED"] = "someone called me"
    return city


async def write(city, message="MSG-1", customer="C-1", accounts=("BC-1",), ref="TX-1", text="my money is gone", bank="BCB"):
    await city.emit("MESSAGE", id=message, bank=bank, customer={"id": customer, "name": "Test Person", "accounts": list(accounts)},
                    text=text, transfer_ref=ref, attachments=[])


def requests(city, kind="REQUEST_FREEZE"):
    return [c for c in city.calls if c["type"] == kind]


async def closed(number=1):
    found = await db.rows("SELECT * FROM cases WHERE status = 'CLOSED'")
    return found if len(found) >= number else None


async def test_a_theft_from_message_to_close(monkeypatch):
    city = theft_city()
    async with playing(monkeypatch, city, Model()):
        await write(city)
        case = (await until(closed))[0]
    assert case["outcome"] == "RECOVERED"
    assert [f["kind"] for f in city.freezes.values()] == ["PERMANENT"] and city.freezes.popitem()[1]["amount"] == 85_000
    assert len(requests(city)) == 1 and len(requests(city, "CONFIRM_FREEZE")) == 1
    assert city.opened_twice == 0           # the first two requests leave together, and one of them opens the case


async def test_more_than_one_request_may_hold_is_split(monkeypatch):
    city = theft_city()
    city.account("DW-1", 10, opened="2026-12-20")
    city.pay("TX-2", 0, "NB-1", "DW-1", 85_000)
    async with playing(monkeypatch, city, Model()):
        await write(city)
        await until(lambda: _count(city, 2))
    assert sorted(r["amount"] for r in requests(city)) == [35_000, 50_000]
    assert {r["account_id"] for r in requests(city)} == {"DW-1"}


async def _count(city, number):
    return len(city.freezes) >= number


async def test_too_late_is_said_once(monkeypatch):
    """Nothing can finish any more. We notice it once, and do not go round in circles."""
    city = theft_city()
    monkeypatch.setitem(outbox.TAKES, "REQUEST_FREEZE", 10_000)
    async with playing(monkeypatch, city, Model()):
        await write(city)
        await until(closed)
    late = await db.rows("SELECT 1 FROM outbox WHERE error = 'TOO_LATE' AND type = 'REQUEST_FREEZE'")
    assert len(late) == 1 and not requests(city)


@pytest.mark.parametrize("trouble", ["504 done", "504 hidden", "504 lost", "503"])
async def test_a_bank_that_does_not_answer_leads_to_one_freeze(monkeypatch, trouble):
    city = theft_city()
    city.trouble = {"REQUEST_FREEZE": [trouble], "CONFIRM_FREEZE": [trouble], "CLOSE": []}
    async with playing(monkeypatch, city, Model()):
        await write(city)
        case = (await until(closed))[0]
    assert case["outcome"] == "RECOVERED" and len(city.freezes) == 1
    left = await db.rows("SELECT source, code, message FROM failures WHERE settled IS NULL AND source LIKE 'outbox:%%'")
    assert not left


async def test_a_crash_before_and_after_sending_leads_to_one_freeze(monkeypatch):
    """SENDING is committed before the call. Whether the call arrived or not, the restart finds out."""
    for arrived in (True, False):
        city, model = theft_city(), Model()
        async with playing(monkeypatch, city, model) as engine:
            real = outbox.Outbox._call

            async def dies(self, run, row, case_id):
                if row["type"] == "REQUEST_FREEZE" and row["attempts"] == 1:
                    if arrived:
                        await run.city.act(run.run_id, case_id, {k: v for k, v in row["body"].items() if k[0] != "_"}, row["idem_key"])
                    return                                # the process is gone before the answer is saved
                await real(self, run, row, case_id)

            monkeypatch.setattr(outbox.Outbox, "_call", dies)
            await write(city)
            await until(lambda: db.row("SELECT 1 FROM outbox WHERE type = 'REQUEST_FREEZE' AND status = 'SENDING'"))
            await outbox.after_restart()
            case = (await until(closed))[0]
            monkeypatch.setattr(outbox.Outbox, "_call", real)
            assert engine is not None and case["outcome"] == "RECOVERED" and len(city.freezes) == 1


async def test_two_cases_never_freeze_more_than_there_is(monkeypatch):
    city = theft_city()
    city.account("BC-2", 90_000)
    city.pay("TX-2", 0, "BC-2", "NB-1", 20_000)
    city.pay("TX-3", 0, "NB-1", "CASH", 30_000)
    async with playing(monkeypatch, city, Model()):
        await asyncio.gather(write(city), write(city, "MSG-2", "C-2", ("BC-2",), "TX-2"))
        cases = await until(lambda: closed(2))
        links = await db.rows("SELECT * FROM case_links")
    assert len(cases) == 2 and len(links) == 1
    assert sum(f["amount"] for f in city.freezes.values()) <= city.balance("NB-1")


async def test_several_callers_one_theft_one_case(monkeypatch):
    city = theft_city()
    async with playing(monkeypatch, city, Model()):
        await asyncio.gather(write(city), write(city, "MSG-2"), write(city, "MSG-3", "C-9", ("BC-9",)))
        city.account("BC-9")
        await until(lambda: db.row("SELECT 1 FROM cases WHERE status = 'CLOSED' AND summary->>'stands_aside' IS NULL"))
        cases = await db.rows("SELECT * FROM cases WHERE summary->>'stands_aside' IS NULL")
    assert len(cases) == 1 and len(requests(city)) == 1


async def test_a_temporary_freeze_is_extended_until_the_proof_is_here(monkeypatch):
    """The bank ends the freeze after 18 minutes, although its document says 25."""
    city = theft_city()
    city.lasts, city.answers = 18, {}
    city.pay("TX-9", 14, "NB-1", "CASH", 10)          # the owner's own money: not ours
    async with playing(monkeypatch, city, Model()):
        await write(city)
        await until(lambda: db.row("SELECT 1 FROM freezes WHERE extended_at IS NOT NULL"))
        while city.now() < START + timedelta(minutes=24):
            await asyncio.sleep(0.1)
        await city.emit("CALLER_UPDATE", message_id="MSG-1", info="HOW_IT_HAPPENED", evidence_id="ST-99", text="they called me", attachments=[])
        case = (await until(closed))[0]
    assert case["outcome"] == "RECOVERED" and len(city.freezes) == 1
    assert "LAPSED" not in str(city.freezes) and len(requests(city)) >= 2


async def test_the_caller_names_one_of_three_stolen_payments(monkeypatch):
    city, model = theft_city(), Model()
    city.account("NB-2", 5)
    city.pay("TX-2", 0, "BC-1", "NB-2", 3_000)
    city.pay("TX-3", 0, "BC-1", "NB-2", 1_500)
    model.amounts = [88_000]                          # 85,000 and 3,000, not the 1,500
    async with playing(monkeypatch, city, model):
        await write(city)
        case = (await until(closed))[0]
    assert set(case["disputed"]) == {"TX-1", "TX-2"} and case["outcome"] == "RECOVERED"
    assert sorted(f["amount"] for f in city.freezes.values()) == [3_000, 85_000]


async def test_a_relative_reports_what_the_owner_reported_too(monkeypatch):
    city, model = theft_city(), Model()
    city.account("BC-9")
    async with playing(monkeypatch, city, model):
        await write(city)
        await until(lambda: db.row("SELECT 1 FROM cases WHERE trace IS NOT NULL"))
        model.whose, model.owner = "someone_else", "Test Persson"
        await write(city, "MSG-2", "C-9", ("BC-9",), None, "my mother lost money", "DOEL")
        cases = await until(lambda: closed(2))
        links = await db.rows("SELECT account_id FROM case_links")
    assert sorted(c["outcome"] for c in cases) == ["DUPLICATE", "RECOVERED"] and len(requests(city)) == 1 and len(links) == 1


async def test_made_up_evidence_counts_as_no_answer(monkeypatch):
    """Twice made up: nothing is frozen on it, and we ask again. Then the real answer comes."""
    city, model = theft_city(), Model()
    model.names = ("TX-MADE-UP", "TX-MADE-UP")
    async with playing(monkeypatch, city, model):
        await write(city)
        await until(lambda: db.row("SELECT 1 FROM case_steps WHERE result = 'the model named evidence that does not exist'"))
        assert not requests(city)
        case = (await until(closed))[0]
    assert case["outcome"] == "RECOVERED" and len(requests(city)) == 1


async def test_a_quarrel_freezes_nobody(monkeypatch):
    city, model = theft_city(), Model()
    model.verdict = "not_theft"
    async with playing(monkeypatch, city, model):
        await write(city)
        case = (await until(closed))[0]
    assert case["outcome"] == "REJECTED" and not requests(city)


async def test_unfreeze_needs_the_owner(monkeypatch):
    city, model = theft_city(), Model()
    model.wants = "unfreeze"
    city.answers["SOURCE_OF_MONEY"] = "salary"
    city.freezes["FZ-0"] = {"freeze_id": "FZ-0", "account_id": "NB-1", "amount": 500, "kind": "PERMANENT", "basis": "OLD", "status": "ACTIVE"}
    async with playing(monkeypatch, city, model):
        await write(city, "MSG-1", "C-5", ("BC-1",), None, "unfreeze NB-1")
        await until(lambda: db.row("SELECT 1 FROM messages WHERE reply IS NOT NULL OR case_uid IS NOT NULL"))
        assert city.freezes["FZ-0"]["status"] == "ACTIVE" and not requests(city, "RELEASE_FREEZE")
        await write(city, "MSG-2", "C-NB-1", ("NB-1",), None, "please free my salary", "NEON")
        case = (await until(closed))[0]
    assert case["outcome"] == "RELEASED" and city.freezes["FZ-0"]["status"] == "RELEASED"


async def test_duplicate_events_and_a_reused_run_name():
    name, event = f"c{uuid.uuid4().hex[:5]}", {"run_id": "R-1", "n": 1, "kind": "BANK_JOINED", "at": START.isoformat(), "bank": "BCB", "name": "B", "token": "t1"}
    first, _ = await inbox.accept(name, event)
    assert (await inbox.accept(name, event))[0] == first
    second, replaced = await inbox.accept(name, event | {"token": "t2"})
    assert second != first and replaced == [first]
    stored = await db.rows("SELECT payload FROM events WHERE run_uid = ANY(%s)", [first, second])
    assert len(stored) == 2 and all("token" not in e["payload"] for e in stored)


async def test_each_bank_sees_only_its_side(monkeypatch):
    city = theft_city()
    async with playing(monkeypatch, city, Model()):
        await write(city)
        case = (await until(closed))[0]

    async def now_of(_):
        return None

    neon = await bank_view.case("NEON", case["case_uid"], now_of)
    bcb = await bank_view.case("BCB", case["case_uid"], now_of)
    assert await bank_view.case("SKY", case["case_uid"], now_of) is None
    assert neon["customer"] is None and neon["messages"] == [] and neon["evidence"] == [] and neon["message_to_caller"] is None
    assert "Test Person" not in str(neon) and "BC-1'" not in str(neon) and "NB-1" in str(neon)
    assert bcb["customer"]["name"] == "Test Person" and "NB-1'" not in str(bcb) and "Owner Of NB-1" not in str(bcb)


async def test_ids_under_a_reason_are_masked_too():
    shown = bank_view.Viewer("BCB", None).whole([{"text": "Money went to NB-4471.", "evidence_ids": ["NB-4471", "BC-2207", "TX-1"]}])
    assert shown == [{"text": "Money went to NB-••71.", "evidence_ids": ["NB-••71", "BC-2207", "TX-1"]}]


async def test_the_search_for_private_data_finds_what_is_there(monkeypatch):
    city = theft_city()
    async with playing(monkeypatch, city, Model()):
        await write(city)
        await until(closed)
    found = await private_check.search()
    assert found["clean"] and sum(p["lines"] for p in found["places"]) > 20
    await db.run("UPDATE messages SET text = 'call ০১৭১২-৩৪৫৬৭৮'")
    KEPT_LOG.append('sent {"code": "482913"}')
    try:
        log, tables, _ = (found := await private_check.search())["places"]
        assert not found["clean"] and log["codes"] == 1 and tables["phones"] >= 1 and tables["found_in"] == ["messages"]
    finally:
        KEPT_LOG.clear()


async def test_no_phone_is_ever_stored(monkeypatch):
    city = theft_city()
    async with playing(monkeypatch, city, Model()):
        await write(city, text="call me 01XXX-110234 or ০১৭১২৩৪৫৬৭৮")
        await until(closed)
    for table in ("events", "messages", "lookups", "case_steps", "outbox", "cases"):
        text = str(await db.rows(f"SELECT t::text FROM {table} t"))
        assert "110234" not in text and "০১৭১২" not in text
