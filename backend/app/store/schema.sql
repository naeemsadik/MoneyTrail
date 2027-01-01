-- These tables are the truth. Graph state is only scratch space for one tick.
-- Everything about a run is keyed by run_uid, because R-1 comes back after a container restart.

CREATE TABLE IF NOT EXISTS runs (
    run_uid            text PRIMARY KEY,
    connection         text NOT NULL,
    run_id             text NOT NULL,
    generation         int  NOT NULL,
    status             text NOT NULL DEFAULT 'JOINING',      -- JOINING, RUNNING, ENDED
    starts_at          timestamptz,
    ends_at            timestamptz,
    seconds_per_minute double precision,
    clock_city         timestamptz,                          -- the clock's last anchor: city time ...
    clock_real         timestamptz,                          -- ... and the real moment it belongs to
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (connection, run_id, generation)
);

CREATE TABLE IF NOT EXISTS run_banks (
    run_uid      text NOT NULL REFERENCES runs,
    bank         text NOT NULL,
    token        text,                                       -- removed once the bank is connected
    connected_at timestamptz,
    PRIMARY KEY (run_uid, bank)
);

CREATE TABLE IF NOT EXISTS events (
    run_uid      text NOT NULL REFERENCES runs,
    n            int  NOT NULL,
    kind         text NOT NULL,
    city_at      timestamptz,
    payload      jsonb NOT NULL,                             -- already redacted
    payload_hash text NOT NULL,
    status       text NOT NULL DEFAULT 'NEW',                -- NEW, DONE, FAILED
    attempts     int  NOT NULL DEFAULT 0,
    next_try_at  timestamptz NOT NULL DEFAULT now(),
    error        text,
    received_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_uid, n)
);
CREATE INDEX IF NOT EXISTS events_open ON events (run_uid, n) WHERE status = 'NEW';

CREATE TABLE IF NOT EXISTS cases (
    case_uid          text PRIMARY KEY,
    run_uid           text NOT NULL REFERENCES runs,
    city_case_id      text,                                  -- K-1, once the city has opened it
    kind              text NOT NULL,                         -- THEFT, UNFREEZE
    status            text NOT NULL DEFAULT 'OPEN',          -- OPEN, SECURED, CLOSED
    bank              text NOT NULL,                         -- the bank the first caller wrote to
    customer_id       text NOT NULL,
    subject_account   text,                                  -- victim's account, or the frozen account
    disputed          text[] NOT NULL DEFAULT '{}',          -- the stolen transfers
    language          text NOT NULL DEFAULT 'english',
    verdict           jsonb,
    signals           jsonb,
    trace             jsonb,
    summary           jsonb NOT NULL DEFAULT '{}',
    facts_hash        text,
    outcome           text,
    message_to_caller text,
    report_to_bank    text,
    dirty             boolean NOT NULL DEFAULT true,
    tick_no           int NOT NULL DEFAULT 0,
    tick_thread       text,                                  -- set while a tick is unfinished
    failures          int NOT NULL DEFAULT 0,
    next_try_at       timestamptz NOT NULL DEFAULT now(),
    opened_at         timestamptz,                           -- city time
    closed_at         timestamptz,                           -- city time
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_uid, city_case_id)
);
CREATE INDEX IF NOT EXISTS cases_open ON cases (run_uid) WHERE status <> 'CLOSED';

CREATE TABLE IF NOT EXISTS case_banks (                      -- which banks a case concerns
    case_uid text NOT NULL REFERENCES cases,
    bank     text NOT NULL,
    PRIMARY KEY (case_uid, bank)
);

CREATE TABLE IF NOT EXISTS case_links (                      -- cases that meet at one account
    run_uid    text NOT NULL,
    case_a     text NOT NULL REFERENCES cases,
    case_b     text NOT NULL REFERENCES cases,
    account_id text NOT NULL,                                -- empty: both are about the same theft
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_a, case_b, account_id),
    CHECK (case_a < case_b)
);

CREATE TABLE IF NOT EXISTS messages (
    run_uid       text NOT NULL REFERENCES runs,
    message_id    text NOT NULL,
    case_uid      text REFERENCES cases,
    in_city_case  boolean NOT NULL DEFAULT false,            -- the city knows it belongs to the case
    bank          text NOT NULL,
    customer_id   text NOT NULL,
    customer_name text NOT NULL,
    accounts      text[] NOT NULL,
    text          text NOT NULL,
    transfer_ref  text,
    attachments   jsonb NOT NULL DEFAULT '[]',
    understanding jsonb,
    reply         text,
    replied_at    timestamptz,
    city_at       timestamptz NOT NULL,
    PRIMARY KEY (run_uid, message_id)
);

