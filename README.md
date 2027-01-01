# Golden Hour

A fraud-response service for the five banks of Byte City. A customer writes "my money is gone"; the service finds the
transfer, follows the money from bank to bank, decides whether it was a theft, asks the right bank to freeze it under
the right rule, and tells the customer and the bank what it did and why. No person has to click anything.

Built in one day at the onsite hackathon. All code in this repository is new.

## Run it

You need Docker with Compose, a Byte City Test Runner, and an OpenAI API key.

```bash
git clone https://github.com/naeemsadik/MoneyTrail.git && cd MoneyTrail
cp .env.example .env        # fill in the keys and the logins you want; the database makes its own password
docker compose up -d --build
```

Open <http://localhost:8080>. In the Test Runner's dashboard, register `http://host.docker.internal:8080/events` as
your backend's address and start a problem.

| What | How |
|---|---|
| Stop, start again | `docker compose stop`, `docker compose start` |
| Restart only the backend | `docker compose restart api` (nothing is lost: see [Recovery](#recovery)) |
| Logs | `docker compose logs -f api` |
| Tests | `docker compose exec api python -m pytest -q tests` (about five minutes, no keys needed) |
| Read the bank documents again | `docker compose exec api python -m scripts.compile_library --again` |

On the server, Coolify runs the same `docker-compose.yml` without the local override file. Its domain points to the
`web` service on port 80. [docs/DEPLOY.md](docs/DEPLOY.md) has every step. To stop or restart the backend there: open the resource in Coolify and use **Stop** or
**Restart**, or run `docker restart <name of the api container>` on the server.

**Logins.** The admin and the first officers of BCB and NEON are made from `.env`. Every other officer signs up and waits
for the admin. If an address or a password is empty, that login does not exist.

## How it works

```mermaid
flowchart LR
  city["Byte City<br/>(Test Runner or Evaluator)"]
  people["Bank officers, admin"]

  subgraph web["web: nginx"]
    spa["React portal"]
  end
  subgraph api["api: FastAPI, one process"]
    events["/events<br/>store, answer 200"]
    intake["Message graph<br/>understand, route"]
    tick["Case graph<br/>trace, judge, gate, explain, act"]
    outbox["Outbox<br/>send once, find out, adopt"]
    timers["Timers"]
    views["Portal and admin API<br/>one view for each bank"]
  end
  db[("PostgreSQL<br/>events, cases, steps, outbox,<br/>freezes, rules, checkpoints")]
  llm["OpenAI"]

  city -- "events" --> web --> events --> db
  people --> spa --> views --> db
  db --> intake --> db
  db --> tick --> db
  timers --> tick
  intake -. "what does it say?" .-> llm
  tick -. "was it a theft?" .-> llm
  db --> outbox -- "ask, watch, freeze,<br/>confirm, release, close" --> city
  tick -- "look up accounts<br/>and transfers" --> city
```

1. **An event arrives.** It is cleaned of phone numbers and codes, stored, and answered with 200. All work comes after that.
2. **A message is understood** by the model and routed by code: a theft, a request to free frozen money, or a question. A
   question gets an answer from the bank's notices and documents. The rest becomes a case, or joins one.
3. **A case wakes up** whenever something happens. Code follows the money and works out signals, the model judges, and a
   table in code (`core/gate.py`) decides what that allows at each bank.
4. **Every action goes through the outbox**, so that a crash or a silent bank never leads to a second freeze.
5. **Each step is written down** with its reason, evidence and document. The portal shows exactly those rows.

Read more:

| Document | What is in it |
|---|---|
| [docs/diagrams.md](docs/diagrams.md) | 18 diagrams: context, deployment, components, sequences, states, classes, database |
| [docs/reasoning.md](docs/reasoning.md) | Every decision, the alternatives, and what would have happened with them. What fails, and what we would improve |
| [docs/DESIGN.md](docs/DESIGN.md) | The same reasons on one page |
| [docs/RULES_TABLE.md](docs/RULES_TABLE.md) | The banks' rules as the service uses them, each with its sentence |
| [docs/API_FINDINGS.md](docs/API_FINDINGS.md) | What we found out about the city's API |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Smaller choices |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Deploying on Coolify, and testing what is deployed |

```
backend/app/
  api/       events, sign-in, bank portal, admin panel
  city/      client, clock, rate limit
  core/      pure logic without network or database: trace, rules, signals, routing, gate
  graphs/    the two LangGraph graphs and their nodes
  library/   bank documents to rule rows (rules.json)
  llm/       one door to the model, schemas, prompts, prices
  runtime/   engine, event handlers, outbox, results
  store/     schema, records, the view of each bank
frontend/src/  React pages and the money map
```

### Recovery

Kill the `api` container in the middle of a run and start it again. It then

- asks the city for every event it missed,
- continues the graph runs that were not finished,
- and checks each request that was being sent: did the bank get it? Only if not, it goes out again.

## Models and cost

| Use | Model | Setting |
|---|---|---|
| Understanding a message, answering a question | `gpt-5.4-mini` | `LLM_FAST` |
| Judging a case, reading scans, closing texts, reading bank documents | `gpt-5.4-mini` | `LLM_STRONG` |

Every call is one row in `llm_calls` with its tokens, time and price. The cost of a case is the sum of its rows, and the
admin panel shows it for each case, run and purpose. Prices are in `llm/cost.py`; a model without one shows "price
missing". If the model is down, nothing new is frozen on a guess, known facts are still followed, and cases are closed
with plain texts made by code.

## The optional tasks, and how to check them

| Task | Where | How to check |
|---|---|---|
| No private data in logs | Admin panel, page "Private logs"; `app/privacy.py`, `app/store/private_check.py`, `scripts/check_private_logs.sh` | After a run, sign in as admin and open "Private logs". It searches the service's own log, every table and the saved graph states, and shows only counts. On the server, `bash scripts/check_private_logs.sh` also covers the logs of the web server and the database: it searches all container logs, the database and the saved graph states for phone numbers, one-time codes, bank tokens, and our own keys and passwords. It first proves that it can find each of them, and then should find 0 |
| Linked cases | Case list, filter "Linked"; case page, card "Linked cases" | Play a problem in which two thefts reach one account, or its owner asks for the money back. Both cases name each other |
| Money map | Case page | Open any theft case. Accounts are grouped by bank, with amounts, times and what was frozen |
| Officer corrections | Page "Corrections", card "Correct this case" on the case page, "Mark as wrong" on a verdict or decision | Open "Corrections", choose a finished case, press "Correct" and say why. The next similar case at that bank lists the correction it used |

## Built with

**Software:** Python 3.12, FastAPI, Uvicorn, Pydantic, httpx, psycopg 3, LangGraph with its PostgreSQL checkpointer,
LangChain OpenAI, PyMuPDF, argon2-cffi, PostgreSQL 16; React, React Router, Vite, TypeScript, Tailwind CSS; nginx, Docker,
Coolify. Thanks to the people who make them.

**AI tools:** Claude Code wrote most of the code under our direction. OpenAI models run inside the service.
