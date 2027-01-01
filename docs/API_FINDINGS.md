# What the city really does

Tried by hand against the Test Runner on 1 January 2027, with a small stand-in that listened in place of our service.
Where the documents and the API differ, we believe the API.

| # | Question | Answer | What our code does with it |
|---|---|---|---|
| 1 | Does a refused freeze request use up the one try for that account in that case? | **No.** At BCB a request with a wrong basis was refused, and the corrected request for the same account in the same case was accepted. Only a second request *after an accepted one* came back as `DUPLICATE_REQUEST`. | One corrected retry for each reason. After an accepted freeze, a bank whose rule says "one request per account" is not asked again. |
| 2 | When does an accepted request return `renewed: true`? | **When the same case asks again for the same account while its temporary freeze still holds.** The freeze keeps its id and its time starts again. | The gate has an action of its own for this (`RENEW`). |
| 3 | Can an account at a bank that is not connected be watched? | **Yes.** A watch on a Skyline account was accepted. | We watch everywhere, and look ourselves every two city minutes at Skyline as well. |
| 4 | Which evidence satisfies each bank in practice? | BCB `BC-M04`: a trace, above 100,000 Tk also the approval (`AP-`). DOEL `DW-C11`: a trace (`DW-M02` is refused), and after the rule change `DW-C12`: a trace and a statement. NEON `NB-M03` up to 25,000 Tk: a trace. NEON above that: `NB-C14` with a trace and a statement gives a temporary freeze, and `NB-C14` with the police report confirms it. OHB `OH-M05`: a trace and an account check. SKY `SK-M01`: a trace and a statement. | The needs come from the compiled rules, not from this table. |
| 5 | Can a freeze that is still `STARTING` be confirmed? | **We have not seen that state.** Every freeze that a bank accepted was `ACTIVE` at once. | A freeze counts from the moment the bank accepts it. |

Also seen:

- **A temporary freeze at NEON ended after 20 city minutes**, although `NB-C14` says 30. The API never says when a freeze
  will end. We ask for more time after 40 % of the time we expect, and once we have seen a freeze end early, we expect that time.
- **After a `BANK_TIMEOUT` the city hides the request completely**: no event, no action in the case's file. Only
  `LIST_REQUESTS` shows it, first as `PENDING`, later with its result. So we ask for that list until the request is settled.
- **A rule change sends its freezes back for review**, and `CONFIRM_FREEZE` with the new document makes them permanent again.
- **A freeze at Skyline takes 14 city minutes**, elsewhere 6. `ready_at` is exact.
- **Confirming a freeze that is already permanent is accepted** and changes nothing.
- A freeze that is temporary or under review when the run ends does not count (API description).
