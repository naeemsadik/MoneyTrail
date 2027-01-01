"""A very small Byte City for tests: accounts, transfers, freezes, and banks that fail on demand."""
import asyncio
import itertools
import json
import time
from datetime import datetime, timedelta

import httpx

from app.city.clock import DHAKA, iso

START = datetime(2027, 1, 1, 22, 50, tzinfo=DHAKA)
TAKES = {"WATCH_ACCOUNT": 1, "ASK_CALLER": 5, "REQUEST_FREEZE": 6, "CONFIRM_FREEZE": 3, "RELEASE_FREEZE": 2,
         "ESCALATE": 8, "SEND_CODE": 1, "LIST_REQUESTS": 1}


class FakeCity:
    def __init__(self, seconds_per_minute=0.6, length=32):
        self.spm, self.length, self.began = seconds_per_minute, length, time.monotonic()
        self.balances, self.transfers, self.freezes = {}, [], {}
        self.cases, self.actions, self.answers, self.replies, self.closed = {}, {}, {}, {}, {}
        self.seen_keys, self.calls, self.trouble = {}, [], {}   # trouble: type -> list of "503", "504 lost", "504 done"
        self.ids, self.n, self.events = itertools.count(1), itertools.count(1), []
        self.connected, self.deliver = {"BCB", "NEON", "DOEL"}, None
        self.opened_twice = 0
        self.lasts, self.lapses = None, {}   # minutes a temporary freeze really lasts; None: until the end

    def now(self):
        return START + timedelta(minutes=(time.monotonic() - self.began) / self.spm)

    def account(self, account_id, balance=0, opened="2020-01-01"):
        self.balances[account_id] = {"balance": balance, "opened": opened}

    def pay(self, ref, minute, source, target, amount):
        self.transfers.append({"ref": ref, "at": START + timedelta(minutes=minute), "amount": amount, "source": source, "target": target})

    async def emit(self, kind, **fields):
        event = {"run_id": "R-1", "n": next(self.n), "kind": kind, "at": iso(self.now()), **fields}
        self.events.append(event)
        await self.deliver(event)

    def transport(self):
        return httpx.MockTransport(self.handle)

    # --- answers ------------------------------------------------------------------------------

    async def handle(self, request):
        parts = request.url.path.strip("/").split("/")
        body = json.loads(request.content or b"{}")
        if parts == ["v1", "documents"]:
            return self.say({"documents": [], "total": 0, "next": None})
        rest = parts[3:]
        if request.method == "GET":
            return self.read(rest)
        if rest[0] == "messages":
            self.replies[rest[1]] = body["message"]
            return self.say({"message_id": rest[1]})
        if rest == ["cases"]:
            known = next((c for c, m in self.cases.items() if set(m) & set(body["message_ids"])), None)
            if known:
                self.opened_twice += 1
                return self.say({"error": "MESSAGE_IN_CASE", "case_id": known}, 409)
            case_id = f"K-{next(self.ids)}"
            self.cases[case_id] = body["message_ids"]
            return self.say({"case_id": case_id}, 201)
        if rest[-1] == "messages":
            self.cases[rest[1]].append(body["message_id"])
            return self.say({"case_id": rest[1]})
        if rest[-1] == "close":
            self.closed[rest[1]] = body
            return self.say({"case_id": rest[1], "outcome": body["outcome"]})
        return self.act(rest[1], body, request.headers.get("idempotency-key"))

    def say(self, body, status=200):
        return httpx.Response(status, json=body)

    def read(self, rest):
        kind = rest[0] if rest else "run"
        if kind == "run":
            cases = [{"case_id": c, "closed_at": "x" if c in self.closed else None,
                      "action_ids": [i for i, a in self.actions.items() if a["case_id"] == c and not a.get("hidden")]} for c in self.cases]
            return self.say({"status": "RUNNING", "at": iso(self.now()), "cases": cases})
        if kind == "inbox":
            return self.say({"events": self.events})
        if kind == "transfers":
            t = next((t for t in self.transfers if t["ref"] == rest[1] and t["at"] <= self.now()), None)
            if not t:
                return self.say({"error": "TRANSFER_NOT_FOUND"}, 404)
            return self.say({"ref": t["ref"], "at": iso(t["at"]), "amount": t["amount"], "memo": "", "from_account": t["source"],
                             "from_bank": self.bank(t["source"]), "to_account": t["target"], "to_bank": self.bank(t["target"])})
        if kind == "accounts" and rest[-1] == "transfers":
            mine = [t for t in self.transfers if rest[1] in (t["source"], t["target"]) and t["at"] <= self.now()]
            rows = [{"ref": t["ref"], "at": iso(t["at"]), "dir": "OUT" if t["source"] == rest[1] else "IN", "amount": t["amount"], "memo": "",
                     "other": t["target"] if t["source"] == rest[1] else t["source"]} for t in mine]
            return self.say({"transfers": [r | {"other_bank": self.bank(r["other"])} for r in sorted(rows, key=lambda r: r["at"], reverse=True)]})
        if kind == "accounts":
            return self.say(self.account_view(rest[1]))
        if kind == "actions":
            return self.say({k: v for k, v in self.actions[rest[1]].items() if k != "body"})
        return self.say(self.freezes[rest[1]])

    @staticmethod
    def bank(account):
        return {"BC": "BCB", "NB": "NEON", "DW": "DOEL", "CASH": "CASH"}[account.split("-")[0]]

    def balance(self, account_id):
        moved = sum((t["amount"] if t["target"] == account_id else -t["amount"]) for t in self.transfers
                    if account_id in (t["source"], t["target"]) and t["at"] <= self.now())
        return self.balances[account_id]["balance"] + moved

    def account_view(self, account_id):
        return {"account_id": account_id, "bank": self.bank(account_id), "view": "FULL", "type": "PERSONAL",
                "opened": self.balances[account_id]["opened"], "monthly": [{"month": "2026-12", "in": 1000, "out": 900, "count": 4}],
                "customer_id": "C-" + account_id, "owner": "Owner Of " + account_id, "phone": "01XXX-110234", "sim_changed": None,
                "balance": self.balance(account_id), "freezes": [f for f in self.freezes.values() if f["account_id"] == account_id]}

    # --- actions ------------------------------------------------------------------------------

    def act(self, case_id, body, key):
        self.calls.append(body)
        if key in self.seen_keys:
            return self.say(self.seen_keys[key], 202)
        trouble = (self.trouble.get(body["type"]) or [""]).pop(0) if self.trouble.get(body["type"]) else ""
        if trouble == "503":
            return self.say({"error": "BANK_UNAVAILABLE", "message": "down"}, 503)
        if trouble == "504 lost":
            return self.say({"error": "BANK_TIMEOUT"}, 504)
        action_id, ready = f"A-{next(self.ids)}", self.now() + timedelta(minutes=TAKES[body["type"]])
        self.actions[action_id] = {"action_id": action_id, "case_id": case_id, "type": body["type"], "ready_at": iso(ready),
                                   "result": None, "body": body, "started": iso(self.now())}
        asyncio.get_running_loop().create_task(self.finish(action_id))
        if trouble == "504 hidden":                   # as the real city does it: only the bank's list and the freeze know
            self.actions[action_id]["hidden"] = True
            return self.say({"error": "BANK_TIMEOUT"}, 504)
        if trouble == "504 done":
            return self.say({"error": "BANK_TIMEOUT"}, 504)
        self.seen_keys[key] = {"action_id": action_id, "ready_at": iso(ready)}
        return self.say(self.seen_keys[key], 202)

    async def finish(self, action_id):
        action = self.actions[action_id]
        await asyncio.sleep(TAKES[action["type"]] * self.spm)
        action["result"] = self.result(action)
        if not action.get("hidden"):
            await self.emit("ACTION_RESULT", action_id=action_id, result=action["result"])

    async def end(self, freeze_id):
        freeze = self.freezes[freeze_id]
        while self.now() < self.lapses[freeze_id]:
            await asyncio.sleep(0.05)
        if (freeze["kind"], freeze["status"]) == ("TEMPORARY", "ACTIVE"):
            freeze["status"] = "LAPSED"
            await self.emit("FREEZE_LAPSED", freeze_id=freeze_id, account_id=freeze["account_id"], amount=freeze["amount"])

    def result(self, action):
        body, kind = action["body"], action["type"]
        if kind == "WATCH_ACCOUNT":
            return {"account_id": body["account_id"], "ends_at": iso(self.now() + timedelta(minutes=body["minutes"]))}
        if kind == "ASK_CALLER":
            text = self.answers.get(body["info"])
            return {"status": "AVAILABLE", "evidence_id": f"ST-{next(self.ids)}", "text": text, "attachments": []} if text else {"status": "NONE"}
        if kind == "REQUEST_FREEZE":
            mine = next((i for i, f in self.freezes.items() if f["account_id"] == body["account_id"]
                         and (f["kind"], f["status"]) == ("TEMPORARY", "ACTIVE") and i in self.lapses), None)
            if mine:
                self.lapses[mine] = self.now() + timedelta(minutes=self.lasts)
                return {"status": "ACCEPTED", "freeze_id": mine, "kind": "TEMPORARY", "renewed": True}
            live = sum(f["amount"] for f in self.freezes.values() if f["account_id"] == body["account_id"] and f["status"] == "ACTIVE")
            if self.balance(body["account_id"]) - live < body["amount"]:
                return {"status": "REJECTED", "reason": "INSUFFICIENT_BALANCE"}
            freeze_id = f"FZ-{next(self.ids)}"
            self.freezes[freeze_id] = {"freeze_id": freeze_id, "account_id": body["account_id"], "amount": body["amount"],
                                       "kind": "TEMPORARY", "basis": body["basis"], "status": "ACTIVE"}
            if self.lasts:
                self.lapses[freeze_id] = self.now() + timedelta(minutes=self.lasts)
                asyncio.get_running_loop().create_task(self.end(freeze_id))
            return {"status": "ACCEPTED", "freeze_id": freeze_id, "kind": "TEMPORARY"}
        if kind == "LIST_REQUESTS":
            asked = [a for a in self.actions.values() if a["type"] == "REQUEST_FREEZE" and a["case_id"] == action["case_id"]]
            return {"requests": [{"sent_at": a["started"], "account_id": a["body"]["account_id"], "amount": a["body"]["amount"],
                                  "basis": a["body"]["basis"], **(a["result"] or {"status": "PENDING"})} for a in asked]}
        freeze = self.freezes[body["freeze_id"]]
        freeze |= {"kind": "PERMANENT"} if kind == "CONFIRM_FREEZE" else {"status": "RELEASED"}
        return {"status": "ACCEPTED", "freeze_id": body["freeze_id"]} | ({"kind": "PERMANENT"} if kind == "CONFIRM_FREEZE" else {})