CREATE TABLE IF NOT EXISTS evidence (                        -- what people sent, and approvals
    run_uid     text NOT NULL REFERENCES runs,
    evidence_id text NOT NULL,                               -- ST-, F-, AP-
    case_uid    text REFERENCES cases,
    kind        text NOT NULL,                               -- STATEMENT, FILE, APPROVAL
    info        text,                                        -- what we had asked for
    message_id  text,                                        -- who sent it
    account_id  text,                                        -- for an approval: the account
    amount      bigint,
    text        text,                                        -- a statement, or what a file says
    url         text,
    read_at     timestamptz,                                 -- a file: when we read it
    city_at     timestamptz NOT NULL,
    PRIMARY KEY (run_uid, evidence_id)
);

CREATE TABLE IF NOT EXISTS lookups (                         -- accounts we looked up in this run
    run_uid    text NOT NULL REFERENCES runs,
    account_id text NOT NULL,
    data       jsonb NOT NULL,
    city_at    timestamptz NOT NULL,
    PRIMARY KEY (run_uid, account_id)
);

CREATE TABLE IF NOT EXISTS transfers (                       -- every transfer a case relies on
    run_uid      text NOT NULL REFERENCES runs,
    ref          text NOT NULL,
    at           timestamptz NOT NULL,
    amount       bigint NOT NULL,
    from_account text,                                       -- null: the other side is not visible
    from_bank    text NOT NULL,
    to_account   text,
    to_bank      text NOT NULL,
    memo         text,
    PRIMARY KEY (run_uid, ref)
);

CREATE TABLE IF NOT EXISTS freezes (
    run_uid    text NOT NULL REFERENCES runs,
    freeze_id  text NOT NULL,
    case_uid   text REFERENCES cases,                        -- null: from an earlier shift
    account_id text NOT NULL,
    bank       text NOT NULL,
    amount     bigint NOT NULL,
    kind       text NOT NULL,                                -- TEMPORARY, PERMANENT
    status     text NOT NULL,                                -- as the city names them
    basis      text,
    active_at  timestamptz,                                  -- city time: from here on the money cannot leave
    lapses_at  timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_uid, freeze_id)
);
ALTER TABLE freezes ADD COLUMN IF NOT EXISTS active_at timestamptz;
ALTER TABLE freezes ADD COLUMN IF NOT EXISTS extended_at timestamptz;  -- a renewal starts the time again
ALTER TABLE freezes ADD COLUMN IF NOT EXISTS ended_at timestamptz;     -- lapsed or released: the money can leave

CREATE TABLE IF NOT EXISTS outbox (                          -- one row before every acting call
    id          bigserial PRIMARY KEY,
    run_uid     text NOT NULL REFERENCES runs,
    case_uid    text NOT NULL REFERENCES cases,
    type        text NOT NULL,
    target      text NOT NULL,                               -- account, freeze or info
    purpose     text NOT NULL,
    body        jsonb NOT NULL,
    idem_key    text NOT NULL UNIQUE,
    status      text NOT NULL DEFAULT 'PLANNED',
        -- PLANNED, SENT, UNCERTAIN, DONE, REFUSED (the bank said no), FAILED (could not be sent)
    action_id   text,
    ready_at    timestamptz,
    attempts    int NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    result      jsonb,
    error       text,
    city_at     timestamptz NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_uid, action_id)
);
CREATE INDEX IF NOT EXISTS outbox_open ON outbox (run_uid) WHERE status IN ('PLANNED', 'SENT', 'UNCERTAIN');

CREATE TABLE IF NOT EXISTS watches (
    run_uid    text NOT NULL REFERENCES runs,
    case_uid   text NOT NULL REFERENCES cases,
    account_id text NOT NULL,
    ends_at    timestamptz NOT NULL,
    PRIMARY KEY (case_uid, account_id)
);

CREATE TABLE IF NOT EXISTS timers (                          -- all in city time
    case_uid text NOT NULL REFERENCES cases,
    run_uid  text NOT NULL REFERENCES runs,
    purpose  text NOT NULL,
    due_at   timestamptz NOT NULL,
    PRIMARY KEY (case_uid, purpose)
);

