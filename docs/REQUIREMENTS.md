# Requirements

## Phase 1 scope

Phase 1 contains only:

1. Basic school configuration
2. Academic Year management
3. Class/Grade management
4. Section management
5. Applicant management
6. Guardian records and relationships
7. Admission decision
8. Explicit progression of an accepted Applicant into Student
9. Academic Enrollment
10. Class + Section assignment through enrollment
11. Student status
12. Student profile
13. Basic student search/listing
14. Initial administrative authorization/permissions
15. Appropriate timestamps/history where required

## Explicitly out of scope for Phase 1

- attendance
- fees
- payment gateways
- examinations/results
- timetable
- teacher portal
- parent portal
- student portal
- messaging integrations
- automated email
- library
- transport
- HR/payroll
- hostel
- inventory
- mobile app
- advanced analytics
- AI features

## Terms and lifecycle rules

FROZEN:

- **Applicant** and **Student** are different domain concepts with different lifecycle meanings.
- An Applicant is an application record and is not a Student merely because the application exists or is reviewed.
- **Student** is the separate, long-lived school identity created through the explicit progression workflow.
- **Academic Enrollment** connects a Student, Academic Year, Class/Grade, Section, and enrollment/status information. It represents academic placement; Class/Grade and Section are not permanent mutable Student identity fields.
- Academic Enrollment has business-effective start/end dates; audit timestamps are not effective dates.
- School operational records are historical records. Important historical information must not be silently overwritten or casually hard-deleted.

## Administrative authorization

FROZEN: Authorization must be designed from the beginning. Phase 1 must not treat every authenticated account as an administrator.

Acceptance criteria:

- A user must have appropriate administrative authorization to perform Phase 1 administrative mutations, including school configuration, academic setup, applicant decisions, Applicant-to-Student progression, enrollment changes, and guardian relationship changes.
- An unauthorized user cannot perform those protected mutations.
- Authorization is verified by automated tests for critical Phase 1 operations.
- Phase 1 need not implement complete workflows for future Teacher, Staff, Parent/Guardian, or Student roles.

## School configuration

Phase 1 provides only the minimum school configuration needed to establish the school context for administrative operation. It does not introduce extensive settings or multi-school SaaS behavior.

Acceptance criteria:

- An authorized administrator can establish and view the school's basic configuration.
- The configuration required by the approved Phase 1 workflows is present and valid before it is relied upon by those workflows.
- Unauthorized users cannot change the school configuration.

## Academic Year management

Academic Years/sessions are explicit domain records. Historical records remain associated with their original Academic Year.

Acceptance criteria:

- An authorized administrator can create and view an Academic Year.
- An Academic Year has meaningful date validation: a start date and end date are required, and the end date must be later than the start date.
- Invalid dates are rejected without creating or partially changing an Academic Year.
- Academic Years that have historical associated records remain preserved; they are not silently removed or repurposed.
- A record associated with an Academic Year is not silently moved to a different Academic Year by editing or creating another Academic Year.
- Unauthorized users cannot create or change Academic Years.

## Class/Grade management

Classes/Grades are explicit records. Phase 1 does not prescribe a country-specific naming convention.

Acceptance criteria:

- An authorized administrator can create and view Class/Grade records.
- Required Class/Grade information is validated before creation or change.
- Class/Grade records used by historical Academic Enrollments are not casually hard-deleted or silently repurposed in a way that changes historical placement.
- Unauthorized users cannot create or change Class/Grade records.

## Section management

Sections are explicit records associated with the appropriate class and academic structure. A Student's section membership is represented by Academic Enrollment, not by permanently mutating Student identity.

Acceptance criteria:

- An authorized administrator can create and view a Section in its appropriate Class/Grade context.
- A Section cannot be created without the required valid Class/Grade relationship.
- Section membership shown for a Student comes from the relevant Academic Enrollment.
- A Section used by historical Academic Enrollments is not casually hard-deleted or silently repurposed in a way that changes historical placement.
- Unauthorized users cannot create or change Sections.

