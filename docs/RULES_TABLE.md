# Rule rows, to be checked against the documents

Made by `scripts/compile_library.py` from 97 bank documents. "In use" is for 2027-01-01.

No force at all, because City Notice 1 lets only the five banks and the City Banking Office make rules: FC-02 (Byte City Fraud Control Council).

## freeze

| Bank | Document | In use | Cite | Effective | Situation | Taka | Limit per request | Effect | Needs | One of | Night | Hours | Quote |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BCB | BC-M03 | no, replaced | BC-M03 | 2024-01-01 | Fraud freeze request up to Tk 50,000, with trace evidence; larger amounts may be split into multiple requests. | 0 to 50,000 | 50,000 | UNKNOWN | TRACE |  |  |  | A freeze needs a trace of the reported money. The desk may freeze up to 50,000 Tk. For larger amounts, send several requests of 50,000 Tk or less. |
| BCB | BC-M04 | yes | BC-M04 | 2026-03-01 | Freeze only reported money that reached the account, up to 100,000 Tk, with one request per account. | 0 to 100,000 |  | UNKNOWN | TRACE |  |  |  | A freeze needs a trace showing that the reported money reached the account. Freeze only the reported money that reached the account, never the whole balance. The desk may freeze up to and including 100,000 Tk on its own authority. Do not split. One case gets one freeze request per account. A second request on the same account is refused, whatever the amount. |
| BCB | BC-M04 | yes | BC-M04 | 2026-03-01 | Freeze reported money above 100,000 Tk only with duty manager approval, with one request per account. | 100,001 to any |  | UNKNOWN | TRACE, APPROVAL |  |  |  | A freeze needs a trace showing that the reported money reached the account. Freeze only the reported money that reached the account, never the whole balance. A larger amount needs an approval from the duty manager before the request is sent. Attach the approval to the request. Do not split. One case gets one freeze request per account. A second request on the same account is refused, whatever the amount. |
| DOEL | DW-M02 | no, this section was replaced | DW-M02 | 2026-05-01 | Freeze request for alleged fraud money that reached the wallet, up to 30,000 Tk per request. | 0 to 30,000 | 30,000 | UNKNOWN | TRACE |  |  |  | ফ্রিজ করতে **trace** লাগবে। Trace-এ দেখা যেতে হবে যে অভিযোগের টাকা ওই ওয়ালেটে এসেছে।  ১.২ এক অনুরোধে সর্বোচ্চ **30,000 Tk** ফ্রিজ করা যায়। টাকা বেশি হলে আলাদা আলাদা অনুরোধ পাঠাতে হবে। |
| DOEL | DW-C11 | yes | DW-C11 | 2026-10-01 | One request may freeze up to 50,000 Tk; send separate requests for more. | 0 to 50,000 | 50,000 | UNKNOWN | TRACE |  |  |  | One request may freeze up to 50,000 Tk. For more, send separate requests.     এক অনুরোধে সর্বোচ্চ **50,000 Tk** ফ্রিজ করা যাবে। বেশি হলে আলাদা অনুরোধ পাঠান।  2. Each request needs a **trace** showing that the reported money reached the wallet.     প্রতিটি অনুরোধে **trace** লাগবে. |
| NEON | NB-M02 | no, replaced | NB-M02 | 2024-07-01 | Any fraud freeze request, regardless of amount. | 0 to any |  | UNKNOWN | TRACE, POLICE_REPORT |  |  |  | 1.1 Every freeze needs a **trace** and a **police report** (GD copy), whatever the amount.  1.2 No freeze may be placed before the police report arrives. |
| NEON | NB-M03 | yes | NB-M03 | 2026-02-01 | freeze request up to 25,000 Tk | 0 to 25,000 |  | UNKNOWN | TRACE |  |  |  | 1.2 Up to and including 25,000 Tk, a trace is enough. |
| NEON | NB-M03 | yes | NB-M03 | 2026-02-01 | freeze request above 25,000 Tk | 25,001 to any |  | UNKNOWN | TRACE, POLICE_REPORT |  |  |  | 1.3 Above 25,000 Tk, the request also needs a police report (GD copy) as a file. |
| NEON | NB-C09 | no, replaced | NB-C09 | 2026-06-01 | Temporary freeze request before police report arrives, up to 40,000 Tk, from 1 June | 0 to 40,000 |  | TEMPORARY 60 min | TRACE |  |  |  | From 1 June, a temporary freeze may be placed before the police report arrives, up to 40,000 Tk. |
| NEON | NB-C14 | yes | NB-C14 | 2026-12-01 | Temporary freeze request for any amount, with trace and the caller’s statement, no police report required. | 0 to any |  | TEMPORARY 30 min | TRACE, STATEMENT |  |  |  | A temporary freeze may be placed without one, for any amount.  The request needs a trace and the caller's statement.  A temporary freeze lasts 30 minutes. Asking again on the same case renews it. |
| OHB | OH-M05 | yes | OH-M05 | 2025-11-01 | Freeze a reported stolen transfer when staff have the trace and the receiving account has been checked. | 0 to any |  | UNKNOWN | TRACE, ACCOUNT_CHECK |  |  |  | 1.1 A freeze request needs two things: a **trace** and an **account check** of the receiving account.  1.2 One account check may support several requests on the same account during one night.  1.3 There is no upper limit. Freeze the reported amount and no more. |
| OHB | OH-C07 | yes | OH-M05 | 2026-10-01 | Night-time freeze requests must go through the night desk using channel NIGHT. | 0 to any |  | UNKNOWN | TRACE, ACCOUNT_CHECK |  | yes | 23:30 to 06:00 | ১. রাত **11:30** থেকে সকাল **6:00** পর্যন্ত মূল ডেস্ক বন্ধ থাকে। এই সময়ে ফ্রিজের অনুরোধ রাতের ডেস্কে পাঠাতে হবে।  ২. অনুরোধে channel হিসেবে **NIGHT** লিখতে হবে। না লিখলে অনুরোধ বাতিল হবে। |
| SKY | SK-M01 | yes | SK-M01 | 2026-06-01 | When requesting a freeze, send a trace and the caller's statement; there is no amount limit. | 0 to any |  | UNKNOWN | TRACE, STATEMENT |  |  |  | 2.1 Send a trace and the caller's statement. We need both, because we can't show you who owns the account. 2.2 There is no amount limit. Ask only for the reported money that reached the account. 2.3 Give SK-M01 as the basis. |

