# Small decisions

Short notes on choices that were not in the plan, in the order we made them.

- **psycopg 3, plain SQL.** The LangGraph checkpointer needs psycopg anyway, and plain SQL is easy to explain.
- **`SENDING` status in the outbox.** It is committed just before the call. After a crash, `PLANNED` means "never sent"
  and `SENDING` means "maybe sent", so only the second needs checking.
- **The Test Runner and Evaluator keys are separate variables** in `.env`. The compose file builds `CITY_CONNECTIONS`
  from them, and an entry without a url or key is switched off.
- **A replaced document stays replaced** even if its successor is withdrawn tonight. Otherwise a rule change could bring a
  rule from years ago back to life.
- **File urls: only the path is used.** Our key can never be sent to another host.
- **Sign-ups are approved one by one.** If approving a bank also let in later sign-ups, a stranger could join an approved bank.
- **A freeze from one of our own theft cases is judged by that case**, which hears what the account's owner says. Only freezes
  from an earlier shift are judged in the unfreeze case. So two cases never fight over one freeze.
- **The one-time code is not used for callers who are logged in.** The login already proves who they are, and a code proves less.
- **LLM text is private to the caller's bank.** Other banks see only sentences that our code wrote, with masked account ids.