## Applicant management

Applicants are application records, distinct from Students. Phase 1 supports registration, review, and an explicit admission decision; it does not require a more complex admissions workflow.

Acceptance criteria:

- An authorized administrator can create and view an Applicant.
- Creating an application does not create a Student.
- The application admission state is explicit and changes only through an explicit admission decision.
- Application history remains available, including after an admission decision or Applicant-to-Student progression.
- Invalid or conflicting admission operations are rejected without creating a Student or silently changing the application history.
- Unauthorized users cannot create or change Applicants or admission state.

## Guardian records and relationships

Guardians are first-class records. Guardian relationships carry a relationship type.

Acceptance criteria:

- An authorized administrator can create and view Guardian records.
- A Guardian may be recorded while an Applicant is being managed; recording that Guardian does not create a Student. The Student–Guardian association is established when a Student exists.
- An authorized administrator can associate one Student with multiple Guardians and one Guardian with multiple Students.
- Each Student–Guardian association records a relationship type.
- When siblings share a Guardian, the existing Guardian record can be associated with each Student; the workflow does not require duplicate Guardian records merely because the Guardian has multiple children.
- Invalid relationship operations, including those missing a required Student, Guardian, or relationship type, are rejected without creating a partial association.
- Unauthorized users cannot change Guardian records or relationships.

## Admission decision

Phase 1 supports the explicit decisions **accepted** and **rejected**. It does not introduce additional admission states unless already approved in project documentation.

Acceptance criteria:

- An authorized administrator can explicitly record an accepted or rejected decision for an Applicant.
- A rejected Applicant cannot progress to Student through the Phase 1 workflow.
- Recording an acceptance or rejection does not destroy the original Applicant record.
- Repeating or conflicting decisions is handled explicitly; it must not silently create a Student or erase the prior application history.
- Unauthorized users cannot record an admission decision.

## Explicit Applicant-to-Student progression

Progression is a deliberate administrative workflow, separate from application creation and admission review.

Acceptance criteria:

- Only an appropriately accepted Applicant may progress to Student.
- An Applicant does not become a Student automatically merely because the Applicant exists, is reviewed, or is accepted.
- An authorized administrator can explicitly progress an accepted Applicant into a separate Student record.
- The original Applicant remains historically accessible after progression.
- The resulting Student is a long-lived school identity, separate from academic-year-specific placement.
- The workflow prevents duplicate accidental Student creation from the same Applicant where reasonably possible; a repeated progression attempt must not silently create another Student.
- An invalid progression attempt, including one for a missing, rejected, or not-accepted Applicant, is rejected without creating a Student.
- Unauthorized users cannot progress an Applicant to Student.

## Academic Enrollment and assignment

Academic Enrollment is the required record for a Student's academic placement. It connects Student, Academic Year, Class/Grade, Section, and appropriate enrollment/status information.

Acceptance criteria:

- An authorized administrator can create and view an Academic Enrollment for a Student.
- An Academic Enrollment requires valid relationships to a Student, Academic Year, Class/Grade, and Section, plus the required enrollment/status information.
- The Section selected for an enrollment must belong to the enrollment's selected Class/Grade.
- An enrollment missing required relationships, using incompatible class/section/year relationships, or otherwise conflicting with the approved placement rules is rejected without a partial enrollment.
- A Student may accumulate multiple Academic Enrollments over time.
- Effective enrollment periods for one Student must not overlap.
- A later class, section, or Academic Year change creates or updates the appropriate enrollment without overwriting prior Academic Enrollment history.
- The Student's current academic placement is derived from the appropriate active/current Academic Enrollment, rather than by rewriting historical Student data.
- Unauthorized users cannot create or change Academic Enrollments.

## Student status

Student status must support the approved student lifecycle without creating an expansive workflow. Phase 1 Student statuses are ACTIVE and INACTIVE as defined by ADR 0003. The Phase 1 workflow permits explicit, validated changes between those two statuses without altering application or academic enrollment history.

