# What the city really does

Tried by hand against the Test Runner on 1 January 2027, with a small stand-in that listened in place of our service.
Where the documents and the API differ, we believe the API.

| # | Question | Answer | What our code does with it |
|---|---|---|---|
| 1 | Does a refused freeze request use up the one try for that account in that case? | **No.** At BCB a request with a wrong basis was refused, and the corrected request for the same account in the same case was accepted. Only a second request *after an accepted one* came back as `DUPLICATE_REQUEST`. | One corrected retry for each reason. After an accepted freeze, a bank whose rule says "one request per account" is not asked again. |
| 2 | When does an accepted request return `renewed: true`? | *Being tested.* | |
| 3 | Can an account at a bank that is not connected be watched? | **Yes.** A watch on a Skyline account was accepted. | We watch everywhere, and look ourselves every two city minutes at Skyline as well. |
| 4 | Which evidence satisfies each bank in practice? | BCB `BC-M04`: a trace. DOEL `DW-C11`: a trace (`DW-M02` is refused). NEON `NB-M03` up to 25,000 Tk: a trace. SKY `SK-M01`: a trace and a statement. *NEON above 25,000 and OHB: being tested.* | The needs come from the compiled rules, not from this table. |
| 5 | Can a freeze that is still `STARTING` be confirmed? | *Being tested.* | |

Also seen:

- **A freeze at Skyline takes 14 city minutes**, elsewhere 6. `ready_at` is exact.
- **Confirming a freeze that is already permanent is accepted** and changes nothing.
- A freeze that is temporary or under review when the run ends does not count (API description).
