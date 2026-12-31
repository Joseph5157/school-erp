"""Inactive Students are off the attendance list on whole inactive days (ADR 0031)."""

from datetime import date, datetime, time, timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import attendance_insights, reports, views
from core.forms import AttendanceCaptureForm
from core.models import (
    AcademicEnrollment,
    AttendanceRegister,
    AttendanceStatus,
    Notification,
    SectionClassTeacher,
    Student,
    StudentStatusChange,
    inactive_periods,
)
from core.tests.phase4_fixtures import Phase4Fixture
from core.tests.test_absence_runs import MON, RunFixture
from core.tests.test_phase7_alerts import AlertFixture

ACTIVE, INACTIVE = Student.Status.ACTIVE, Student.Status.INACTIVE
LEFT, BACK = date(2026, 7, 7), date(2026, 7, 14)  # two Tuesdays


class StatusChanges:
    def change(self, student, status, on, at=time(11), **extra):
        """Record a status change as if made on `on` at the local time `at`."""
        moment = timezone.make_aware(datetime.combine(on, at))
        student.record_status_change(status, actor=self.admin, reason="Test", **extra)
        latest = student.status_changes.first()
        StudentStatusChange.objects.filter(pk=latest.pk).update(created_at=moment)
        Student.objects.filter(pk=student.pk).update(status_changed_at=moment)