Acceptance criteria:

- An authorized administrator can view a Student's relevant status and make permitted status changes.
- Status changes are validated according to the defined minimum lifecycle and do not silently alter unrelated historical enrollment or application data.
- Unauthorized users cannot change Student status.

## Student profile

The Phase 1 Student profile is an administrative view of the Student's lifecycle and current placement, not a portal or later operational module.

Acceptance criteria:

- An authorized administrator can view a Student profile containing student identity information, linked Guardian information, current Academic Enrollment, and relevant Student status.
- Where Phase 1 enrollment history exists, the profile shows historical Academic Enrollments in addition to the current placement.
- The profile does not require attendance, fees, results, timetable, messaging, or other out-of-scope data.
- Unauthorized users cannot access protected administrative Student profile information.

## Basic student search/listing

Phase 1 provides a basic administrative student list and enough search capability for administrators to find Students reliably. It does not include advanced analytics, reporting, or dashboards.

Acceptance criteria:

- An authorized administrator can view a list of Students and search it using available Student identity information.
- Search results identify the matching Student sufficiently to select and open the Student profile.
- The list/search does not create, alter, or infer academic history.
- Unauthorized users cannot access protected administrative Student listings or searches.

## Historical integrity, timestamps, and failure behavior

Acceptance criteria:

- The original Applicant record remains available after progression to Student.
- Previous Academic Enrollments remain available after a Student later changes Class/Grade, Section, or Academic Year.
- Important operational records are not casually hard-deleted; where correction is required, it must not silently rewrite unrelated historical information.
- Required creation and change timestamps/history are retained where needed to support the approved lifecycle and historical principles.
- Critical invalid paths—including invalid Academic Year dates, invalid Applicant progression, incomplete or incompatible Academic Enrollment, unauthorized mutation, and applicable duplicate/conflicting operations—fail clearly without partial or unintended records.

## Phase 1 acceptance journey

An authorized administrator can complete this journey:

Configure school
→ create Academic Year
→ create Class/Grade and Section
→ register Applicant
→ associate Guardian
→ review application
→ accept Applicant
→ explicitly create/progress Student
→ create Academic Enrollment
→ assign Academic Year + Class/Grade + Section
→ view active/current Student profile

Successful completion requires that the Student was not created by application registration alone, the Applicant remains accessible, and current placement is represented through Academic Enrollment.

## Phase 2 scope

Phase 2 is complete (tag `phase-2-complete`). It contains only:

1. Effective-dated Academic Enrollment needed for date-correct attendance
2. Minimal Academic-Year-aware instructional calendar
3. Daily Section/date registers and date-effective roster capture
4. DRAFT to SUBMITTED register workflow and audited corrections
5. Administrator-facing attendance reporting and authorization

## Explicitly out of scope for Phase 2

- period/slot-level attendance
- teacher, parent/guardian, or student attendance portals
- attendance-based notifications or messaging
- biometric/RFID or device-based capture
- staff/teacher attendance
- dashboards, analytics, and scheduled reports
- timetable integration

## School calendar

The minimal calendar follows ADR 0008.

Acceptance criteria:

- Each Academic Year has a weekly pattern: Monday-Friday instructional, Sunday
  off, Saturday configurable per year (off by default).
- An authorized administrator can record a holiday/closure or an extra
  instructional day (for example a working Saturday) as a single-date
  exception, view the year's exceptions, relabel one, and remove one.
- An exception must fall within its Academic Year, is unique per Academic
  Year and date, and must differ from the weekly pattern.
- A date cannot become non-instructional, and an exception cannot be removed,
  while attendance exists on that date.
- The calendar answers whether attendance is expected on a given date for a
  given Academic Year.
- Unauthorized users cannot change the calendar.

## Attendance capture

Attendance is recorded against the AcademicEnrollment effective for the Student
on the attendance date (see ADR 0006 and ADR 0007).

