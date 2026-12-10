# Fees threat model (FIN-G0)

Status: **Accepted**, 2026-12-10, with [ADR 0030](adr/0030-fees-financial-rules.md). Based on issue
#274. No fee code exists, so every control below is a requirement, not something verified.

## What is protected

- The truth of what each student owes and has paid.
- Receipts and collection reports.
- Each family's financial information.

## Actors

Internet attacker; guardian; accountant; fees admin; teacher; operator with database or deployment
access.

## Threats and required controls

| ID | Threat | Required control | Required test |
| --- | --- | --- | --- |
| T1 | A guardian reads another family's dues or receipt | Server-side access-grant check on every fee page and download | Other student, revoked grant, expired review: refused |
| T2 | A teacher or other staff reaches fee data | Fee permissions only; route inventory | Each role against each route |
| T3 | An accountant gives a concession, cancels, or reverses beyond F14 | Permission, ownership and date checked in the domain code, not only the view | Direct POST for a concession, another person's receipt or an earlier day is refused |
| T4 | Staff takes cash and records nothing | Numbered receipts, guardian view, daily collection report | Report matches posted payments |
| T5 | Staff records cash, then reverses it and keeps the money | F14 limits, reason, reversal and daily collection reports read by the principal (F15), reversal visible to the guardian | Every reversal appears in both reports |
| T6 | History is edited or deleted | Append-only records, database triggers, no Django admin registration | Update and delete fail at the database |
| T7 | Double click, resubmit or retry posts twice | Idempotency key with a database unique constraint | Same submission twice gives one receipt |
| T8 | Two staff collect the same due at once | Row lock on the Student's fee account | Concurrent test on PostgreSQL |
| T9 | Duplicate or reused receipt number | Locked per-year counter and unique constraint | Concurrent issue; reversed number not reused |
| T10 | Forged request (CSRF) or stolen session | Existing CSRF, 30-minute idle and 8-hour limits; password re-entry for reversals | Missing token and stale re-entry refused |
| T11 | Fee data leaks through logs, crash reports or usage counts | Allow-list reporting (ADR 0027, Gate 4A) | No amounts or names in reports |
| T12 | Data lost or damaged | Database backups with a tested restore before the first real payment (PR #152) | Restore drill recorded |

The existing one-time form token guards against accidents only and does not satisfy T7 on its own.

## Failure and recovery

1. A reconciliation check fails: hide guardian figures for the affected accounts and stop new
   reversals on them.
2. Compare receipts with cash and bank records.
3. Correct with reversal and replacement records. Never edit rows directly.
4. If the database is damaged, restore a backup, then re-enter payments from receipts issued since.

## Residual risks accepted by the product owner (2026-12-10)

- Someone with database or deployment access can bypass triggers. No independent tamper-evident
  copy exists before FIN-G3.
- An accountant can still take cash and reverse their own receipt the same day. A fees admin can
  reverse any receipt alone. Both are found only if someone reads the reports.
- There is no second-person approval, unlike issue #274.
- There is no MFA.
- Cash that is never receipted is detectable only if the family checks or asks for a receipt.

## Not covered

Online payment, gateway webhooks, refunds and reminders. Each needs an update to this document
before code.
