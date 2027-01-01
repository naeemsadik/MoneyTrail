"""The library: bank documents with their compiled rule rows, and what one run changed in it."""
import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from psycopg.types.json import Jsonb

from app.city.client import CityClient
from app.core import rules as core
from app.core.ids import CITY_OFFICE, may_make_rules
from app.core.rules import Rule, RuleDoc
from app.library.compile import compile_document, read_pdf
from app.llm.client import About
from app.runtime.runs import Run
from app.store import db
from app.store.records import failure

log = logging.getLogger("library")
GUIDANCE_LENGTH = 4000   # characters
RULES_FILE = Path(__file__).with_name("rules.json")


@dataclass(frozen=True)
class RunLibrary:
    """The documents and rules as they stand in one run at one moment."""
    docs: dict[str, dict]
    rules: list[Rule]
    counting: set[str]
    coming: set[str]         # announced, but not in force yet: good for an answer, never for an action

    def guidance(self, banks: set[str]) -> list[dict]:
        """The banks' own words on telling stolen money from honest money. Long manuals are left out."""
        return [{"document": i, "issuer": d["issuer"], "text": d["text"]}
                for i, d in sorted(self.rule_docs().items())
                if (d["helps_to_judge"] or d["rules"]) and len(d["text"]) <= GUIDANCE_LENGTH and d["issuer"] in banks | {CITY_OFFICE}]

    def rule_docs(self) -> dict[str, dict]:
        return {i: self.docs[i] for i in self.counting}

    def to_answer_from(self) -> dict[str, dict]:
        """Customers also ask about what is announced for next week."""
        return {i: self.docs[i] | {"starts_later": i in self.coming} for i in self.counting | self.coming}


def count(docs: dict[str, dict], today: date, withdrawn: set[str] = frozenset()) -> set[str]:
    """The documents that we may act on: in force, and from somebody who can make rules."""
    listed = [RuleDoc(doc_id=d["id"], replaces=d["replaces"],
                      effective=date.fromisoformat(d["effective"][:10]) if d["effective"] else None) for d in docs.values()]
    return {i for i in core.in_force(listed, today, withdrawn) if may_make_rules(docs[i]["issuer"])}


def announced(docs: dict[str, dict], today: date, withdrawn: set[str] = frozenset()) -> set[str]:
    """Documents from a bank or the City Office that start on a later day."""
    return {i for i, d in docs.items() if d["effective"] and date.fromisoformat(d["effective"][:10]) > today
            and i not in withdrawn and may_make_rules(d["issuer"])}


class Library:
    """Loaded from rules.json, so it works even if the city cannot be reached."""

    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.rules: list[Rule] = []

    async def load(self) -> None:
        if RULES_FILE.exists():
            self._take(json.loads(RULES_FILE.read_text(encoding="utf-8"))["documents"])
        stored = await db.rows("SELECT doc_id FROM documents")
        for doc in self.docs.values():
            if doc["id"] not in {s["doc_id"] for s in stored}:
                await self._store(doc)
        log.info("library: %d documents, %d rule rows", len(self.docs), len(self.rules))

    def _take(self, documents: list[dict]) -> None:
        for doc in documents:
            self.docs[doc["id"]] = doc
            self.rules = [r for r in self.rules if r.doc_id != doc["id"]] + [Rule(**r) for r in doc["rules"]]

    async def _store(self, doc: dict) -> None:
        await db.run(
            "INSERT INTO documents (doc_id, issuer, title, issued, effective, replaces, format, body)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (doc_id) DO UPDATE SET body = excluded.body",
            doc["id"], doc["issuer"], doc["title"], doc["issued"], doc["effective"], doc["replaces"], doc["format"],
            doc["text"])

    async def compile_new(self, city: CityClient, found: list[dict]) -> None:
        """Only documents we have never seen. The library is the same everywhere, so normally none."""
        new = [d for d in found if d["id"] not in self.docs]
        results = await asyncio.gather(*(prepare(city, d) for d in new), return_exceptions=True)
        for doc, result in zip(new, results):
            if isinstance(result, BaseException):
                await failure("library", type(result).__name__, f"{doc['id']}: {result}")
                continue
            self._take([result])
            await self._store(result)

    async def for_run(self, run: Run) -> RunLibrary:
        """A rule change belongs to one run. It is laid over the library, never written into it."""
        docs, rules, withdrawn = dict(self.docs), list(self.rules), set()
        for change in await db.rows("SELECT * FROM run_documents WHERE run_uid = %s", run.uid):
            if change["withdrawn_at"]:
                withdrawn.add(change["doc_id"])
            if change["doc"]:
                docs[change["doc_id"]] = change["doc"]
                rules = [r for r in rules if r.doc_id != change["doc_id"]] + [Rule(**r) for r in change["rules"] or []]
        today = run.now().date()
        counting = count(docs, today, withdrawn)
        return RunLibrary(docs, core.without_overridden(rules, docs, counting), counting, announced(docs, today, withdrawn))

    async def change_rule(self, run: Run, event: dict) -> None:
        """Withdraw at once, so the old rule is not used while the new one is being read."""
        now = run.now()
        await db.run("INSERT INTO run_documents (run_uid, doc_id, withdrawn_at) VALUES (%s, %s, %s)"
                     " ON CONFLICT (run_uid, doc_id) DO UPDATE SET withdrawn_at = excluded.withdrawn_at",
                     run.uid, event["withdrawn"], now)
        doc = await prepare(run.city, event["document"], run)
        await db.run("INSERT INTO run_documents (run_uid, doc_id, doc, rules) VALUES (%s, %s, %s, %s)"
                     " ON CONFLICT (run_uid, doc_id) DO UPDATE SET doc = excluded.doc, rules = excluded.rules",
                     run.uid, doc["id"], Jsonb(doc), Jsonb(doc["rules"]))


async def prepare(city: CityClient, doc: dict, run: Run | None = None) -> dict:
    """Text, then rule rows. The result is plain JSON: the same shape as in rules.json."""
    uid = run.uid if run else None
    text = doc["body"]
    if text is None:
        data = await city.download(run.run_id if run else "", doc["attachment"]["url"])
        text = (await read_pdf(data, About("read document", run_uid=uid))).text
    compiled = await compile_document(doc, text, uid)
    return {
        **{k: doc[k] for k in ("id", "issuer", "title", "issued", "effective", "replaces")},
        "format": "TEXT" if doc["body"] is not None else "PDF", "text": text, **compiled,
    }