Acceptance criteria:

- An authorized administrator can open one daily register for a Section/date.
- The date must be in the relevant Academic Year and be instructional according
  to the minimal calendar. Future attendance cannot be recorded or submitted.
- The roster contains only enrollments effective for that date in the Section,
  without Students who were INACTIVE all that day, unless already marked in
  that register (ADR 0031).
- The only statuses are PRESENT and ABSENT; an ABSENT entry may include an
  optional note.
- A register is DRAFT until submission. Submission requires exactly one entry
  for every effective roster enrollment.
- Missing or DRAFT attendance is not ABSENT.
- A register cannot be opened for a future or non-instructional date, and
  submission re-checks both.
- A register whose effective roster is empty cannot be submitted (there is no
  attendance to attest).
- A SUBMITTED register accepts no new entries; changes go through audited
  corrections. Submission records the submitting administrator and time.
- Unauthorized users cannot create, capture, or submit attendance.

## Attendance history and operational corrections

Attendance records are historical records and are corrected rather than deleted.

Acceptance criteria:

- An authorized administrator can view the attendance history for a Student and for a register.
- Changing a submitted status records an explicit correction carrying the previous status, the new status, the correcting actor, and the timestamp. A reason may be required operationally.
- Correction history is preserved; correcting a status never erases the prior value.
- Attendance records are not hard-deleted through normal operation.
- Unauthorized users cannot correct attendance.

## Attendance reporting

Reporting is limited to operational attendance views and does not include dashboards or analytics.

Acceptance criteria:

- An authorized administrator can view a daily Section register, absent-student list, Student history, missing-attendance view, and Class/Section summary.
- Student percentage is PRESENT / (PRESENT + ABSENT) using submitted eligible entries only.
- Reports exclude future, non-instructional, out-of-enrollment, missing, and DRAFT attendance from the percentage denominator.
- Reported values reflect corrected accepted attendance without overwriting correction history.
- The missing-attendance report lists instructional, non-future dates on which
  a Section had at least one effectively enrolled Student but no SUBMITTED
  register (no register, or a DRAFT). Non-instructional dates and Sections with
  nobody enrolled that day are never listed. No year-scoped Section offering
  model is introduced.
- The monthly Class/Section summary shows per-Student Present, Absent and
  percentage for Students enrolled in the Section during the month, plus
  expected, submitted and missing register days.
- Unauthorized users cannot access protected attendance reporting.

## Phase 2 authorization

Attendance authorization reuses the shared administrative authorization foundation (ADR 0004) and does not introduce teacher/guardian/student roles.

Acceptance criteria:

- Every attendance mutation (register creation, status capture, correction) requires authenticated, authorized administrative access.
- An unauthorized user cannot perform any attendance mutation.
- Attendance reads respect the administrative boundary.
- Authorization is verified by automated tests for the critical Phase 2 operations.
- Teacher, Guardian, and Student attendance access is explicitly deferred and not assumed to be unrestricted.

## Phase 2 acceptance journey

An authorized administrator can complete this journey:

Create date-effective Academic Enrollment
→ configure an instructional or non-instructional calendar date
→ open Section/date DRAFT attendance
→ capture PRESENT/ABSENT for the date-effective roster
→ submit the complete register
→ correct a submitted status with preserved audit history
→ view attendance history, percentage, and Section reporting

Successful completion requires date-correct enrollment context, calendar-correct
eligibility, explicit submission, no missing=ABSENT inference, and audited
corrections.

## Phase 4 scope

Phase 4 Assessments is complete (tag `phase-4-complete`); its decisions are
recorded in ADR 0009 and ADR 0010 and its gates in
`docs/PHASE_4_ASSESSMENTS_PLAN.md`.
It contains only:

