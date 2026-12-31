"""Inactive Students are off the attendance list on whole inactive days (ADR 0031)."""

from datetime import date, datetime, time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import reports, views
from core.models import (
    AcademicEnrollment,
    AttendanceRegister,
    AttendanceStatus,
    Notification,
    Student,
    StudentStatusChange,
    inactive_periods,
)
from core.tests.phase4_fixtures import Phase4Fixture

ACTIVE, INACTIVE = Student.Status.ACTIVE, Student.Status.INACTIVE
LEFT, BACK = date(2026, 7, 7), date(2026, 7, 14)  # two Tuesdays


class InactiveAttendanceTests(Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()
        self.asha, self.asha_e = self.make_student("Asha Rao")
        self.ravi, self.ravi_e = self.make_student("Ravi Rao")

    def change(self, student, status, on, at=time(11)):
        """Record a status change as if made on `on` at the local time `at`."""
        moment = timezone.make_aware(datetime.combine(on, at))
        student.record_status_change(status, actor=self.admin, reason="Test")
        latest = student.status_changes.first()
        StudentStatusChange.objects.filter(pk=latest.pk).update(created_at=moment)
        Student.objects.filter(pk=student.pk).update(status_changed_at=moment)

    def register(self, on, section=None):
        return AttendanceRegister.objects.create(
            academic_year=self.year, class_grade=self.grade6, section=section or self.six_a,
            date=on)

    def listed(self, on):
        """Names on the list of an unsaved register, as when the teacher opens the day."""
        register = AttendanceRegister(
            academic_year=self.year, class_grade=self.grade6, section=self.six_a, date=on)
        return [e.student.full_name for e in register.eligible_enrollments()]

    def test_off_the_list_from_the_day_after_until_the_day_of_return(self):
        self.change(self.ravi, INACTIVE, LEFT)
        self.change(self.ravi, ACTIVE, BACK)
        both, asha = ["Asha Rao", "Ravi Rao"], ["Asha Rao"]
        for on, expected in (
            (LEFT - timedelta(days=1), both), (LEFT, both), (LEFT + timedelta(days=1), asha),
            (BACK - timedelta(days=1), asha), (BACK, both), (BACK + timedelta(days=1), both),
        ):
            with self.subTest(on=on):
                self.assertEqual(self.listed(on), expected)

    def test_the_local_date_decides_not_the_utc_date(self):
        self.change(self.ravi, INACTIVE, LEFT, at=time(0, 30))  # still the day before in UTC
        self.assertIn("Ravi Rao", self.listed(LEFT))
        self.assertNotIn("Ravi Rao", self.listed(LEFT + timedelta(days=1)))

    def test_deactivated_before_the_status_history_existed(self):
        Student.objects.filter(pk=self.ravi.pk).update(
            status=INACTIVE,
            status_changed_at=timezone.make_aware(datetime.combine(LEFT, time(11))))
        self.assertIn("Ravi Rao", self.listed(LEFT))
        self.assertNotIn("Ravi Rao", self.listed(LEFT + timedelta(days=1)))
        Student.objects.filter(pk=self.ravi.pk).update(status_changed_at=None)
        self.assertIn("Ravi Rao", self.listed(BACK))  # no date known: never guessed

    def test_register_submits_without_the_inactive_student_or_an_alert(self):
        self.change(self.ravi, INACTIVE, LEFT)
        register = self.register(LEFT + timedelta(days=1))
        register.capture(enrollment=self.asha_e, status=AttendanceStatus.PRESENT)
        register.submit(actor=self.admin)
        self.assertTrue(register.is_submitted)
        self.assertFalse(register.entries.filter(academic_enrollment=self.ravi_e).exists())
        self.assertFalse(Notification.objects.filter(student=self.ravi).exists())

    def test_deactivation_day_still_needs_a_mark(self):
        self.change(self.ravi, INACTIVE, LEFT)
        register = self.register(LEFT)
        register.capture(enrollment=self.asha_e, status=AttendanceStatus.PRESENT)
        self.assertIn("1 Student(s) still need", register.submission_problem())

    def test_a_draft_that_already_has_the_student_can_be_submitted(self):
        register = self.register(LEFT + timedelta(days=1))
        for enrollment in (self.asha_e, self.ravi_e):
            register.capture(enrollment=enrollment, status=AttendanceStatus.PRESENT)
        self.change(self.ravi, INACTIVE, LEFT)
        self.assertEqual(register.eligible_enrollments().count(), 2)
        register.submit(actor=self.admin)
        self.assertTrue(register.is_submitted)

    def test_placement_results_roster_and_past_attendance_do_not_change(self):
        for on in (LEFT, LEFT + timedelta(days=1)):
            register = self.register(on)
            for enrollment in (self.asha_e, self.ravi_e):
                register.capture(enrollment=enrollment, status=AttendanceStatus.PRESENT)
            register.submit(actor=self.admin)
        assessment = self.make_assessment(on=date(2026, 7, 15))
        before = reports.student_summary(self.ravi)
        self.change(self.ravi, INACTIVE, LEFT)
        self.assertEqual(reports.student_summary(self.ravi), before)
        self.assertEqual(before["total"], 2)
        self.ravi_e.refresh_from_db()
        self.assertEqual((self.ravi_e.status, self.ravi_e.end_date),
                         (AcademicEnrollment.Status.ACTIVE, None))
        self.assertIn(self.ravi_e, assessment.roster())

    def test_register_list_counts_match_the_roster(self):
        old = self.register(LEFT + timedelta(days=2))  # marked before the deactivation
        old.capture(enrollment=self.ravi_e, status=AttendanceStatus.PRESENT)
        self.change(self.ravi, INACTIVE, LEFT)
        self.change(self.ravi, ACTIVE, BACK)
        registers = [old] + [self.register(on) for on in (
            LEFT, LEFT + timedelta(days=1), BACK, BACK + timedelta(days=1))]
        with CaptureQueriesContext(connection) as queries:
            views._add_roster_counts(registers)
        self.assertEqual(len(queries), 1)
        for register in registers:
            with self.subTest(on=register.date):
                self.assertEqual(register.roster_count, register.eligible_enrollments().count())
                self.assertEqual(register.unmarked_count, register.unmarked_enrollments().count())
        self.assertEqual([r.roster_count for r in registers], [2, 2, 1, 2, 2])

    def test_section_with_only_inactive_students_expects_no_attendance(self):
        gone, _ = self.make_student("Gone Rao", section=self.six_b)
        self.change(gone, INACTIVE, LEFT)
        self.change(gone, ACTIVE, BACK)
        missing = [row["date"] for row in reports.missing_attendance(
            LEFT, BACK, section=self.six_b)]
        self.assertEqual(missing, [LEFT, BACK])
        self.assertEqual(len(reports.missing_attendance(LEFT, BACK, section=self.six_a)), 6)

    def test_both_forms_of_the_rule_agree_day_by_day(self):
        # Off and on again on one day, twice, then left for good.
        for status, on in ((INACTIVE, date(2026, 7, 1)), (ACTIVE, date(2026, 7, 1)),
                           (INACTIVE, date(2026, 7, 3)), (ACTIVE, date(2026, 7, 9)),
                           (INACTIVE, date(2026, 7, 9)), (ACTIVE, date(2026, 7, 10)),
                           (INACTIVE, date(2026, 7, 16))):
            self.change(self.ravi, status, on)
        changes = self.ravi.status_changes.order_by("created_at", "pk")
        periods = inactive_periods(
            INACTIVE, None, list(changes.values_list("new_status", "created_at")))
        self.assertEqual(periods, [(date(2026, 7, 4), date(2026, 7, 8)),
                                   (date(2026, 7, 17), None)])
        for number in range(25):
            on = date(2026, 6, 28) + timedelta(days=number)
            off = any(first <= on and (last is None or on <= last) for first, last in periods)
            with self.subTest(on=on):
                self.assertEqual("Ravi Rao" not in self.listed(on), off)

    def test_confirm_pages_say_what_happens_to_attendance(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("core:student-deactivate-confirm", args=[self.ravi.pk]))
        self.assertContains(page, "off it from tomorrow")
        self.change(self.ravi, INACTIVE, LEFT)
        page = self.client.get(reverse("core:student-reactivate-confirm", args=[self.ravi.pk]))
        self.assertContains(page, "on the attendance list again from today")
