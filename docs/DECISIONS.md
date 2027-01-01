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
- **Who may make a rule is decided in code.** The five banks may make rules for themselves, the City Banking Office for
  everybody (notice CN-01). A document from any other sender is shown in the library as "No force" and is never cited.
- **The most recent rule wins, then the narrower one.** A rule for certain hours replaces the all-day rule while it applies.
- **A document can replace only one section of another.** The library keeps what each new document overrides, so the rest of
  the old document stays in use, for example for releases.
- **A theft report from somebody who does not own the account is still looked at.** Notice CN-02 says anyone may report a
  theft. Such a case is decided from the bank's records only, and the reporter is told only that the report was received.
  Asking for an *unfreeze* is different: only the owner of the frozen account may do that.
- **A police report counts only if its amount and transaction match our records.**
- **Approval is asked for as soon as there are signs of theft**, not only when we are sure. Approval takes time and freezes
  nothing by itself. The freeze still needs the full verdict.
- **Once the money is secured, the verdict is asked again only when somebody says something new.** It saves cost and stops
  a case from changing its mind for no reason.
- **The assessment gets the banks' own wording.** What a bank teaches its staff about judging an account comes from the
  documents in the library, not from our prompts.
- **Reasons are saved before actions.** The `explain` node writes the trace, the verdict and the decision to the timeline
  before the first request is sent.
- **The seeded logins follow the environment.** Changing a password in the hosting panel and restarting is enough.
- **A caller may name one stolen payment of several.** We look for the others from the amount or the number the caller told
  us, and only among payments close in time. The model may point to more, but code checks that they left the same account.
- **Small everyday payments are the account's own money**, as long as it has enough of its own. Otherwise the stolen money
  leaves first. Without the exception, an honest shop would end up on the trail for a cup of tea.
- **A relative's report about a theft that the owner has reported too** becomes a linked duplicate. The relative is told
  that the report arrived, and nothing else. The owner gets the full answer in their own case.
- **The last city minutes belong to closing.** No new judgement starts then, because every case
  has to be closed before the run ends.
- **The stack makes its own database password and privacy secret** on the first start (`database/start.sh`) and keeps them
  in a volume that only `db` and `api` can open. Nobody has to invent, copy or paste them, so nobody can lose or leak them.
- **"I cannot withdraw my money" is a request for release** if the writer's own account is frozen. Most people do not know
  that their money is frozen, only that it does not come out.
- **An answer to a question has to quote its source**, and code looks the quote up. Otherwise the customer is told that we
  have no information about it.
- **Nobody hears the balance or the payments of another person's account**, not even a husband or a mother. The words are
  fixed. The owner is asked to write to their bank themselves, because there may be a real theft.
- **Examples of good Banglish go only to those who read Banglish.** With them in every prompt, English questions got
  Banglish answers.
- **An answer looks at the hour, not only at the day.** A helpline that closes at 11 is closed at 11:24.
- **An answer that rests on invented evidence counts as no answer.** It does not replace an earlier verdict.
- **A limit for one request is not a limit for the money.** If a bank takes at most 50,000 Tk in one request and says that
  more requests are allowed, we send several. Only the document's own words allow that: otherwise a large amount could slip
  past a rule that wants an approval.
- **A final no is asked only once.** If a request can no longer finish before the run ends, or the city says that it is
  wrong, the same request is not planned again. Only "the bank is down" is worth another try.
- **The first request opens the case in the city**, and the others of that case wait for it.
- **The admin can search for private data in the portal.** Only counts and table names come back, never the text that was found.
  The search first has to find planted examples. It cannot read the logs of the other containers, and the page says so.
- **Only a bank's own verdicts and decisions can be corrected**, also after the case is closed.
- **Almost nothing moves in the portal.** Buttons answer a press and an opened form fades in. Tables, figures and the money
  map never move, because people read them under pressure.