CREATE TABLE IF NOT EXISTS case_steps (                      -- append only
    id         bigserial PRIMARY KEY,
    run_uid    text NOT NULL REFERENCES runs,
    case_uid   text NOT NULL REFERENCES cases,
    city_at    timestamptz NOT NULL,
    real_at    timestamptz NOT NULL DEFAULT now(),
    type       text NOT NULL,
    bank       text,                                         -- the bank whose account it concerns
    account_id text,
    title      text NOT NULL,
    result     text,
    reason     text,
    documents  text[] NOT NULL DEFAULT '{}',
    evidence   text[] NOT NULL DEFAULT '{}',
    unknowns   text[] NOT NULL DEFAULT '{}',
    detail     jsonb NOT NULL DEFAULT '{}',
    outbox_id  bigint
);
CREATE INDEX IF NOT EXISTS case_steps_case ON case_steps (case_uid, id);

CREATE TABLE IF NOT EXISTS llm_calls (
    id            bigserial PRIMARY KEY,
    run_uid       text,
    case_uid      text,
    message_id    text,                                      -- set before a case exists
    purpose       text NOT NULL,
    model         text NOT NULL,
    input_tokens  int NOT NULL DEFAULT 0,
    cached_tokens int NOT NULL DEFAULT 0,
    output_tokens int NOT NULL DEFAULT 0,
    cost_usd      numeric(12, 6),                            -- null: we have no price for the model
    ms            int NOT NULL,
    ok            boolean NOT NULL,
    error         text,
    at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS failures (
    id       bigserial PRIMARY KEY,
    run_uid  text,
    case_uid text,
    source   text NOT NULL,
    code     text NOT NULL,
    message  text NOT NULL,
    settled  text,                                           -- how it ended, once we know
    at       timestamptz NOT NULL DEFAULT now(),
    settled_at timestamptz
);

CREATE TABLE IF NOT EXISTS documents (                       -- the library: the same in every run
    doc_id    text PRIMARY KEY,
    issuer    text NOT NULL,
    title     text NOT NULL,
    issued    date,
    effective date,
    replaces  text,
    format    text NOT NULL,
    body      text NOT NULL
);

CREATE TABLE IF NOT EXISTS run_documents (                   -- rule changes: one run only
    run_uid      text NOT NULL REFERENCES runs,
    doc_id       text NOT NULL,
    withdrawn_at timestamptz,
    doc          jsonb,                                      -- a new document
    rules        jsonb,                                      -- its compiled rule rows
    PRIMARY KEY (run_uid, doc_id)
);

CREATE TABLE IF NOT EXISTS banks (
    bank       text PRIMARY KEY,
    name       text NOT NULL,
    status     text NOT NULL DEFAULT 'NONE',                 -- NONE, PENDING, APPROVED, SUSPENDED
    changed_at timestamptz
);

CREATE TABLE IF NOT EXISTS users (
    id            bigserial PRIMARY KEY,
    email         text NOT NULL UNIQUE,
    name          text NOT NULL,
    role          text NOT NULL,                             -- ADMIN, OFFICER
    bank          text REFERENCES banks,
    status        text NOT NULL,                             -- PENDING, APPROVED
    password_hash text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash text PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES users,
    expires_at timestamptz NOT NULL
);

-- Notices answer questions. They live apart from rules, so the gate cannot even receive one.
CREATE TABLE IF NOT EXISTS notices (
    id         bigserial PRIMARY KEY,
    bank       text NOT NULL REFERENCES banks,
    title      text NOT NULL,
    body       text NOT NULL,
    author     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz
);

CREATE TABLE IF NOT EXISTS corrections (                     -- across runs, for one bank
    id         bigserial PRIMARY KEY,
    bank       text NOT NULL REFERENCES banks,
    case_uid   text NOT NULL REFERENCES cases,
    step_id    bigint REFERENCES case_steps,
    case_kind  text NOT NULL,
    signals    jsonb NOT NULL,
    text       text NOT NULL,
    author     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO banks (bank, name) VALUES
    ('BCB', 'Byte City Bank'), ('DOEL', 'Doel Wallet'), ('NEON', 'Neon Bank'),
    ('OHB', 'Old Harbour Bank'), ('SKY', 'Skyline Bank')
ON CONFLICT DO NOTHING;
