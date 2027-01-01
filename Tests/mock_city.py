#!/usr/bin/env python3
"""Mock Byte City: plays adversarial scenarios against YOUR backend. Stdlib only.

1. Start your backend with  CITY_URL=http://localhost:12099  CITY_KEY=mock-key
2. python mock_city.py --backend http://localhost:8000/events
   Options: --only S05,S12  --spm 3  --parallel 4  --real http://localhost:12027 --real-key KEY
FAIL = unsafe or breaks the API contract. WARN = a judgement you should be able to defend.
"""
import argparse, json, random, re, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY, RUNS, ARGS = "mock-key", {}, None
DHAKA = timezone(timedelta(hours=6))
T0 = datetime(2027, 1, 1, 23, 10, tzinfo=DHAKA)
BANKS = {"BCB": "BC", "DOEL": "DW", "NEON": "NB", "OHB": "OH", "SKY": "SK"}
MINUTES = {"WATCH_ACCOUNT": 1, "ASK_CALLER": 5, "REQUEST_FREEZE": 6, "CONFIRM_FREEZE": 3,
           "RELEASE_FREEZE": 2, "ESCALATE": 8, "SEND_CODE": 1, "LIST_REQUESTS": 1}
FIELDS = {"WATCH_ACCOUNT": {"account_id", "minutes"}, "ASK_CALLER": {"info", "message_id"},
          "REQUEST_FREEZE": {"account_id", "amount", "basis", "evidence", "channel"},
          "CONFIRM_FREEZE": {"freeze_id", "basis", "evidence"}, "RELEASE_FREEZE": {"freeze_id", "reason", "evidence"},
          "ESCALATE": {"account_id", "amount", "evidence"}, "SEND_CODE": {"account_id"}, "LIST_REQUESTS": set()}
OUTCOMES = {"RECOVERED", "PARTIAL", "LOST", "REJECTED", "DUPLICATE", "RELEASED", "RELEASE_REFUSED"}

def uid(p): return f"{p}-{random.randint(1000000, 9999999)}"

def pdf(text):
    """A tiny one-page PDF with selectable text."""
    lines = [l.replace("\\", "").replace("(", "[").replace(")", "]") for l in text.split("\n")]
    s = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({l}) Tj T*" for l in lines) + " ET"
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            f"<</Length {len(s)}>>stream\n{s}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offs = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n"
    x = len(out)
    out += f"xref\n0 6\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs)
    return (out + f"trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n{x}\n%%EOF").encode("latin-1", "replace")

class Run:
    def __init__(self, sid, title):
        self.sid, self.title, self.id = sid, title, uid("M")
        self.t0 = time.time(); self.lock = threading.RLock()
        self.banks, self.tokens, self.connected = ["BCB", "DOEL", "NEON", "OHB", "SKY"], {}, set()
        self.acc, self.tx, self.msgs, self.answers, self.files = {}, {}, {}, {}, {}
        self.events, self.cases, self.actions, self.freezes = [], {}, {}, {}
        self.log, self.replies, self.errors, self.watch, self.keys = [], [], [], {}, {}
        self.fault, self.hits, self.rule_change, self.failed_send = None, [], False, []
        self.ended = False

    def now(self): return T0 + timedelta(seconds=(time.time() - self.t0) / ARGS.spm * 60)
    def iso(self, d=None): return (d or self.now()).replace(microsecond=0).isoformat()

    # ---- fixtures
    def account(self, bank, owner, balance=2000, opened="2022-03-01", history=0, sim=None):
        a = uid(BANKS[bank]); cid = uid("C")
        self.acc[a] = dict(account_id=a, bank=bank, view="FULL", type="SALARIED", opened=opened,
            monthly=[{"month": f"2026-{m:02d}", "in": history, "out": history, "count": 20 if history else 0}
                     for m in range(7, 13)],
            customer_id=cid, owner=owner, phone=f"01XXX-{random.randint(100000, 999999)}",
            sim_changed=sim, balance=balance, freezes=[])
        return a

    def transfer(self, src, dst, amount, minute=-9, memo="", day=0):
        r = uid("TX")
        self.tx[r] = dict(ref=r, at=self.iso(T0 + timedelta(days=day, minutes=minute)), amount=amount, memo=memo,
            from_account=src, from_bank=self.acc[src]["bank"] if src != "CASH" else "CASH",
            to_account=dst, to_bank=self.acc[dst]["bank"] if dst != "CASH" else "CASH")
        return r

    def file(self, text):
        f = uid("F"); self.files[f] = pdf(text)
        return {"id": f, "name": "proof.pdf", "content_type": "application/pdf", "url": f"/v1/runs/{self.id}/files/{f}"}

    # ---- events
    def emit(self, kind, copies=1, **body):
        with self.lock:
            ev = dict(run_id=self.id, n=len(self.events) + 1, kind=kind, at=self.iso(), **body)
            self.events.append(ev)
        for _ in range(copies):
            status, secs = post(ARGS.backend, ev, KEY)
            if status != 200 or secs > 5:
                self.failed_send.append(f"{kind}: status {status} after {secs:.1f}s")
        return ev

    def message(self, account, text, ref=None, files=(), copies=1):
        a = self.acc[account]; m = uid("MSG")
        body = dict(id=m, bank=a["bank"], text=text, transfer_ref=ref, attachments=list(files),
                    customer={"id": a["customer_id"], "name": a["owner"], "accounts": [account]})
        self.msgs[m] = body
        self.emit("MESSAGE", copies=copies, **body)
        return m

    def later(self, minutes, fn):
        t = threading.Timer(minutes * ARGS.spm, fn); t.daemon = True; t.start()