1. Subjects, Academic-Year-aware subject offerings, and academic terms
2. Minimal assessment teacher assignment (User + offering + Section)
3. Reusable grading scales with deterministic grade resolution
4. Subject assessments with planning rules and a DRAFT → FINALIZED lifecycle
5. Date-effective rosters and MARKED/ABSENT DRAFT result entry
6. Administrator finalization and audited corrections
7. Optional Term teacher remarks
8. Assessment result sheet, Student result history, Subject/Section results,
   and Term report card

Acceptance criteria are defined per gate in the plan. Phase 4 is complete
when the system can configure terms and subjects, assign subjects and
teachers, create an assessment, derive the correct historical roster, accept
teacher DRAFT results, finalize complete results, correct an error with audit
history, and produce trustworthy student and Term reports without rewriting
academic history.

All of these criteria are met and verified by the end-to-end acceptance
journey in `core/tests/test_phase4_acceptance.py`.

## Explicitly out of scope for Phase 4

- GPA, class rank, percentile ranking
- assessment or category weighting, rubrics, outcome/competency frameworks
- homework gradebooks, online examinations, question banks
- hall tickets, exam seating, timetable integration
- automatic promotion, transcript engine, board-specific result rules
- parent/student result publication, co-scholastic grading
- teacher workload, substitute-teacher workflows

## Phase 5 scope

Phase 5 Teacher Workflows is complete (tag `phase-5-complete`); its decisions
are recorded in ADR 0011 and ADR 0012 and its gates in
`docs/PHASE_5_TEACHER_WORKFLOWS_PLAN.md`. It contains only:

1. Dated class teacher assignment (one per Section at a time)
2. A teacher home page in a separate teacher area
3. Class teacher capture and submission of today's attendance for their Section
4. Teacher read-only attendance views for their Section and assignment dates
5. Limited, read-only teacher student profiles scoped to their Sections
6. Teacher read-only result views; Term remarks owned by the class teacher
7. Administrator assignment overview, per-teacher load and conservative,
   preview-first copy of the previous year's assignments

Phase 5 is complete when a teacher can see today's work, take and submit
their own Section's attendance, enter marks, write remarks and look up their
own Students, cannot see or change anything outside their dated assignments,
and every historical record still shows who did what, when.

All of these criteria are met and verified by the end-to-end acceptance
journey in `core/tests/test_phase5_acceptance.py`.

## Explicitly out of scope for Phase 5

- timetable, periods, period/slot-level attendance (timetable periods and weekly slots were later brought into scope by ADR 0021; period/slot-level attendance was not)
- substitute/cover workflows, co-class-teachers, workload tracking
- staff profiles, HR, payroll, leave, staff attendance
- lesson plans, homework, gradebooks outside assessments
- teacher-to-guardian messaging, announcements, notifications
- guardian and student portals, mobile applications
- teacher correction of submitted attendance or finalized results
- teacher editing of student, guardian or enrollment records

## Phase 6 scope

Phase 6 Guardian Portal is complete (tag `phase-6-complete`); its decisions are
recorded in ADR 0013 and ADR 0014 and its gates in
`docs/PHASE_6_GUARDIAN_PORTAL_PLAN.md`. It contains only:

1. Administrator-created guardian accounts after identity verification, with
   an offline temporary password, forced first-login password change and
   administrator-only password reset that ends sessions
2. One username normalization and comparison rule used by account creation,
   username changes, sign-in, the site administration and the database
3. One login per person: a teacher who is also a guardian uses one account,
   with an explicit area choice
4. Explicit, administrator-granted access per guardian–Student relationship,
   one at a time; relationship labels never authorize