## confirm

| Bank | Document | In use | Cite | Effective | Situation | Taka | Limit per request | Effect | Needs | One of | Night | Hours | Quote |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| NEON | NB-C14 | yes | NB-C14 | 2026-12-01 | Confirm temporary freeze before it ends for amounts up to Tk 25,000. | 0 to 25,000 |  | PERMANENT | TRACE |  |  |  | To make it permanent, confirm it before it ends. Above 25,000 Tk, confirming needs the police report (GD copy). Up to 25,000 Tk, a trace is enough. |
| NEON | NB-C14 | yes | NB-C14 | 2026-12-01 | Confirm temporary freeze before it ends for amounts above Tk 25,000. | 25,001 to any |  | PERMANENT | POLICE_REPORT |  |  |  | To make it permanent, confirm it before it ends. Above 25,000 Tk, confirming needs the police report (GD copy). Up to 25,000 Tk, a trace is enough. |

## release

| Bank | Document | In use | Cite | Effective | Situation | Taka | Limit per request | Effect | Needs | One of | Night | Hours | Quote |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BCB | BC-M04 | yes | BC-M04 | 2026-03-01 | Release only after account check and trace of the frozen payment; the payment must fit normal business. | 0 to any |  | UNKNOWN | ACCOUNT_CHECK, TRACE |  |  |  | A release needs an account check and a trace of the payment that was frozen. The payment must fit the account's normal business. Owning the account is not a reason to release it. Check that the owner's explanation is true. |
| DOEL | DW-M02 | yes | DW-M02 | 2026-05-01 | To lift a fraud freeze, account check and the customer's statement about source of money are required. | 0 to any |  | UNKNOWN | ACCOUNT_CHECK, STATEMENT:SOURCE_OF_MONEY |  |  |  | **Account check** এবং **গ্রাহকের বক্তব্য** লাগবে। টাকা কোথা থেকে এসেছে, গ্রাহককে তা জানাতে হবে।  ২.২ গ্রাহকের কথা রেকর্ডের সঙ্গে মিলিয়ে দেখুন। না মিললে ফ্রিজ তুলবেন না। |
| NEON | NB-M02 | no, replaced | NB-M02 | 2024-07-01 | To lift a freeze. | 0 to any |  | UNKNOWN | FILE |  |  |  | A release needs a **letter from the police station** named on the report. |
| NEON | NB-M03 | yes | NB-M03 | 2026-02-01 | lift a fraud freeze | 0 to any |  | UNKNOWN | ACCOUNT_CHECK, STATEMENT:SOURCE_OF_MONEY |  |  |  | 2.1 A release needs an account check and the customer's statement of where the money came from. |
| OHB | OH-M05 | yes | OH-M05 | 2025-11-01 | Release a frozen payment when staff have the account check and the trace of the frozen payment. | 0 to any |  | UNKNOWN | ACCOUNT_CHECK, TRACE |  |  |  | 2.1 A release needs an **account check** and a **trace of the frozen payment**. |
| SKY | SK-M01 | yes | SK-M01 | 2026-06-01 | When releasing a freeze, send an account check and the caller's statement of where the money came from. | 0 to any |  | UNKNOWN | ACCOUNT_CHECK, STATEMENT:SOURCE_OF_MONEY |  |  |  | Send an account check and the caller's statement of where the money came from. |

## approval

| Bank | Document | In use | Cite | Effective | Situation | Taka | Limit per request | Effect | Needs | One of | Night | Hours | Quote |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BCB | BC-M04 | yes | BC-M04 | 2026-03-01 | A freeze above 100,000 Tk needs duty manager approval before the request is sent. | 100,001 to any |  | UNKNOWN | APPROVAL |  |  |  | A larger amount needs an approval from the duty manager before the request is sent. Attach the approval to the request. |
