# Phase 3 Fees: gate plan

Status: **Accepted**, 2026-12-10, with [ADR 0030](adr/0030-fees-financial-rules.md) and the
[threat model](FEES_THREAT_MODEL.md). Only the first implementation PR below is authorized.
Baseline: `main` at `e1a3f29`.

## Gates (issue #274)

| Gate | Content | State |
| --- | --- | --- |
| FIN-G0 | Rules and threat model | Accepted 2026-12-10 |
| FIN-G1 | `fees` app: structures, dues, payments, allocations, reversals. No portal | Not started |
| FIN-G2 | Office workflow, approvals, receipts | Not started |
| FIN-G3 | Reconciliation, audit, restore drill | Not started |
| FIN-G4 | Read-only guardian fees | Not started |
| FIN-G5 | Reminders (separate decision) | Not planned |
| FIN-G6 | Online payment (separate decision) and supervised pilot | Not planned |

## First implementation PR: heads and structures

In scope:

- A `fees` app, switched off by default per installation.
- `FeeHead`: unique name; archived, not deleted.
- `FeeStructure`: Academic Year, Class/Grade, DRAFT, ACTIVE or RETIRED. At most one ACTIVE per
  year and class, enforced by the database.
- `FeeStructureLine`: head, instalment name, due date, amount above zero.
- An ACTIVE structure and its lines cannot be edited. To change fees, retire it and activate a new
  one. Dues already generated keep their amounts.
- Office pages to manage heads and structures, for fees admins only.

Out of scope: dues, payments, receipts, concessions, guardian pages, reminders, online payment.

Tests: permissions for each role and the switched-off state, database constraints, immutability of
ACTIVE structures, and the route inventory.
