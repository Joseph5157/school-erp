# ADR 0031: Inactive Students and the attendance list

Status: **Accepted**, 2026-12-31. The product owner chose the rule after the codebase audit of 2026-12-24 (finding 4) and accepted this record on 2026-12-31.

## Context
Deactivating a Student does not change their placement (ADR 0003, FROZEN). The attendance roster is every enrollment effective on the date (ADR 0007, FROZEN), and a register cannot be submitted until each one is marked. So a Student who has left stays on the list: the teacher has to mark them every day, and marking them absent can alert their guardians.

## Decision
- A Student is off the attendance list on a date when they were INACTIVE for the whole of that date. The day of a deactivation and the day of a reactivation both keep them on it.
- The dates come from the status history (`StudentStatusChange`), in the school's time zone, not from the current status. A Student deactivated before that history existed (2026-10-16), and still inactive, uses `Student.status_changed_at`; with neither, they stay on the list.
- A Student who already has an entry in a register stays on that register, so existing drafts can still be submitted.
- In the "Absent in a row" report and class teacher card, an inactive day ends the count, like a day with no enrollment. It is not shown as "Not taken".
- A Section whose Students are all off the list has no attendance expected that day.
- The placement, submitted attendance and its percentages, corrections, assessment rosters and Term rosters do not change.

## Alternatives considered
- **End the placement on deactivation.** Rejected: contradicts ADR 0003.
- **Use the current status.** Rejected: it would change the list of past dates each time the status changes.

## Consequences
- Amends the roster and submission rules of ADR 0007 for inactive days only.
- A deactivation takes effect from the day it is recorded. It cannot be back-dated, so days before that still need a mark.
- A Student reactivated after that day's register was submitted shows as unmarked in it and cannot be marked, the same as a Student who joins the Section that day. The reactivate page says so.
- Reactivating a Student deactivated before the history existed loses the date they left, so their inactive days return to the lists of those past dates.
- The Guardian Portal calendar shows "Not recorded" for school days while the Student is inactive.
- Two forms of one rule must stay equal: `on_attendance_list` for one date and `inactive_periods` for a range. A test compares them day by day.
