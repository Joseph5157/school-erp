# ADR 0030: Fees financial rules (Phase 3, FIN-G0)

Status: **Accepted**, 2026-12-10. The product owner accepted this ADR, the threat model and its
residual risks. No independent review had been done at that date. Code is authorized one gate at a
time; acceptance covers the first implementation PR in the gate plan.

## Context

- Phase 3 Fees is deferred (`docs/ROADMAP.md`). Issue #274 records the design direction: derived
  balances, immutable posted history, separation of duties, and gates FIN-G0 to FIN-G6.
- `docs/DOMAIN_MODEL.md` freezes the separation of Fee Structure, Fee Obligation and Payment, and
  says initial payments are recorded by hand.
- Fees are Critical tier (`docs/engineering/IMPLEMENTATION_WORKFLOW.md` §3).
- Ideas and workflows were compared with Frappe Education (GPL v3). No code or files are copied.
- Threat model: [docs/FEES_THREAT_MODEL.md](../FEES_THREAT_MODEL.md).
  Gate plan: [docs/PHASE_3_FEES_PLAN.md](../PHASE_3_FEES_PLAN.md).

## Decisions

Chosen by the product owner on 2026-12-10. In effect since acceptance.

| No. | Rule |
| --- | --- |
| F1 | A student's fee is decided by Class/Grade and Academic Year. Individual differences are concessions. |
| F2 | The office creates any number of named instalments, each with a due date. |
| F3 | Part payment is allowed and is applied to the oldest due first. |
| F4 | Money above what is owed is kept as an advance and applied automatically to the next due. |
| F5 | A concession is a fixed amount or a percentage, chosen each time, with a reason and actor. The rupee value is stored. |
| F6 | Late fines are added by hand as a separate due. |
| F7 | The school chooses the prefix and starting number of each Academic Year's receipt series. Numbers are never reused. |
| F8 | A wrong payment is reversed and entered again. Payments are never edited or deleted. |
| F9 | For a mid-year joiner the office picks which instalments apply. |
| F10 | When a student leaves, dues stay on record. The office cancels what should not be charged, with a reason. |
| F11 | Two roles. An accountant (cashier) views, collects, prints receipts and reverses as limited by F14. A fees admin does everything, including setup, concessions, cancellations and any reversal. Teachers have no fee access. |
| F12 | Guardians see dues, payments and receipts, read-only, for Students they have an access grant for. |
| F13 | Fee code lives in a separate `fees` Django app in the same deployment and database. It reads Student records and never changes them. It can be switched off per installation. |
| F14 | An accountant may reverse only a payment they recorded, on the same calendar day (Asia/Kolkata). A fees admin may reverse any payment, alone. A reason is required, and whoever reverses re-enters their password. |
| F15 | Every reversal appears in a reversal report, and the daily collection report shows reversals beside collections. The principal reads them through their own login, with view-only report access if they are not a fees admin. |
| F16 | The application records no refunds. If a school returns money, it does so outside the application, and the advance stays visible on the account. |
| F17 | Version 1 has a daily collection report with totals by payment method and cashier, and reversals beside them. Staff count cash and compare by hand. A formal closing in the application is left to FIN-G3. |
| F18 | Unpaid dues stay in their own Academic Year and show on the same Student account. Payments clear the oldest due first and advances carry forward. Nothing is copied into the new year. |

## Rules carried from issue #274

- No stored, editable balance. Balances and statuses are derived from dues, concessions,
  cancellations, payments, allocations and reversals.
- Those records are append-only once posted. A concession, cancellation or reversal is its own
  record with actor, time and reason. Database triggers protect them, as for other history.
- Money is stored as exact decimals in INR. Posting is atomic, locks the Student's fee account and
  is safe against resubmission.
- `core` holds no fee logic. Menus and the guardian portal only call into `fees`.
- If an integrity check fails for a Student, guardian figures show "under review" instead of numbers.
- Online payment (FIN-G6) and fee reminders (FIN-G5) each need their own decision before code.

## Departures from issue #274 and settled questions

OD-F1 (who may reverse) was settled on 2026-12-10 as F14 and F15. This departs from issue #274,
which asks for independent approval of waivers and material corrections: here concessions,
cancellations and reversals need one person, and the reports are the check after the fact.

OD-F2 to OD-F4 were settled the same day as F16 to F18. No decision is open.

MFA does not exist in the application today. F14's password re-entry is the step-up;
adding MFA would need its own decision.

## Consequences

- Corrections cost an extra receipt, and the office cannot tidy history.
- Reversal misuse is detected only if the principal reads the reports.
- The guardian page waits for reconciliation checks (FIN-G3 before FIN-G4).
- An account can show an advance that the school has already returned.
- Real schools' fee ledgers and receipts have not been studied yet. Findings may amend this ADR.
