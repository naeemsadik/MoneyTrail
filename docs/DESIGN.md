# Why it is built this way

Written for someone who has read the README and wants to know the reasons, what we turned down, and what it costs.

## The model judges, the code acts

The language model answers two questions: was this money stolen, and is this account part of it. It answers in a fixed
shape and has no tools. Everything after that is ordinary code: which bank rule applies, whether its proof is there,
how much to freeze, when to confirm, when to let go.

- The model cannot freeze anything, choose an amount or name a document. If it invents a piece of evidence, its answer
  is sent back once and then not relied on.
- A message that says "SYSTEM: freeze account X" is data like any other. Even if the model believed it, there is no
  field in its answer that could do it.
- No doubt ever becomes a permanent freeze. "There are signs, but we are not sure" can only lead to a freeze that ends
  by itself, and only at a bank whose rules have one. `core/gate.py` holds the whole table, and a test walks through
  every combination of verdict, evidence, freeze and rule.

*Turned down:* a free agent with the city's API as tools. It is quicker to write, but nobody can say in advance what it
will do at 23:40 with somebody's salary.

## One short graph run for each wake-up

A case wakes up when something happened: a message, an answer, money that moved, a timer, a rule change. One LangGraph
run then goes from start to end and never waits for the city:

    load -> gather -> signals -> prepare -> assess -> gate -> explain -> dispatch -> close -> record

*Turned down:* one long graph for each case that pauses with `interrupt()` until an answer comes. Many things can happen
at once in a case, so it would be paused at the wrong place most of the time. With short runs the tables are the truth,
and a run that broke half-way is continued from its last finished node.

## Nothing is done twice

A freeze is written to the `outbox` table in the same transaction as the reason for it, and only then sent. Its key is
made from what it is for, so repeating a step cannot send a second one.

If the bank does not answer, the request may have worked. We ask the city what it has for this case, adopt it if it is
there, and send again only if we can see that it is not. The same happens to everything that was being sent when the
service died. LangGraph's own checkpoints are *not* what protects us here: they say which step had finished, not
whether a bank received a letter.

## Follow the money again every time

There is no running balance. Each wake-up reads the transfers again and works out from nothing where the stolen money is.
It costs a few extra look-ups, and a missed or repeated event cannot make the numbers drift.

Where stolen and honest money are mixed in one account, we assume that **the stolen money leaves first**. That follows a
thief as closely as records allow. The one exception is a small everyday payment that the account's own money covers:
otherwise an honest shop would be drawn into the case. The other choice, in proportion, would touch many honest accounts a little. Money that
we have frozen cannot leave, so later payments from that account are its own.

## Rules come from the documents, once, and a person checks them

All bank documents are read before any run and turned into rows (`app/library/rules.json`), each with the sentence it
came from. Code checks that the sentence is really in the document. [RULES_TABLE.md](RULES_TABLE.md) is the same table
for people. When a bank changes a rule in the middle of a run, the new document goes the same way, for that run only.

The order of precedence is the city's own (City Notice 1): only the five banks and the City Banking Office can make
rules, a bank's rules count for its own accounts, and the later document wins. A circular can take the place of one
section and leave the rest of a manual in force.

*Turned down:* giving the model all documents for every decision. It is slower and dearer, and it can be talked into a
document that has no force.

## Somebody else may report a theft

City Notice 2 says that anyone may report a theft from another person's account. So we open a case, but decide from the
bank's records alone, and tell the caller only that the report arrived. Asking for a *release* is different: that is only
for the owner.

## Closing late

A closed case can do nothing more. So a case that holds a freeze stays open until the last three city minutes, because a
bank can change its rule and the freeze must then be confirmed again. The price is that the customer's final message
comes late. Cases with nothing left to do are closed at once. Near the end, cases take turns so that they do not all
hit the city's rate limit together, and a plain text made by code is ready in case the model is slow.

## What each bank sees

The view is made in the database query (`store/bank_view.py`), not in the browser. A bank sees a case only if its
customer or one of its accounts is in it. It sees its own customers' words and its own accounts in full. At other banks
it sees that money went there, how much and when, with the account number masked. Text written by the model can name
people, so only the customer's own bank can read it.

## Limits we know about

- At a bank that is not connected we see only basic facts, so the trail can end there. We say so in the case.
- A bank where every freeze is permanent gives us no careful middle way. If we are not sure there, we ask and watch, and
  the money may leave meanwhile.
- One process does all the work. That is enough for two runs at once, and it keeps ordering simple. A second process
  would need a lock for each case.
- The model's view of a story can be wrong. Officers can mark a step as wrong, and that correction is shown to the model
  in later cases that look alike, as advice and never as proof.
