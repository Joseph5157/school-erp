# ADR 0030: Fees financial rules (Phase 3, FIN-G0)

Status: **Proposed**, 2026-12-10. Not accepted. No fee code, migration or route may be written
until the product owner accepts this ADR and the threat model, and the open decisions OD-F1 to
OD-F4 are settled.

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

Chosen by the product owner on 2026-12-10. They take effect when this ADR is accepted.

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
| F11 | Two roles. An accountant views, collects and prints receipts. A fees admin does everything, including setup, concessions and reversals. Teachers have no fee access. |
| F12 | Guardians see dues, payments and receipts, read-only, for Students they have an access grant for. |
| F13 | Fee code lives in a separate `fees` Django app in the same deployment and database. It reads Student records and never changes them. It can be switched off per installation. |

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

## Open decisions

F11 does not yet meet issue #274, which asks for independent approval of waivers and material
corrections. These need the product owner's answer before acceptance.

| ID | Question | Recommendation | Other options |
| --- | --- | --- | --- |
| OD-F1 | Who approves reversals and cancellations? F11 lets one admin act alone. | A second fees admin approves reversals and cancellations. Both re-enter their password. | One admin alone with an exceptions report; second approval for concessions too |
| OD-F2 | Refunds, including a leaver's advance | Not recorded in version 1. The advance stays visible on the account. | Admin-only refund record with second approval |
| OD-F3 | Daily cash closing | A daily collection report by method and staff member in version 1; formal closing in FIN-G3. | Formal closing from the first release |
| OD-F4 | Unpaid dues and advances at year end | Dues stay in their own year and show on the same account. Advances carry forward. Nothing is copied. | Post carried-forward dues into the new year |

MFA does not exist in the application today. OD-F1's password re-entry is the proposed step-up;
adding MFA would need its own decision.

## Consequences

- Corrections cost an extra receipt, and the office cannot tidy history.
- OD-F1 as recommended needs two admin accounts in every school that uses fees.
- The guardian page waits for reconciliation checks (FIN-G3 before FIN-G4).
- Real schools' fee ledgers and receipts have not been studied yet. Findings may amend this ADR.
