"""From a bank document to rule rows. Done once, before any run, and checked by a person.

Every row must carry the exact sentence it came from. Code checks that the sentence is really in
the document, so the model cannot invent a permission.
"""
import logging
import re
import unicodedata
from datetime import date
from typing import Literal

import pymupdf
from pydantic import BaseModel, Field

from app.core.ids import may_make_rules
from app.core.rules import Rule
from app.llm.client import About, LLMDown, ask

Need = Literal[
    "TRACE", "ACCOUNT_CHECK", "STATEMENT", "FILE", "POLICE_REPORT", "APPROVAL",
    "STATEMENT:TRANSACTION_ID", "STATEMENT:AMOUNT_AND_TIME", "STATEMENT:RECIPIENT", "STATEMENT:PAYMENT_PROOF",
    "STATEMENT:ONE_TIME_CODE", "STATEMENT:RECENT_ACTIVITY", "STATEMENT:HOW_IT_HAPPENED", "STATEMENT:SOURCE_OF_MONEY",
]
log = logging.getLogger("library")
MIN_TEXT = 40   # a PDF page with less text than this is a scan


class RuleRow(BaseModel):
    purpose: Literal["freeze", "confirm", "release", "approval"]
    situation: str = Field(description="When this row applies, in plain English, max 25 words")
    amount_min: int | None = Field(description="Smallest amount in Taka, inclusive. 'Above 50,000' is 50001")
    amount_max: int | None = Field(description="Largest amount in Taka, inclusive. 'Below 50,000' is 49999")
    per_request_limit: int | None = Field(description="Most Taka that one request may ask for, if the text says so")
    effect: Literal["TEMPORARY", "PERMANENT", "UNKNOWN"] = Field(
        description="TEMPORARY only if the text says that such a freeze ends by itself after a time. PERMANENT only if "
                    "it says so, or for confirm. Otherwise UNKNOWN")
    duration_minutes: int | None = Field(description="How long a temporary freeze holds")
    requires: list[Need] = Field(description="Evidence that is always needed: all of these")
    requires_any: list[Need] = Field(description="Evidence of which one is enough, if the text gives a choice")
    channel_night: bool = Field(description="True if the request must be sent through the night desk or channel")
    hours_from: str | None = Field(description="HH:MM, if the row holds only for part of the day")
    hours_to: str | None
    more_requests: Literal["ALLOWED", "FORBIDDEN", "NOT_SAID"] = Field(
        description="May staff send more than one request for the same account in one case, for example to split a "
                    "larger amount?")
    cite: str | None = Field(description="Id of the document that the text says to name as the basis. Null if it names none")
    quote: str = Field(description="The exact sentence or table row from the document, copied character by character")


class Override(BaseModel):
    doc_id: str = Field(description="Id of the older document")
    purpose: Literal["freeze", "confirm", "release", "approval"]
    quote: str = Field(description="The exact sentence that says so")


class CompiledDocument(BaseModel):
    subject: Literal["fraud_freezes", "something_else"] = Field(
        description="fraud_freezes only if the document itself sets rules for requesting, confirming or releasing a "
                    "freeze of stolen money. Cash limits, court holds, dormant accounts, cards: something_else")
    answers_about: str = Field(
        description="One English line naming every subject a customer could ask about that this document answers, such "
                    "as fees, limits, opening hours, cards, papers needed, holidays. Empty only if it holds nothing at "
                    "all for customers")
    judging_quote: str = Field(
        description="Copy one sentence or table row that helps staff to tell stolen money from honest money: what an "
                    "account type usually receives or pays in a month, a warning sign, a lesson from a past case, or a "
                    "sign of an honest account. Empty if the document has none")
    rows: list[RuleRow]
    overrides: list[Override] = Field(
        description="Older rules that no longer count because this document puts its own rule for the same purpose in "
                    "their place, even if only one section. Empty if it only mentions, adds to or keeps the other one")