class InactiveAttendanceTests(StatusChanges, Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()
        self.asha, self.asha_e = self.make_student("Asha Rao")
        self.ravi, self.ravi_e = self.make_student("Ravi Rao")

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

    def test_register_submits_without_the_inactive_student(self):
        self.change(self.ravi, INACTIVE, LEFT)
        register = self.register(LEFT + timedelta(days=1))
        register.capture(enrollment=self.asha_e, status=AttendanceStatus.PRESENT)
        register.submit(actor=self.admin)
        self.assertTrue(register.is_submitted)
        self.assertFalse(register.entries.filter(academic_enrollment=self.ravi_e).exists())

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

    def test_expected_registers_match_the_attendance_lists(self):
        """Bounded and repeated enrollments, several changes and no status history."""
        Student.objects.filter(pk__in=[self.asha.pk, self.ravi.pk]).update(
            status=INACTIVE,
            status_changed_at=timezone.make_aware(datetime.combine(LEFT, time(11))))
        moved, first = self.make_student("Moved Rao")
        AcademicEnrollment.objects.filter(pk=first.pk).update(
            status=AcademicEnrollment.Status.COMPLETED, end_date=date(2026, 7, 15))
        AcademicEnrollment.objects.create(
            student=moved, academic_year=self.year, class_grade=self.grade6,
            section=self.six_b, start_date=date(2026, 7, 17))
        for status, on in ((INACTIVE, date(2026, 7, 2)), (ACTIVE, date(2026, 7, 9)),
                           (INACTIVE, date(2026, 7, 13)), (ACTIVE, date(2026, 7, 21)),
                           (INACTIVE, date(2026, 7, 23))):
            self.change(moved, status, on)
        start, end = date(2026, 7, 1), date(2026, 7, 31)
        expected = {(on, section) for on, section, _ in reports.expected_registers(start, end)}
        listed = {
            (on, section.pk)
            for on in (start + timedelta(days=n) for n in range(31))
            if self.year.is_instructional_day(on)
            for section in (self.six_a, self.six_b)
            if AttendanceRegister(academic_year=self.year, class_grade=self.grade6,
                                  section=section, date=on).eligible_enrollments().exists()
        }
        self.assertEqual(expected, listed)
        self.assertEqual({on for on, section in listed if section == self.six_b.pk},
                         {date(2026, 7, 21), date(2026, 7, 22), date(2026, 7, 23)})

    def test_reactivated_after_the_register_was_submitted(self):
        self.change(self.ravi, INACTIVE, LEFT)
        register = self.register(BACK)
        register.capture(enrollment=self.asha_e, status=AttendanceStatus.PRESENT)
        register.submit(actor=self.admin)
        self.change(self.ravi, ACTIVE, BACK)
        self.assertEqual(list(register.unmarked_enrollments()), [self.ravi_e])
        with self.assertRaises(ValidationError):
            register.capture(enrollment=self.ravi_e, status=AttendanceStatus.PRESENT)

    def test_teacher_page_and_autosave_leave_the_student_out(self):
        self.change(self.ravi, INACTIVE, LEFT)
        today = LEFT + timedelta(days=1)
        for target in ("core.views.business_today", "core.models.business_today"):
            patcher = mock.patch(target, new=lambda: today)
            patcher.start()
            self.addCleanup(patcher.stop)
        SectionClassTeacher.assign(teacher=self.rao, academic_year=self.year,
                                   section=self.six_a, start_date=date(2026, 6, 1))
        register = self.register(today)
        self.client.force_login(self.rao)
        page = self.client.get(reverse("core:my-attendance", args=[self.six_a.pk]))
        self.assertContains(page, "Asha Rao")
        self.assertNotContains(page, "Ravi Rao")
        url = reverse("core:my-attendance-autosave", args=[self.six_a.pk])
        for enrollment, code in ((self.asha_e, 200), (self.ravi_e, 404)):
            response = self.client.post(
                url, {"enrollment": enrollment.pk, f"status_{enrollment.pk}": "PRESENT"},
                headers={"HX-Request": "true"})
            self.assertEqual(response.status_code, code)
        self.assertEqual([e.academic_enrollment for e in register.entries.all()], [self.asha_e])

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
        self.assertContains(page, "they cannot be marked for today")
        self.ravi_e.delete()
        page = self.client.get(reverse("core:student-reactivate-confirm", args=[self.ravi.pk]))
        self.assertNotContains(page, "attendance list")
        self.change(self.ravi, ACTIVE, BACK)
        page = self.client.get(reverse("core:student-deactivate-confirm", args=[self.ravi.pk]))
        self.assertNotContains(page, "attendance list")


class InactiveAlertTests(StatusChanges, AlertFixture, TestCase):
    def test_no_absence_alert_for_an_inactive_student(self):
        self.change(self.asha, INACTIVE, self.today - timedelta(days=1),
                    access_decisions={self.asha_grant.pk: "RETAINED"})
        register = AttendanceRegister.objects.create(
            academic_year=self.year, class_grade=self.grade6, section=self.six_a,
            date=self.today)
        # Both posted absent, as from a page opened before the deactivation took effect.
        form = AttendanceCaptureForm(
            {f"status_{e.pk}": "ABSENT" for e in (self.asha_e, self.bina_e)}, register=register)
        self.assertTrue(form.is_valid(), form.errors)
        for enrollment, status, note in form.statuses():
            register.save_draft_entry(enrollment=enrollment, status=status, absence_note=note)
        register.submit(actor=self.admin)
        alerts = Notification.objects.filter(type=Notification.Type.ABSENCE)
        self.assertEqual([alert.student for alert in alerts], [self.bina])


class InactiveAbsenceRunTests(StatusChanges, RunFixture, TestCase):
    def test_an_inactive_day_ends_the_run_and_is_not_called_untaken(self):
        self.change(self.asha, INACTIVE, date(2026, 10, 5))
        self.change(self.asha, ACTIVE, date(2026, 10, 8))
        for on in (date(2026, 10, 8), date(2026, 10, 9), MON):
            self.mark(on, {self.asha_e: AttendanceStatus.ABSENT})
        run = self.run_for(self.asha)
        self.assertEqual((run["days"], run["stopped_by"], run["at_least"], run["unknown_date"]),
                         (3, attendance_insights.StopReason.INACTIVE, False, None))

    def test_a_day_with_an_entry_counts_even_when_inactive(self):
        days = (date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 9), MON)
        for on in days:
            self.mark(on, {self.asha_e: AttendanceStatus.ABSENT})
        self.change(self.asha, INACTIVE, date(2026, 10, 7))
        self.change(self.asha, ACTIVE, date(2026, 10, 9))
        self.assertEqual(self.run_for(self.asha)["days"], 4)