5. Revocation of account links and access grants, never deletion; an explicit
   retain/revoke decision when a Student becomes INACTIVE, when a placement
   ends (including a move to another Section) and when a Student has no
   current enrollment (for example after the Academic Year's end date); while
   that date-based review is pending, the guardian receives no data for the
   Student (fail closed)
6. A read-only Guardian Portal with a child switcher
7. An approved read-only Student profile, including an optional
   administrator-entered admission number (Student) and roll number (yearly
   placement)
8. Submitted attendance history and summary
9. Explicit, preview-first, idempotent Term publication of finalized results
   and class-teacher remarks, allowed before the Term ends, with incomplete
   Students flagged; each version stores an immutable snapshot of what was
   displayed; corrections make a publication stale
10. Login throttling, generic sign-in errors, 30-minute idle and 8-hour
    absolute sessions enforced on every request, secure cookies, and a
    security-event audit with 365-day retention for routine events and
    permanent history for account, access and publication changes

Phase 6 is complete when an administrator can verify, create and link a
guardian account, grant access to specific Students and publish Term results
through a preview; the guardian can sign in safely and see only those
Students' approved profile, submitted attendance and published report cards;
nothing released changes silently and every released version can be
reconstructed; and every account, access, review and publication change is
audited.

All of these criteria are met and verified by the end-to-end acceptance
journeys in `core/tests/test_phase6_acceptance.py`.

## Explicitly out of scope for Phase 6

- Student logins and any Student-facing view (future Phase 6B)
- self-registration, self-service password recovery, email or SMS delivery
- guardian editing of records or change requests
- fees, fee placeholders or fee navigation (Phase 3 remains deferred)
- announcements and messaging (Phase 7)
- PDF or downloadable report cards
- attendance drafts, absence notes and correction history in the portal
- unpublished or assessment-level result visibility
- page-view logging and analytics

## Phase 7 scope

APPROVED (Gate 0 accepted 2026-10-15). Decisions are recorded in ADR 0015,
ADR 0016 and ADR 0017; the plan is `docs/PHASE_7_COMMUNICATION_DOCUMENTS_IMPORT_PLAN.md`.
It contains only:

1. Recorded guardian consent per channel, with immediate opt-out
2. A notification outbox with per-school delivery mode (ASSIST first; API, SMS
   or portal-only optional), idempotent and auditable
3. Absence alerts on register submission, "result published" notices, and
   explicitly sent announcements, with minimal message content
4. Issued documents with serial numbers and immutable snapshots: Term report
   card PDF (from the published snapshot only), bonafide certificate,
   attendance summary and Transfer Certificate
5. Bulk Excel import of classes, sections, guardians, students, guardian links
   and academic enrollment, through applicant progression, with dry-run
   preview and one atomic commit

## Explicitly out of scope for Phase 7

- two-way chat, parent replies, chatbots and marketing campaigns
- automation of an ordinary WhatsApp account
- fees, fee reminders and fee placeholders (Phase 3 remains deferred)
- digital signatures and public verification pages
- import of historical attendance or marks
- Student accounts (Phase 6B)
- government formats and APAAR/UDISE+ fields (separate planning)

## Definition of Done

FROZEN: A feature or milestone is done when, where applicable:

- the approved requirement is satisfied
- the approved domain model is respected
- authorization is verified
- validation is verified
- important failure paths are tested
- database migrations are reviewed
- automated tests are added or updated and pass
- Django system checks pass
- Ruff checks pass
- build or deployment-relevant checks pass when introduced
- changed files are reviewed
- documentation is updated if behavior changes
- human business acceptance is completed

Do not impose an arbitrary code-coverage percentage. Testing should prioritize meaningful business rules, permissions, lifecycle transitions, integrity, and important contracts.

## Scope update: limited timetable (2026-10-18, ADR 0021)

The statements above that timetable was out of scope describe the phases they name and remain accurate for them. A narrow timetable capability is now in scope: an office user configures an Academic Year's ordered periods and effective-dated weekly slots (Section, Subject offering, weekday, period), and a teacher sees their own periods for the day on the Teacher dashboard. The teacher of a slot is derived from the existing subject teacher assignment and a timetable grants no access. Still out of scope or deferred: Student and Guardian timetables, substitutions and cover, special timetable days, exam schedules, rooms, electives and split groups, copying a timetable to a new year, and period-level attendance.