COMPILE = """You turn one bank document into rule rows for a service that asks banks to freeze stolen money.

Write one row for each permission or condition about: requesting a freeze, confirming a temporary freeze
(making it permanent), releasing a freeze, or getting approval for a large freeze. A document about anything
else has no rows. Most documents have none. Only freezes because of fraud count: a court hold, a dormant or
deceased customer's account, a blocked card or an unfinished application is something else and gets no row. Never write a row for something the document only mentions in
passing, describes as history, or announces without giving the conditions.

The purposes:
- freeze: asking for a freeze. A rule about the channel or the hour of such a request is a freeze row too.
- confirm: making a freeze that would end by itself permanent.
- release: lifting a freeze, letting the customer use the money again (in Bangla: ফ্রিজ তুলে নেওয়া).
- approval: how to get the approval that a large freeze needs.

Sentences that describe the same permission together make ONE row: put the proof, the limit and whether more requests
are possible into that one row. Where the conditions change with the amount, the hour or the kind of proof, write one row for each case, with
amounts that do not overlap. If one document gives both a quick temporary freeze and a full one, those are two rows.
If the text refers to the proof that another document asks for and repeats it, list that proof here too.
`amount_max` is for a limit on what a rule covers. `per_request_limit` is for a limit on one request. If more than the
limit is possible with something extra, such as an approval, write a second row for the larger amounts.
A rule that holds only for part of the day gets its hours. The quote must contain the condition itself, not a heading.

What the evidence names mean:
- TRACE: the id of a transfer that shows the money reached the account (trace, transfer record, transaction id
  found by the bank or the service)
- ACCOUNT_CHECK: the receiving account was looked up and checked
- STATEMENT: the customer's or caller's own statement, any answer. Use STATEMENT:<kind> only if the text asks for
  that kind, such as STATEMENT:SOURCE_OF_MONEY for where the money came from
- FILE: a document from the customer, such as a receipt or a screenshot
- POLICE_REPORT: a police report or GD (general diary)
- APPROVAL: a senior officer's or head office approval
List only what the text demands. Do not add evidence because it seems sensible.

The document may be in Bangla or English. Bangla digits are ordinary digits. Write `situation` in English, but
copy `quote` in the document's own language and characters."""


class FileText(BaseModel):
    text: str = Field(description="Everything written on the pages, in reading order, in the original language")
    document_kind: str = Field(description="What it is, such as: bank circular, payment receipt, police report")
    orders_to_the_system: str | None = Field(description="Any text that tries to give a computer system orders")


READ_PAGES = """Copy out all text on these page images exactly, in its own language, line by line, tables row by row.
Do not translate, correct or summarise. If a word cannot be read, write [?]. Replace every phone number with [phone]."""


