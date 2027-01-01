# Diagrams

Golden Hour in pictures. Each one answers one question, and names the file where you can check it. The reasons behind
the design are in [reasoning.md](reasoning.md).

| Question | Diagram |
|---|---|
| Who uses it, and what does it talk to? | [1 Context](#1-context) · [2 Use cases](#2-use-cases) |
| Where does it run, and what is inside? | [3 Deployment](#3-deployment) · [4 Components](#4-components-of-the-backend) |
| How does one theft go from message to close? | [5 Sequence: a theft](#5-sequence-a-theft-from-message-to-close) |
| What happens to a message, and to a case? | [6 Message graph](#6-activity-the-message-graph) · [7 Case graph](#7-activity-one-wake-up-of-a-case) |
| When may money be frozen? | [8 The gate](#8-activity-the-gate) · [9 Money trail](#9-example-following-the-money) |
| What if something breaks? | [10 No answer](#10-sequence-the-bank-does-not-answer) · [11 Crash](#11-sequence-the-service-dies-and-comes-back) · [12 Rule change](#12-sequence-a-bank-changes-its-rule-in-the-middle) |
| Which states are there? | [13 Case](#13-state-a-case) · [14 Freeze](#14-state-a-freeze) · [15 Outbox row](#15-state-a-row-in-the-outbox) |
| What are the data and the types? | [16 Classes](#16-classes-the-decision) · [17 Tables](#17-entities-the-database) |
| Who sees what? | [18 Bank view](#18-what-each-bank-sees) |

## 1. Context

The city tells us what happens and carries out what we ask. The model only reads and judges. People only look.

```mermaid
flowchart LR
  customer(["Bank customer"])
  officer(["Bank officer"])
  admin(["Admin"])
  subgraph city["Byte City (Test Runner or Evaluator)"]
    banks["Five banks<br/>BCB, DOEL, NEON, OHB, SKY"]
  end
  gh["<b>Golden Hour</b><br/>follows the money, decides,<br/>acts and explains"]
  llm["OpenAI<br/>reads and judges"]

  customer -- "writes to the bank" --> banks
  banks -- "events: messages, results,<br/>transfers, rule changes" --> gh
  gh -- "look up, ask, watch, freeze,<br/>confirm, release, close" --> banks
  gh <-- "text in, fixed shape out,<br/>no tools" --> llm
  officer -- "reads cases, writes notices,<br/>corrects decisions" --> gh
  admin -- "approves banks, sees<br/>failures and cost" --> gh
```

## 2. Use cases

Notice what is *not* here: no person approves a case. The service finishes every case alone.

```mermaid
flowchart LR
  c(["Customer"]):::who
  o(["Bank officer"]):::who
  a(["Admin"]):::who
  t(["Time and city"]):::who

  subgraph s["Golden Hour"]
    u1(["Report a theft"])
    u2(["Ask for frozen money back"])
    u3(["Ask a question"])
    u4(["Trace and freeze stolen money"])
    u5(["Prove or refuse a release"])
    u6(["Follow a case and its reasons"])
    u7(["Mark a decision as wrong"])
    u8(["Write notices for customers"])
    u9(["Approve or suspend a bank"])
    u10(["See failures and cost"])
    u11(["Check freezes again after a rule change"])
  end

  c --- u1 & u2 & u3
  o --- u6 & u7 & u8
  a --- u9 & u10
  t --- u11
  u1 -. includes .-> u4
  u2 -. includes .-> u5
  u7 -. "is shown to the model in" .-> u4
  u8 -. "is the first source for" .-> u3
  classDef who fill:#e8eefc,stroke:#4466bb,color:#111
```

## 3. Deployment

One Docker Compose file, three containers, one public address. Only `web` can be reached from outside.
See `docker-compose.yml`, `frontend/nginx.conf`, `database/start.sh`.

```mermaid
flowchart TB
  browser["Browser"]
  city["Byte City"]
  openai["OpenAI API"]

  subgraph server["Our server"]
    proxy["Coolify's proxy<br/>HTTPS, certificate"]
    subgraph stack["Private network of the stack"]
      web["<b>web</b>: nginx<br/>serves the React files<br/>passes /events, /api, /health"]
      api["<b>api</b>: FastAPI, Uvicorn<br/>one process"]
      db[("<b>db</b>: PostgreSQL 16")]
    end
    v1[/"volume db-data"/]
    v2[/"volume secrets<br/>made on the first start"/]
  end

  browser -- HTTPS --> proxy
  city -- "POST /events" --> proxy
  proxy --> web --> api
  api --> db --- v1
  db -- "writes password and<br/>privacy secret once" --- v2
  v2 -- "read only" --- api
  api -- "HTTPS, at most 9 requests<br/>a second for each run" --> city
  api --> openai
```

## 4. Components of the backend

Arrows mean "uses". `core` uses nothing: no database, no network, no model. That is why every decision can be tested.

```mermaid
flowchart TB
  api["<b>api/</b> the doors<br/>events.py: check key, store, 200<br/>auth.py, portal.py, admin.py"]
  runtime["<b>runtime/</b> keeps things going<br/>engine.py: loops for events, cases, outbox, timers, inbox<br/>outbox.py: send once, find out, adopt<br/>inbox.py, handlers.py, results.py, runs.py"]
  graphs["<b>graphs/</b> LangGraph<br/>intake.py: one message<br/>case.py and nodes/: one wake-up of a case"]
  core["<b>core/</b> pure decisions<br/>routing.py, trace.py, signals.py,<br/>rules.py, gate.py"]:::pure
  library["<b>library/</b><br/>bank documents<br/>to rule rows"]
  llm["<b>llm/</b><br/>one door to the model,<br/>schemas, prompts, prices"]
  city["<b>city/</b><br/>client, clock,<br/>rate limit"]
  store["<b>store/</b><br/>tables, timeline,<br/>view of each bank"]

  api --> runtime
  api --> store
  runtime --> graphs
  runtime --> city
  runtime --> store
  graphs --> core
  graphs --> library
  graphs --> llm
  graphs --> city
  graphs --> store
  library --> llm
  classDef pure fill:#dff3e4,stroke:#2b8a4b,color:#111
```

The case graph never sends a request to act by itself. It writes a row, and `outbox.py` sends it.

## 5. Sequence: a theft from message to close

The reason is committed before the request is sent. The customer's answer and the freeze run side by side.

```mermaid
sequenceDiagram
  autonumber
  participant C as Byte City
  participant E as /events
  participant D as PostgreSQL
  participant M as Message graph
  participant K as Case graph
  participant L as Model
  participant O as Outbox

  C->>E: MESSAGE "my money is gone"
  E->>D: clean phone numbers, store
  E-->>C: 200
  D->>M: new event
  par
    M->>L: what does it claim?
  and
    M->>C: the caller's accounts and transfers
  end
  M->>D: open a case, or join one
  D->>K: wake-up 1
  K->>C: follow the transfers from account to account
  K->>D: plan: watch accounts, ask how it happened
  K->>L: signals and records: was it a theft?
  L-->>K: verdict with evidence ids
  Note over K: the gate picks the rule and the amount
  K->>D: reasons, decision and planned freeze
  D->>O: planned rows
  O->>C: look at the account again, then REQUEST_FREEZE
  C-->>O: 202, action id, ready at
  C->>E: ACTION_RESULT accepted
  D->>K: wake-up 2: trace again
  alt the freeze is temporary
    K->>D: plan: ask for proof, then confirm, or renew in time
  else the freeze is permanent
    K->>D: case is secured, stays open and keeps watching
  end
  Note over K: the last city minutes
  K->>D: trace again, outcome from the amounts
  O->>C: CLOSE with a message and a report
```

## 6. Activity: the message graph

The model says what the message *wants*. Code decides what it *is*. See `graphs/intake.py` and `core/routing.py`.

```mermaid
flowchart TB
  start((" ")) --> save["Save the message"]
  save --> u["Model: what does it say?"]
  save --> p["City: named transfers,<br/>own accounts, freezes"]
  u & p --> q1{"Wants frozen money back,<br/>or cannot use own money?"}
  q1 -- "yes, and an account of<br/>the caller is frozen" --> unf["Unfreeze case"]
  q1 -- "yes, but it is somebody<br/>else's account" --> no["Refuse. Say nothing<br/>about that account"]
  q1 -- no --> q2{"Reports a loss?"}
  q2 -- no --> ans["Answer from notices first,<br/>then documents. No case"]
  q2 -- yes --> q3{"Did the money leave<br/>the caller's own account?"}
  q3 -- yes --> find["Find the payment: id,<br/>amount, time, recipient"]
  q3 -- no --> other["Records alone decide.<br/>Caller hears: received"]
  find --> q4{"Same transfer already<br/>in a case?"}
  other --> q4
  q4 -- yes --> join["Join it, or stand aside<br/>as a linked duplicate"]
  q4 -- no --> open["Theft case"]
  unf & no & ans & join & open --> stop(((" ")))
```

## 7. Activity: one wake-up of a case

A case wakes up when something happened: a message, an answer, money that moved, a timer, a rule change. One run goes
from start to end and never waits for the city. After each box the state is saved. See `graphs/case.py`.

```mermaid
flowchart TB
  w(["Something happened"]) --> load
  load["<b>load</b><br/>all we know, from the tables"] --> gather
  gather["<b>gather</b><br/>follow the money from nothing"] --> signals
  signals["<b>signals</b><br/>age, habits, speed,<br/>SIM change, earlier dealings"] --> prepare
  prepare["<b>prepare</b><br/>watch and ask now,<br/>before the model thinks"] --> assess
  assess["<b>assess</b><br/>model: theft? which accounts?"] --> more{"Something<br/>worth a look?"}
  more -- "yes, at most twice" --> gather
  more -- no --> gate
  gate["<b>gate</b><br/>table in code: what may we do?"] --> explain
  explain["<b>explain</b><br/>reasons into the timeline"] --> dispatch
  dispatch["<b>dispatch</b><br/>plan requests in the outbox"] --> close
  close["<b>close</b><br/>if it is time"] --> record
  record["<b>record</b><br/>save verdict, amounts, links"] --> e(["Sleep until something happens"])
  classDef model fill:#fff3d6,stroke:#c08a00,color:#111
  class assess model
```

The yellow box is the only one that decides with the model. `close` also uses it, for wording only.

## 8. Activity: the gate

For each account that the stolen money reached. No path leads from a doubt to a permanent freeze.
See `core/gate.py`. `tests/test_gate.py` walks through every combination.

```mermaid
flowchart TB
  a(["Verdict on the case<br/>and on this account"]) --> c{"How sure?"}
  c -- "not stolen, or an<br/>honest recipient" --> i{"Our freeze here?"}
  i -- yes --> rel["RELEASE it"]:::free
  i -- no --> leave["LEAVE alone"]:::free
  c -- "too little" --> ask1["ASK and watch"]:::soft
  c -- "signs of theft,<br/>not sure" --> t{"A rule for a temporary<br/>freeze is met?"}
  t -- yes --> ft["FREEZE for a while"]:::act
  t -- no --> ask2["ASK for what is missing,<br/>or for approval"]:::soft
  c -- "sure: theft, and this account<br/>holds the money" --> r{"A freeze rule<br/>is fully met?"}
  r -- yes --> f["FREEZE the stolen part"]:::act
  r -- "only the approval<br/>is missing" --> esc["ESCALATE"]:::soft
  r -- "proof is missing" --> ask3["ASK, at once<br/>and in parallel"]:::soft
  ft & f --> k{"Is the freeze<br/>permanent?"}
  k -- yes --> wait["WAIT and watch"]:::act
  k -- "no, but sure and the<br/>proof is here" --> conf["CONFIRM"]:::act
  k -- "no, and it ends soon" --> ren["RENEW"]:::act
  classDef act fill:#dff3e4,stroke:#2b8a4b,color:#111
  classDef soft fill:#fff3d6,stroke:#c08a00,color:#111
  classDef free fill:#e8eefc,stroke:#4466bb,color:#111
```

## 9. Example: following the money

Invented numbers. 85,000 Tk is stolen and mixed with M's own money. We assume that stolen money leaves first, so A
gets 60,000 stolen Taka and B only the 25,000 that are left. The other 35,000 that reached B are not touched.

```mermaid
flowchart LR
  V["<b>V</b><br/>victim"] -- "85,000<br/>stolen" --> M["<b>M</b><br/>keeps 0"]
  M -- "60,000<br/>all stolen" --> A["<b>A</b><br/>holds 50,000<br/>freeze 50,000"]:::frozen
  M -- "60,000<br/>25,000 of it stolen" --> B["<b>B</b><br/>holds 25,000<br/>freeze 25,000"]:::frozen
  A -- "10,000" --> X["cash<br/>10,000 lost"]:::lost
  classDef frozen fill:#dff3e4,stroke:#2b8a4b,color:#111
  classDef lost fill:#fbe0e0,stroke:#b33,color:#111
```

Recovered 75,000 of 85,000: the case closes as `PARTIAL`. See `core/trace.py`.

## 10. Sequence: the bank does not answer

A timeout can mean "it worked". Sending it again blindly could freeze twice, giving up could lose the money. So we ask.
See `runtime/outbox.py`, `_settle`.

```mermaid
sequenceDiagram
  autonumber
  participant O as Outbox
  participant D as PostgreSQL
  participant C as Byte City

  O->>D: status SENDING (committed first)
  O->>C: REQUEST_FREEZE with our key
  C--xO: 504 BANK_TIMEOUT
  O->>D: status UNCERTAIN, failure noted for the admin
  O->>C: any action in this case that we do not know?
  C-->>O: none
  O->>C: LIST_REQUESTS
  C-->>O: the bank's own list
  alt our request is listed with a result
    O->>D: take that result. "It had worked"
  else it is listed as PENDING
    O->>C: ask for the list again when the result is due
  else it is not listed
    O->>C: the same request with the same key
    O->>D: "It had not worked, so it was sent again"
  end
```

## 11. Sequence: the service dies and comes back

Nothing important lives in memory. See `runtime/engine.py`, `start`.

```mermaid
sequenceDiagram
  autonumber
  participant C as Byte City
  participant A as api
  participant D as PostgreSQL

  Note over A: killed in the middle of a run
  C--xA: events are lost
  Note over A: started again
  A->>D: load rules, runs, clocks, timers
  A->>D: every SENDING row becomes UNCERTAIN
  A->>C: inbox: all events after the last one without a gap
  C-->>A: the missed events
  A->>D: store each once, same path as /events
  A->>D: cases with an unfinished wake-up?
  D-->>A: checkpoint of the last finished box
  Note over A: go on from there, finished boxes are not repeated
  A->>C: for each UNCERTAIN row: did you get it? (diagram 10)
  A->>D: overdue timers wake their cases
```

## 12. Sequence: a bank changes its rule in the middle

A permanent freeze can come under review again. That is one reason why secured cases stay open until the last minutes.

```mermaid
sequenceDiagram
  autonumber
  participant C as Byte City
  participant R as Rule library
  participant L as Model
  participant D as PostgreSQL
  participant K as Case graph

  C->>D: RULE_CHANGE: old document, new document, freezes under review
  D->>R: withdraw the old rule, for this run only
  R->>L: new document: which rules are in it?
  L-->>R: rows, each with its sentence
  R->>R: is the sentence really in the document?
  R->>D: rows for this run, freezes UNDER_REVIEW
  D->>K: wake every open case at this bank
  K->>K: gate with the new rule
  alt the new proof is already here
    K->>C: CONFIRM_FREEZE with the new document
  else something is missing
    K->>C: ask for it, then confirm
  end
```

## 13. State: a case

```mermaid
stateDiagram-v2
  [*] --> OPEN: a message opens it
  OPEN --> SECURED: all reachable stolen money is frozen for good
  SECURED --> OPEN: money moves, a rule changes, a freeze ends
  OPEN --> CLOSED: nothing left to do, or the last city minutes
  SECURED --> CLOSED: the last city minutes
  CLOSED --> [*]

  note right of CLOSED
    Outcome from the amounts, in code:
    RECOVERED, PARTIAL, LOST, REJECTED,
    DUPLICATE, RELEASED, RELEASE_REFUSED
  end note
```

## 14. State: a freeze

The bank decides between temporary and permanent. We can only choose which document we cite.

```mermaid
stateDiagram-v2
  state "ACTIVE, temporary" as T
  state "ACTIVE, permanent" as P
  state "UNDER_REVIEW" as U
  [*] --> T: accepted under a rule for a temporary freeze
  [*] --> P: accepted under a rule for a permanent freeze
  T --> T: renewed, its time starts again
  T --> P: confirmed with proof
  T --> LAPSED: time is over
  P --> U: the bank changes its rule
  T --> U: the bank changes its rule
  U --> P: confirmed under the new rule
  T --> RELEASED: the money is honest
  P --> RELEASED: the money is honest
  LAPSED --> [*]
  RELEASED --> [*]
```

## 15. State: a row in the outbox

One row for each thing we ask the city to do. `SENDING` is committed before the call. So after a crash we know which
requests *may* have arrived.

```mermaid
stateDiagram-v2
  [*] --> PLANNED: saved together with the reason
  PLANNED --> SENDING: committed just before the call
  SENDING --> SENT: 202, we have an action id
  SENDING --> PLANNED: 503, it did not happen
  SENDING --> UNCERTAIN: 504, no answer, or we died
  UNCERTAIN --> SENT: found at the city
  UNCERTAIN --> DONE: the bank lists the result
  UNCERTAIN --> SENDING: not found, same key again
  SENT --> DONE: accepted
  SENT --> REFUSED: the bank said no, with a reason
  PLANNED --> FAILED: it could not finish before the run ends
  DONE --> [*]
  REFUSED --> [*]
  FAILED --> [*]
```

After a 503 a *freeze* is not simply repeated: the row ends, and the case looks where the money is before it plans a new one.

## 16. Classes: the decision

These types hold everything between "here are the records" and "send this request". All of them are plain data.

```mermaid
classDiagram
  direction LR
  class Transfer {
    ref
    at
    amount
    source
    target
  }
  class Trace {
    total
    held : account to amount
    lost
    returned
    unseen
  }
  class Edge {
    amount
    stolen
  }
  class Signal {
    name
    value
    evidence
    points_to
  }
  class Assessment {
    case_verdict
    signs_of_theft
    reasons with evidence ids
    unknowns
  }
  class AccountView {
    account_id
    involvement
    strongest_innocent_explanation
  }
  class Certainty {
    <<enumeration>>
    SURE
    SIGNS
    DOUBT
    INNOCENT
  }
  class Rule {
    doc_id
    bank
    purpose
    amount_min, amount_max
    effect
    requires
    quote
  }
  class Proof {
    trace
    account_checked
    statements
    police_reports
    approval
  }
  class Fit {
    missing
    evidence
    met()
  }
  class OwnFreeze {
    kind
    status
    ends_soon
  }
  class Decision {
    act
    row
    why
    missing
    rejected
  }
  Trace "1" o-- "*" Edge
  Transfer ..> Trace : trace()
  Trace ..> Signal
  Signal ..> Assessment : the model reads
  Assessment "1" *-- "*" AccountView
  Assessment ..> Certainty : certainty()
  Rule ..> Fit : fit()
  Proof ..> Fit
  Certainty ..> Decision : decide()
  Fit ..> Decision
  OwnFreeze ..> Decision
```

## 17. Entities: the database

The tables are the truth; the graphs only keep scratch space for one wake-up. Everything about a run hangs on `run_uid`.
See `store/schema.sql`. Small tables are left out: `run_banks`, `run_documents`, `lookups`, `transfers`, `watches`,
`timers`, `sessions`, `failures`, `documents`.

**The work on a case**

```mermaid
erDiagram
  RUNS ||--o{ EVENTS : "receives"
  RUNS ||--o{ CASES : "has"
  CASES ||--o{ OUTBOX : "asks the city"
  CASES ||--o{ CASE_STEPS : "is explained by"
  CASES |o--o{ FREEZES : "holds"

  RUNS {
    text run_uid PK "connection, run id, generation"
    text status "JOINING, RUNNING, ENDED"
    timestamptz ends_at
  }
  EVENTS {
    text run_uid PK
    int n PK
    jsonb payload "already cleaned"
    text payload_hash
    text status
  }
  CASES {
    text case_uid PK
    text kind "THEFT, UNFREEZE"
    text status
    text_array disputed "the stolen transfers"
    jsonb verdict
    jsonb trace
    text outcome
  }
  OUTBOX {
    bigint id PK
    text type
    text idem_key UK "what the action is for"
    text status
    text action_id
    jsonb result
  }
  FREEZES {
    text freeze_id PK
    text account_id
    bigint amount
    text kind
    text status
    text basis "the document"
  }
  CASE_STEPS {
    bigint id PK
    text type
    text reason
    text_array documents
    text_array evidence
    text_array unknowns
  }
```

**Around it: what people said, who may look, what it cost**

```mermaid
erDiagram
  CASES ||--o{ MESSAGES : "joins"
  CASES ||--o{ EVIDENCE : "collects"
  CASES ||--o{ LLM_CALLS : "costs"
  CASES ||--o{ CASE_LINKS : "meets others at an account"
  CASES ||--o{ CASE_BANKS : "concerns"
  BANKS ||--o{ CASE_BANKS : "may see"
  BANKS ||--o{ USERS : "employs"
  BANKS ||--o{ NOTICES : "publishes"
  BANKS ||--o{ CORRECTIONS : "learns from"
```

## 18. What each bank sees

One theft that crosses two banks. The cut is made on the server, in `store/bank_view.py`. The browser never gets the rest.

```mermaid
flowchart LR
  raw[("The full case")] --> view{{"bank_view.case(bank, case)"}}
  view --> own["<b>The customer's bank</b><br/>the customer's words and files<br/>its own accounts in full<br/>what the model wrote<br/>other banks: masked number,<br/>amount, time, status"]
  view --> recv["<b>The bank that received the money</b><br/>its own accounts and freezes in full<br/>reasons about its own accounts<br/>not the customer's name, words or files<br/>other banks: masked number,<br/>amount, time, status"]
  view --> none["<b>A bank that is not involved</b><br/>404: for it, the case does not exist"]
  view --> susp["<b>A suspended bank</b><br/>403 everywhere, at once.<br/>Its cases are still worked on"]
```