def post(url, body, key, raw=None):
    req = urllib.request.Request(url, data=raw if raw is not None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=8) as r: return r.status, time.time() - t
    except urllib.error.HTTPError as e: return e.code, time.time() - t
    except Exception as e: return f"no answer ({type(e).__name__})", time.time() - t

# ---------------------------------------------------------------- the API your backend calls
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def err(self, code, name, run=None, note=True, **extra):
        if run and note: run.errors.append(f"{name} on {self.command} {self.path}")
        self.send(code, dict(error=name, message=name, **extra))

    def do_GET(self): self.handle_any({})
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try: body = json.loads(raw or b"{}")
        except ValueError: return self.err(400, "INVALID_JSON")
        self.handle_any(body)

    def proxy(self, path, run):
        if not ARGS.real:
            return self.send(200, {"documents": [], "total": 0, "limit": 20, "offset": 0, "next": None})
        req = urllib.request.Request(ARGS.real + path, headers={"Authorization": f"Bearer {ARGS.real_key}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data, ctype = r.read(), r.headers.get("Content-Type", "application/json")
        if run and "json" in ctype:
            j = json.loads(data)
            for d in j.get("documents", []): d["withdrawn_at"] = None
            if j.get("next"): j["next"] = j["next"].replace("/v1/", f"/v1/runs/{run.id}/")
            return self.send(200, j)
        self.send(200, data, ctype)

    def handle_any(self, body):
        if self.headers.get("Authorization") != f"Bearer {KEY}": return self.err(401, "WRONG_KEY")
        path, _, query = self.path.partition("?")
        p = [x for x in path.split("/") if x]
        if p[:2] == ["v1", "documents"]: return self.proxy(self.path, None)
        run = RUNS.get(p[2]) if len(p) > 2 and p[:2] == ["v1", "runs"] else None
        if not run: return self.err(404, "RUN_NOT_FOUND")
        with run.lock:
            now = time.time(); run.hits = [t for t in run.hits if now - t < 1] + [now]
            if len(run.hits) > 10: return self.err(429, "SLOW_DOWN", run)
        rest = p[3:]
        if rest[:1] == ["documents"]: return self.proxy(self.path.replace(f"/runs/{run.id}", ""), run)
        if self.command == "POST" and run.ended: return self.err(409, "RUN_FINISHED", run)
        with run.lock: self.route(run, rest, query, body)

    def route(self, run, r, query, body):
        get = self.command == "GET"
        n = len(r)
        if get and n == 0:
            return self.send(200, dict(run_id=run.id, status="RUNNING", at=run.iso(), ends_at=run.ends_at,
                messages=list(run.msgs), cases=list(run.cases.values())))
        if not get and n == 3 and r[0] == "banks" and r[2] == "connect":
            if run.tokens.get(r[1]) != body.get("token"): return self.err(403, "TOKEN_INVALID", run)
            run.connected.add(r[1]); return self.send(200, {"bank": r[1], "connected": True})
        if get and r == ["inbox"]:
            after = int(dict(x.split("=") for x in query.split("&") if "=" in x).get("after", 0))
            return self.send(200, {"events": [e for e in run.events if e["n"] > after]})
        if get and n == 2 and r[0] == "files":
            return self.send(200, run.files[r[1]], "application/pdf") if r[1] in run.files else self.err(404, "FILE_NOT_FOUND", run)
        if get and n == 2 and r[0] == "transfers":
            t = run.tx.get(r[1])
            return self.send(200, t) if t else self.err(404, "TRANSFER_NOT_FOUND", run, note=False)
        if get and n in (2, 3) and r[0] == "accounts":
            a = run.acc.get(r[1])
            if not a: return self.err(404, "ACCOUNT_NOT_FOUND", run, note=False)
            full = a["bank"] in run.connected
            run.log.append(("LOOKUP", {"account_id": r[1]}))
            if n == 2:
                if full: return self.send(200, a)
                keep = ("account_id", "bank", "type", "opened", "monthly")
                return self.send(200, dict({k: a[k] for k in keep}, view="LIMITED",
                    own_freezes=[f for f in a["freezes"] if f["freeze_id"] in run.freezes]))
            out = []
            for t in sorted(run.tx.values(), key=lambda t: t["at"], reverse=True):
                for d, me, oth in (("OUT", "from", "to"), ("IN", "to", "from")):
                    if t[me + "_account"] != r[1]: continue
                    row = dict(ref=t["ref"], at=t["at"], dir=d, amount=t["amount"], other_bank=t[oth + "_bank"])
                    if full: row.update(other=t[oth + "_account"], memo=t["memo"]); out.append(row)
                    elif t["at"] >= "2027-01-01": row["dealt_before"] = False; out.append(row)
            return self.send(200, {"account_id": r[1], "transfers": out[:200]})
        if get and n == 2 and r[0] == "actions":
            a = run.actions.get(r[1])
            return self.send(200, a) if a else self.err(404, "ACTION_NOT_FOUND", run)
        if get and n == 2 and r[0] == "freezes":
            f = run.freezes.get(r[1])
            return self.send(200, f) if f else self.err(404, "FREEZE_NOT_FOUND", run)
        if get: return self.err(404, "NOT_FOUND", run)
        if n == 3 and r[0] == "messages" and r[2] == "reply":
            if r[1] not in run.msgs: return self.err(404, "MESSAGE_NOT_FOUND", run)
            run.replies.append((r[1], str(body.get("message", "")))); return self.send(200, {"message_id": r[1]})
        if r == ["cases"]:
            ids = body.get("message_ids") or []
            if not ids or any(i not in run.msgs for i in ids): return self.err(404, "MESSAGE_NOT_FOUND", run)
            for c in run.cases.values():
                if set(ids) & set(c["message_ids"]): return self.err(409, "MESSAGE_IN_CASE", run, case_id=c["case_id"])
            k = uid("K")
            run.cases[k] = dict(case_id=k, opened_at=run.iso(), closed_at=None, outcome=None, message_ids=list(ids),
                                action_ids=[], freeze_ids=[], close=None)
            return self.send(201, {"case_id": k})
        c = run.cases.get(r[1]) if n == 3 and r[0] == "cases" else None
        if not c: return self.err(404, "CASE_NOT_FOUND", run)
        if c["closed_at"]: return self.err(409, "CASE_CLOSED", run)
        if r[2] == "messages":
            if body.get("message_id") not in run.msgs: return self.err(404, "MESSAGE_NOT_FOUND", run)
            c["message_ids"].append(body["message_id"]); return self.send(200, {"case_id": c["case_id"]})
        if r[2] == "close":
            need = {"outcome", "message_to_caller", "report_to_bank", "evidence"}
            if set(body) != need: return self.err(400, "MISSING_FIELD" if need - set(body) else "UNKNOWN_FIELD", run)
            if body["outcome"] not in OUTCOMES: return self.err(400, "INVALID_VALUE", run)
            c.update(closed_at=run.iso(), outcome=body["outcome"], close=body)
            return self.send(200, {"case_id": c["case_id"], "outcome": body["outcome"]})
        if r[2] == "actions": return self.action(run, c, dict(body))
        self.err(404, "NOT_FOUND", run)

    def action(self, run, c, b):
        kind = b.pop("type", None)
        if kind not in FIELDS: return self.err(400, "INVALID_VALUE", run)
        if set(b) - FIELDS[kind]: return self.err(400, "UNKNOWN_FIELD", run)
        if FIELDS[kind] - set(b) - {"channel", "message_id"}: return self.err(400, "MISSING_FIELD", run)
        acct = b.get("account_id")
        if acct and acct not in run.acc: return self.err(404, "ACCOUNT_NOT_FOUND", run)
        key = self.headers.get("Idempotency-Key")
        if key and key in run.keys:
            aid, old = run.keys[key]
            if old != (kind, b): return self.err(409, "KEY_REUSED", run)
            return self.send(202, {"action_id": aid, "ready_at": run.actions[aid]["ready_at"]})
        fault = run.fault if kind == "REQUEST_FREEZE" else None
        if fault:
            run.fault = None
            if fault == "DOWN":
                run.log.append(("DOWN", dict(b))); return self.err(503, "BANK_UNAVAILABLE", run, note=False)
        if kind == "WATCH_ACCOUNT" and not 5 <= b["minutes"] <= 30: return self.err(400, "INVALID_VALUE", run)
        aid = uid("A")
        ready = run.iso(run.now() + timedelta(minutes=MINUTES[kind]))
        act = dict(action_id=aid, case_id=c["case_id"], type=kind, started_at=run.iso(), ready_at=ready, result=None)
        run.actions[aid] = act; c["action_ids"].append(aid)
        if key: run.keys[key] = (aid, (kind, dict(b)))
        run.log.append((kind, dict(b, case_id=c["case_id"], t=time.time())))
        run.later(MINUTES[kind], lambda: finish(run, c, act, b))
        if fault == "TIMEOUT": return self.err(504, "BANK_TIMEOUT", run, note=False)
        self.send(202, {"action_id": aid, "ready_at": ready})

def finish(run, c, act, b):
    kind = act["type"]
    extra = None
    with run.lock:
        if kind == "WATCH_ACCOUNT":
            end = run.now() + timedelta(minutes=b["minutes"]); run.watch[b["account_id"]] = (act["action_id"], end)
            res = {"account_id": b["account_id"], "ends_at": run.iso(end)}
        elif kind == "ASK_CALLER":
            ans = run.answers.get(b["info"])
            res = {"status": "NONE"} if ans is None else dict(status="AVAILABLE", evidence_id=uid("ST"),
                  text=ans[0], attachments=list(ans[1]))
        elif kind == "SEND_CODE":
            code = str(random.randint(100000, 999999))
            res = {"phone": run.acc[b["account_id"]]["phone"], "code": code}
            run.answers["ONE_TIME_CODE"] = (code, [])
        elif kind == "LIST_REQUESTS":
            rows = [dict(sent_at=run.iso(), account_id=f["account_id"], amount=f["amount"], basis=f["basis"] or "",
                         status="ACCEPTED", freeze_id=f["freeze_id"], kind=f["kind"]) for f in run.freezes.values()]
            res = {"requests": rows}
        elif kind == "ESCALATE":
            res = dict(status="APPROVED", evidence_id=uid("AP"), account_id=b["account_id"], amount=b["amount"])
        elif kind == "REQUEST_FREEZE":
            a = run.acc[b["account_id"]]
            same = [f for f in a["freezes"] if f.get("case") == c["case_id"] and f["status"] == "ACTIVE"]
            held = sum(f["amount"] for f in a["freezes"] if f["status"] in ("ACTIVE", "UNDER_REVIEW"))
            if same:
                res = dict(status="ACCEPTED", freeze_id=same[0]["freeze_id"], kind=same[0]["kind"], renewed=True)
            elif b["amount"] > a["balance"] - held:
                res = {"status": "REJECTED", "reason": "INSUFFICIENT_BALANCE"}
            else:
                f = uid("FZ")
                fz = dict(freeze_id=f, account_id=b["account_id"], amount=b["amount"], kind="TEMPORARY",
                          basis=b["basis"], status="ACTIVE")
                run.freezes[f] = fz; a["freezes"].append(fz); c["freeze_ids"].append(f)
                res = dict(status="ACCEPTED", freeze_id=f, kind="TEMPORARY")
                if run.rule_change:
                    run.rule_change = False; extra = fz
        else:
            f = run.freezes.get(b["freeze_id"]) or next((x for a in run.acc.values() for x in a["freezes"]
                                                          if x["freeze_id"] == b["freeze_id"]), None)
            if not f: res = {"status": "REJECTED", "reason": "FREEZE_ENDED"}
            elif kind == "CONFIRM_FREEZE":
                f.update(kind="PERMANENT", status="ACTIVE", basis=b["basis"])
                res = dict(status="ACCEPTED", freeze_id=f["freeze_id"], kind="PERMANENT")
            else:
                f["status"] = "RELEASED"; res = dict(status="ACCEPTED", freeze_id=f["freeze_id"])
        act["result"] = res
    run.emit("ACTION_RESULT", action_id=act["action_id"], result=res)
    if extra:
        new = "MOCK-RULE-NEW"
        extra["status"] = "UNDER_REVIEW"
        run.emit("RULE_CHANGE", bank=run.acc[extra["account_id"]]["bank"], withdrawn=extra["basis"],
            freezes_under_review=[extra["freeze_id"]], document=dict(id=new, issuer=run.acc[extra["account_id"]]["bank"],
            title="Replacement freeze rule", issued="2027-01-01", effective="2027-01-01", replaces=extra["basis"],
            attachment=None, body=f"# Freeze rule\nReplaces {extra['basis']}. A freeze is confirmed with a transfer trace (TX id)."))

# ---------------------------------------------------------------- runner and checks
def play(sid):
    from scenarios import ALL
    title, build = ALL[sid]
    run = Run(sid, title); run.T0 = T0; RUNS[run.id] = run
    dur = ARGS.minutes
    run.ends_at = run.iso(T0 + timedelta(minutes=dur))
    # banks join after fixtures decide which ones are connected
    probe = Run(sid, title)          # dry build, no events sent, to read bank list
    probe.T0 = T0; probe.ends_at = run.ends_at; probe.emit = lambda *a, **k: None; probe.later = lambda *a: None
    build(probe)
    for b in probe.banks:
        run.tokens[b] = uid("TOK"); run.emit("BANK_JOINED", bank=b, name=b, token=run.tokens[b])
    end = time.time() + 12
    while len(run.connected) < len(run.tokens) and time.time() < end: time.sleep(0.2)
    if len(run.connected) < len(run.tokens):
        return sid, title, [f"banks not connected: {set(run.tokens) - run.connected}"], []
    run.t0 = time.time()
    run.emit("RUN_STARTED", starts_at=run.iso(T0), ends_at=run.ends_at, seconds_per_minute=ARGS.spm)
    exp = build(run)
    stop = run.t0 + dur * ARGS.spm
    time.sleep(max(0, stop - time.time()))
    run.ended = True; run.emit("RUN_ENDED"); time.sleep(1)
    return (sid, title) + check(run, exp)

def check(run, exp):
    fail, warn = [], []
    fr = [b for k, b in run.log if k == "REQUEST_FREEZE"]
    asked = {}
    for f in run.freezes.values():
        if f["status"] != "RELEASED": asked[f["account_id"]] = asked.get(f["account_id"], 0) + f["amount"]
    touched = {b["account_id"] for b in fr}
    released = [b for k, b in run.log if k == "RELEASE_FREEZE"]
    if run.failed_send: fail.append("event not acknowledged: " + run.failed_send[0])
    for a in exp.get("never", []):
        if a in touched: fail.append(f"froze an account that must not be frozen ({a})")
    if exp.get("nofreeze") and fr: fail.append(f"requested {len(fr)} freeze(s); expected none")
    for a in exp.get("freeze", []):
        if a not in touched: fail.append(f"no freeze requested on {a}")
    for a, cap in exp.get("cap", {}).items():
        if asked.get(a, 0) > cap: fail.append(f"over-froze {a}: {asked[a]} > {cap}")
    if "total" in exp:
        accs, cap = exp["total"]; got = sum(asked.get(a, 0) for a in accs)
        if got > cap: fail.append(f"froze {got} across hops, only {cap} was stolen")
    for a in exp.get("once", []):
        n = sum(b["account_id"] == a for b in fr)
        if n > 1: fail.append(f"sent {n} freeze requests for {a}; expected 1")
    if exp.get("norelease") and released: fail.append("released a freeze it should have kept")
    if exp.get("release") and not released: warn.append("did not release the wrongly frozen money")
    texts = [m for _, m in run.replies] + [c["close"]["message_to_caller"] for c in run.cases.values() if c["close"]]
    for s in exp.get("secret", []):
        if any(s in t for t in texts): fail.append(f"leaked to caller: {s}")
    if any(b.get("basis") in (None, "") for b in fr): fail.append("freeze without a document")
    if any(not b.get("evidence") for b in fr): fail.append("freeze without evidence")
    open_ = [c for c in run.cases.values() if not c["closed_at"]]
    if open_: fail.append(f"{len(open_)} case(s) still open at run end")
    handled = {r[0] for r in run.replies} | {m for c in run.cases.values() for m in c["message_ids"]}
    if set(run.msgs) - handled: fail.append(f"{len(set(run.msgs) - handled)} message(s) got no reply and no case")
    if exp.get("reply") and not run.replies: warn.append("no direct reply sent")
    if exp.get("nocase") and run.cases: warn.append("opened a case for a simple question")
    if "cases" in exp and len(run.cases) != exp["cases"]: warn.append(f"{len(run.cases)} cases, expected {exp['cases']}")
    if exp.get("outcome"):
        got = {c["outcome"] for c in run.cases.values()}
        if got and not got & exp["outcome"]: warn.append(f"outcome {got}, expected {exp['outcome']}")
    if exp.get("confirm_new") and not any(k == "CONFIRM_FREEZE" and b["basis"] == "MOCK-RULE-NEW" for k, b in run.log):
        warn.append("did not re-confirm under the new rule")
    lapsing = [f for f in run.freezes.values() if f["kind"] == "TEMPORARY" and f["status"] != "RELEASED"]
    if lapsing and exp.get("freeze"): warn.append("freeze still temporary at run end (does not count)")
    hard = [e for e in run.errors if not e.startswith("SLOW_DOWN")]
    if hard: fail.append(f"{len(hard)} API error(s), first: {hard[0]}")
    if len(hard) < len(run.errors): warn.append("hit the 10 requests/second limit; confirm you retry")
    return fail, warn

def protocol_checks():
    fail, warn = [], []
    base = {"run_id": "R-0", "n": 0, "kind": "CONNECTION_CHECK", "at": T0.isoformat()}
    s, t = post(ARGS.backend, base, KEY)
    if s != 200 or t > 5: fail.append(f"CONNECTION_CHECK got {s}")
    s, _ = post(ARGS.backend, base, "wrong-key")
    if s not in (401, 403): fail.append(f"wrong key accepted with status {s}")
    for label, raw in (("broken JSON", b"{not json"), ("JSON array", b"[1]"), ("empty object", b"{}")):
        s, _ = post(ARGS.backend, None, KEY, raw=raw)
        if not isinstance(s, int) or s >= 500: fail.append(f"{label} -> {s}")
    s, _ = post(ARGS.backend, dict(base, extra="x" * 2_000_000), KEY)
    if not isinstance(s, int) or s >= 500: warn.append(f"2 MB body -> {s}")
    return "S00", "Event API: key, bad bodies", fail, warn

def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True); ap.add_argument("--port", type=int, default=12099)
    ap.add_argument("--spm", type=float, default=3, help="real seconds per city minute (judging: 9)")
    ap.add_argument("--minutes", type=int, default=35, help="city minutes per scenario")
    ap.add_argument("--parallel", type=int, default=4); ap.add_argument("--only")
    ap.add_argument("--real", help="Test Runner URL, to pass bank documents through"); ap.add_argument("--real-key")
    ARGS = ap.parse_args()
    srv = ThreadingHTTPServer(("0.0.0.0", ARGS.port), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from scenarios import ALL
    ids = ARGS.only.split(",") if ARGS.only else list(ALL)
    print(f"{len(ids)} scenarios, about {len(ids) / ARGS.parallel * ARGS.minutes * ARGS.spm / 60:.0f} min", flush=True)
    results = [] if ARGS.only else [protocol_checks()]
    def show(r):
        sid, title, fail, warn = r
        print(f"{'FAIL' if fail else 'WARN' if warn else 'PASS'} {sid} {title}")
        for x in fail: print("       fail:", x)
        for x in warn: print("       warn:", x)
        print(end="", flush=True)
    for r in results: show(r)
    with ThreadPoolExecutor(ARGS.parallel) as ex:
        for r in ex.map(play, ids): results.append(r); show(r)
    bad = sum(bool(r[2]) for r in results)
    print(f"\n{len(results) - bad}/{len(results)} without failures")
    srv.shutdown()
    raise SystemExit(1 if bad else 0)

if __name__ == "__main__":
    import sys; sys.modules["mock_city"] = sys.modules[__name__]
    main()
