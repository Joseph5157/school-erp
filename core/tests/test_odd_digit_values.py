"""Digit characters and digit strings that int() rejects must never crash a page or the import.

"²".isdigit() is True but int("²") raises, and so does int() of more than 4300 digits.
"""

from datetime import date
from urllib.parse import urlencode

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core import guardian_accounts as ga
from core import imports
from core.charts import natural_key
from core.forms import AttendanceRegisterForm
from core.models import GuardianStudentAccess, ImportBatch, Student
from core.tests.test_marks_autosave import AutosaveFixture
from core.tests.test_phase5_assignment_workflows import AssignmentFixture
from core.tests.test_phase5_results_remarks import Gate6Fixture
from core.tests.test_phase6_guardian_accounts import GuardianFixture
from core.tests.test_phase6_publication import PublicationFixture
from core.tests.test_phase7_import import ImportFixture, student_row, workbook

HUGE = "1" * 5000
ODD = ("²", "1" * 30, HUGE)
# A multipart field name this long is refused before the view; a browser form is URL-encoded.
URLENCODED = "application/x-www-form-urlencoded"


class NaturalKeyTests(SimpleTestCase):
    def test_names_with_superscripts_sort_instead_of_crashing(self):
        names = ["Grade 10", "5²", "²", "Grade 2"]
        self.assertEqual(sorted(names, key=natural_key), ["5²", "Grade 2", "Grade 10", "²"])


class RollNumberTests(ImportFixture):
    def test_odd_roll_numbers_are_row_errors_without_the_value(self):
        for value in ODD:
            with self.subTest(length=len(value)):
                batch = self.batch_for(workbook([student_row("Asha", roll=value)]))
                self.assertEqual(batch.status, ImportBatch.Status.REJECTED)
                self.assertEqual(self.messages_of(batch),
                                 ["Roll number must be a positive whole number."])

    def test_other_decimal_digits_are_still_accepted(self):
        plan, issues = imports.validate(
            {"Students": [[2, {"full_name": "Asha", "class": "Class 5", "section": "A",
                               "roll_number": "١٢"}]]},
            self.year, self.start)
        self.assertEqual(plan.students[0]["roll_number"], 12)


class TeacherPageTests(Gate6Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.duty = self.assign(self.iyer, self.maths, self.six_a)

    def test_subject_results_ignores_an_odd_term(self):
        url = reverse("core:my-subject-results", args=[self.duty.pk])
        expected = self.iyer_client.get(url, {"term": "x"}).context["term"]
        for value in ODD:
            with self.subTest(length=len(value)):
                page = self.iyer_client.get(url, {"term": value})
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.context["term"], expected)

    def test_my_assessments_ignores_an_odd_duty(self):
        url = reverse("core:my-assessments")
        expected = self.iyer_client.get(url, {"duty": "x"}).context["selected_duty"]
        self.assertEqual(expected, self.duty)
        for value in ODD:
            with self.subTest(length=len(value)):
                page = self.iyer_client.get(url, {"duty": value})
                self.assertEqual(page.context["selected_duty"], expected)


class AutosaveEnrollmentTests(AutosaveFixture, TestCase):
    def test_an_odd_enrollment_is_off_the_roster(self):
        # Only ever compared as text: these pin that it stays so.
        for value in ODD:
            with self.subTest(length=len(value)):
                data = urlencode({"enrollment": value, f"base_status_{value}": "",
                                  f"base_score_{value}": ""})
                response = self.teacher.post(self.autosave_url(), data, content_type=URLENCODED,
                                             HTTP_HX_REQUEST="true")
                self.assertEqual(response.status_code, 404)


class AssignmentCopySourceTests(AssignmentFixture, TestCase):
    def test_an_odd_source_selects_nothing(self):
        self.class_teacher(self.rao, self.six_a)
        url = reverse("core:assignment-copy", args=[self.next_year.pk])
        for value in ODD:
            for method in (self.client.get, self.client.post):
                with self.subTest(length=len(value), method=method.__name__):
                    page = method(url, {"source": value})
                    self.assertEqual(page.status_code, 200)
                    self.assertIsNone(page.context["source"])
                    self.assertIsNone(page.context["plan"])


class PublicationValueTests(PublicationFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.url = reverse("core:term-publication", args=[self.term1.pk])

    def test_an_odd_section_selects_nothing(self):
        for value in ODD:
            for method in (self.client.get, self.client.post):
                with self.subTest(length=len(value), method=method.__name__):
                    page = method(self.url, {"section": value})
                    self.assertEqual(page.status_code, 200)
                    self.assertIsNone(page.context["section"])

    def test_an_odd_include_is_ignored(self):
        for value in ODD:
            with self.subTest(length=len(value)):
                page = self.client.get(self.url, {"section": self.six_a.pk, "include": value})
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.context["include"], [])
                response = self.client.post(
                    self.url, {"section": self.six_a.pk, "include": value, "token": "stale"})
                self.assertRedirects(response, f"{self.url}?section={self.six_a.pk}",
                                     fetch_redirect_response=False)


class AccessDecisionKeyTests(GuardianFixture, TestCase):
    def test_an_odd_decision_field_is_ignored(self):
        self.create_account()
        grant = ga.grant_student_access(student_guardian=self.asha_link, actor=self.admin)
        data = {"status": "INACTIVE", "reason": "Moved away", "access_review": "1",
                f"decision_{grant.pk}": "RETAINED"}
        data.update({f"decision_{value}": "REVOKED" for value in ODD})
        response = self.client.post(
            reverse("core:student-status-change", args=[self.asha.pk]), urlencode(data),
            content_type=URLENCODED)
        self.assertEqual(response.status_code, 302)
        self.asha.refresh_from_db()
        self.assertEqual(self.asha.status, Student.Status.INACTIVE)
        self.assertTrue(GuardianStudentAccess.objects.get(pk=grant.pk).is_active)


class PrefillTests(TestCase):
    def test_odd_prefill_values_are_ignored(self):
        for value in ODD:
            with self.subTest(length=len(value)):
                form = AttendanceRegisterForm.prefilled({"section": value, "date": "2026-07-01"})
                self.assertEqual(form.initial, {"date": date(2026, 7, 1)})