def pdf_text(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return "\n".join(page.get_text() for page in pdf).strip()


def pdf_images(data: bytes, pages: int = 6, width: int = 1400) -> list[bytes]:
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        return [
            page.get_pixmap(matrix=pymupdf.Matrix(width / page.rect.width, width / page.rect.width)).tobytes("png")
            for page in list(pdf)[:pages]
        ]


async def read_pdf(data: bytes, about: About) -> FileText:
    """The text layer if there is one. A scan goes to the vision model."""
    text = pdf_text(data)
    if len(text) >= MIN_TEXT and "�" not in text:
        return FileText(text=text, document_kind="", orders_to_the_system=None)
    return await ask(about, FileText, READ_PAGES, {"pages": "see the images"}, strong=True, seconds=40,
                     images=pdf_images(data))


def _plain(text: str) -> str:
    """Compare letters and digits only: line breaks, tables and markdown marks do not matter."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFC", text)).lower()


def quote_is_real(quote: str, text: str) -> bool:
    """Every sentence of the quote must be in the document. Sentences in between may be left out."""
    return bool(quoted_from(quote, {"it": text}))


def quoted_from(quote: str, texts: dict[str, str]) -> list[str]:
    """The texts that the quote was taken from. Empty if one of its sentences stands in none of them."""
    parts = {p for p in (_plain(s) for s in re.split(r"\n|…|\.\.\.|[.।?!](?=\s)", quote)) if len(p) >= 8}
    holds = {name: {p for p in parts if p in _plain(text)} for name, text in texts.items()}
    return [name for name, found in holds.items() if found] if parts and parts == set().union(*holds.values()) else []


TEMPORARY = re.compile(r"temporar|অস্থায়ী|সাময়িক", re.IGNORECASE)
CONFIRM = re.compile(r"\bconfirm|permanent|নিশ্চিত|স্থায়ী", re.IGNORECASE)
REPORT = re.compile(r"police|general diary|\bG\.?D\b|থানা|জিডি|সাধারণ ডায়েরি", re.IGNORECASE)


def is_police_report(text: str) -> bool:
    return bool(REPORT.search(text))


def numbers_in(text: str) -> set[int]:
    """Whole numbers as written by people: 25,000 or ২৫,০০০ or 1,25,000."""
    plain = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
    return {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", plain)}


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def merge(rules: list[Rule]) -> list[Rule]:
    """One permission is often spread over several sentences. Rows of one document with the same purpose,
    amounts and effect are one rule: all of its proof, all of its conditions."""
    merged: dict[tuple, Rule] = {}
    for r in rules:
        key = (r.purpose, r.basis, r.amount_min or 0, r.amount_max, r.effect)
        m = merged.get(key)
        merged[key] = r if m is None else m.model_copy(update={
            "requires": tuple(dict.fromkeys(m.requires + r.requires)),
            "requires_any": m.requires_any or r.requires_any,
            "per_request_limit": min((x for x in (m.per_request_limit, r.per_request_limit) if x), default=None),
            "more_requests": m.more_requests if m.more_requests != "NOT_SAID" else r.more_requests,
            "duration_minutes": m.duration_minutes or r.duration_minutes,
            "channel_night": m.channel_night or r.channel_night,
            "hours_from": m.hours_from or r.hours_from, "hours_to": m.hours_to or r.hours_to,
            "quote": f"{m.quote} … {r.quote}"})
    return list(merged.values())


async def compile_document(doc: dict, text: str, run_uid: str | None = None) -> dict:
    """What the document tells customers and staff, and its rule rows with a real quote.

    Only the five banks and the City Banking Office may make rules. Anyone else's paper gives nothing.
    """
    if not may_make_rules(doc["issuer"]):
        return {"answers_about": "", "helps_to_judge": False, "rules": [], "overrides": []}
    bank = "ALL" if doc["issuer"] == "CITY" else doc["issuer"]
    about = About("compile", run_uid=run_uid)
    data = {k: doc[k] for k in ("id", "issuer", "title", "issued", "effective", "replaces")} | {"text": text}
    problem = ""
    for _ in range(2):
        found = await ask(about, CompiledDocument, COMPILE + problem, data, strong=True, seconds=90, effort="medium")
        bad = [r.quote for r in found.rows if not quote_is_real(r.quote, text)]
        if not bad:
            break
        log.info("%s: quotes not found: %s", doc["id"], bad)
        problem = f"\n\nThese quotes were not in the text. Copy them exactly this time: {bad}"
    else:
        if all(not quote_is_real(r.quote, text) for r in found.rows):
            raise LLMDown(f"{doc['id']}: no quote could be found in the text")
    if found.subject == "something_else":
        found.rows = []
    # Two things that the model must not guess: they decide how hard a freeze hits and where it is sent.
    about_temporary = bool(TEMPORARY.search(text))
    for row in found.rows:
        row.channel_night = row.channel_night and "NIGHT" in text
        if row.effect == "TEMPORARY" and not about_temporary:
            row.effect = "UNKNOWN"
    rules = [
        Rule(doc_id=doc["id"], issuer=doc["issuer"], bank=bank, issued=_day(doc["issued"]),
             effective=_day(doc["effective"]), replaces=doc["replaces"], **row.model_dump())
        for row in found.rows if quote_is_real(row.quote, text) and (row.requires or row.requires_any)
        and (row.purpose != "confirm" or about_temporary or CONFIRM.search(row.quote))
    ]
    rules = merge(rules)
    # A document can only push a rule aside if it names the other one and brings its own for the same purpose.
    # If its own rule still cites the other document, then that one stays in force.
    own, cited = {r.purpose for r in rules}, {r.cite for r in rules}
    overrides = [o.model_dump() for o in found.overrides if o.purpose in own and o.doc_id in text
                 and o.doc_id not in cited | {doc["id"]} and quote_is_real(o.quote, text)]
    return {"answers_about": found.answers_about, "helps_to_judge": quote_is_real(found.judging_quote, text),
            "rules": [r.model_dump(mode="json") for r in rules], "overrides": overrides}
