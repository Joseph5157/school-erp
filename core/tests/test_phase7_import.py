"""Phase 7 Gates 8-9: bulk import through applicant progression (ADR 0017)."""

import datetime
import io
import zipfile
import zlib
from io import StringIO
from unittest import mock

import openpyxl
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import SecurityEvent
from core import imports
from core.models import (
    AcademicEnrollment,
    AcademicYear,
    Applicant,
    ApplicantGuardian,
    ClassGrade,
    Guardian,
    ImportBatch,
    ImportRowResult,
    RelationshipType,
    Section,
    Student,
    StudentGuardian,
    business_today,
)
from core.navigation import office_nav

User = get_user_model()

STUDENT_HEADER = [label for _, label, _ in imports.STUDENT_COLUMNS]


def student_row(name, *, dob="", adm="", cls="Class 5", sec="A", roll="",
                g1=("Ravi Kumar", "Father", "9876543210", ""), g2=None):
    row = [name, dob, adm, cls, sec, roll, *g1]
    row += list(g2) if g2 else ["", "", "", ""]
    return row


def workbook(students, classes=None, *, student_header=None):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Students"
    sheet.append(student_header or STUDENT_HEADER)
    for row in students:
        sheet.append(row)
    if classes is not None:
        class_sheet = book.create_sheet("Classes")
        class_sheet.append(["Class", "Section"])
        for row in classes:
            class_sheet.append(row)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


class ImportFixture(TestCase):
    def setUp(self):
        super().setUp()
        today = business_today()
        self.year = AcademicYear.objects.create(
            name="2026-27",
            start_date=today - datetime.timedelta(days=60),
            end_date=today + datetime.timedelta(days=300),
        )
        self.start = today - datetime.timedelta(days=30)
        self.class5 = ClassGrade.objects.create(name="Class 5")
        self.section_a = Section.objects.create(class_grade=self.class5, name="A")
        self.admin = User.objects.create_user(username="admin1", password="pass-12345")
        self.admin.groups.add(Group.objects.get(name="School Administrators"))
        self.client.login(username="admin1", password="pass-12345")

    def batch_for(self, data, start=None):
        return imports.create_batch(
            user=self.admin, file_name="students.xlsx", data=data,
            academic_year=self.year, enrollment_start_date=start or self.start,
        )

    def upload(self, data, start=None, name="students.xlsx"):
        return self.client.post(reverse("core:import-upload"), {
            "academic_year": self.year.pk,
            "enrollment_start_date": (start or self.start).isoformat(),
            "file": SimpleUploadedFile(name, data),
        })

    def messages_of(self, batch, level="ERROR"):
        return list(batch.row_results.filter(level=level).values_list("message", flat=True))


class HelperTests(TestCase):
    def test_phone_normalisation(self):
        self.assertEqual(imports.normalize_phone("98765 43210"), "+919876543210")
        self.assertEqual(imports.normalize_phone("098765-43210"), "+919876543210")
        self.assertEqual(imports.normalize_phone("+91 98765 43210"), "+919876543210")
        self.assertEqual(imports.normalize_phone("919876543210"), "+919876543210")
        self.assertEqual(imports.normalize_phone("+44 20 7946 0958"), "+442079460958")
        self.assertEqual(imports.normalize_phone(""), "")
        self.assertIsNone(imports.normalize_phone("12345"))
        self.assertIsNone(imports.normalize_phone("not a phone"))

    def test_dates_are_day_first(self):
        self.assertEqual(imports.parse_date("05/06/2015"), datetime.date(2015, 6, 5))
        self.assertEqual(imports.parse_date("2015-06-05"), datetime.date(2015, 6, 5))
        self.assertEqual(imports.parse_date("05.06.2015"), datetime.date(2015, 6, 5))
        with self.assertRaises(ValueError):
            imports.parse_date("June 5")

    def test_csv_cells_are_neutralised(self):
        for value in ("=1+1", "+cmd", "-2", "@SUM(A1)"):
            self.assertTrue(imports.neutralize_csv(value).startswith("'"))
        self.assertEqual(imports.neutralize_csv("Class 5"), "Class 5")


class DryRunTests(ImportFixture):
    def test_validation_changes_no_school_records(self):
        data = workbook([student_row("Asha", roll="1")], classes=[["Class 6", "B"]])
        batch = self.batch_for(data)
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)
        self.assertEqual(Student.objects.count(), 0)
        self.assertEqual(Applicant.objects.count(), 0)
        self.assertEqual(Guardian.objects.count(), 0)
        self.assertFalse(ClassGrade.objects.filter(name="Class 6").exists())
        self.assertEqual(batch.summary["students"], 1)
        self.assertEqual(batch.summary["classes_new"], 1)
        self.assertTrue(batch.payload)

    def test_unlisted_class_is_an_error_not_a_new_class(self):
        batch = self.batch_for(workbook([student_row("Asha", cls="Clas 5")]))
        self.assertEqual(batch.status, ImportBatch.Status.REJECTED)
        self.assertEqual(batch.payload, {})
        self.assertTrue(any("does not exist" in m for m in self.messages_of(batch)))

    def test_class_and_section_names_match_without_case(self):
        batch = self.batch_for(workbook([student_row("Asha", cls="class 5", sec="a")]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)
        self.assertEqual(batch.summary["classes_new"], 0)

    def test_row_errors_are_reported_without_personal_data(self):
        existing = Applicant.objects.create(full_name="Old", admission_status="ACCEPTED")
        student = existing.progress_to_student()
        student.set_admission_number("ADM-1")
        future = (business_today() + datetime.timedelta(days=5)).isoformat()
        rows = [
            student_row("Bhanu Prakash", adm="adm-1"),
            student_row("Chitra Devi", roll="3"),
            student_row("Deepa Rani", roll="3"),
            student_row("Eswar Rao", g1=("Lakshmi", "Aunt", "9876543210", "")),
            student_row("Farhan Ali", g1=("Imran", "Father", "12345", "")),
            student_row("Gita Sree", dob=future),
            student_row("=HYPERLINK(\"x\")"),
            student_row("", g1=("", "", "", "")),
        ]
        batch = self.batch_for(workbook(rows))
        self.assertEqual(batch.status, ImportBatch.Status.REJECTED)
        found = " | ".join(self.messages_of(batch))
        for expected in ("admission number", "Same roll number", "Use Father", "Phone number",
                         "future", "Formulas", "Full name is required"):
            self.assertIn(expected, found)
        for private in ("Bhanu", "Chitra", "Lakshmi", "9876543210", "Imran"):
            self.assertNotIn(private, found)

    def test_missing_required_column(self):
        header = [h for h in STUDENT_HEADER if h != "Class"]
        batch = self.batch_for(workbook([], student_header=header))
        self.assertIn("Required column is missing.", self.messages_of(batch))

    def test_empty_template_is_rejected(self):
        batch = self.batch_for(imports.template_workbook())
        self.assertEqual(batch.status, ImportBatch.Status.REJECTED)
        self.assertIn("The Students sheet has no rows to import.", self.messages_of(batch))

    def test_unreadable_files(self):
        with self.assertRaises(imports.ImportFileError):
            self.batch_for(b"not a zip file")
        response = self.upload(b"name,class\n", name="students.csv")
        self.assertContains(response, "Upload an Excel .xlsx workbook.")
        response = self.upload(b"garbage", name="students.xlsx")
        self.assertContains(response, "This is not an Excel .xlsx workbook.")
        self.assertEqual(ImportBatch.objects.count(), 0)

    def test_start_date_must_be_in_year_and_not_future(self):
        future = business_today() + datetime.timedelta(days=1)
        response = self.upload(workbook([student_row("Asha")]), start=future)
        self.assertContains(response, "cannot be in the future")
        before = self.year.start_date - datetime.timedelta(days=1)
        response = self.upload(workbook([student_row("Asha")]), start=before)
        self.assertContains(response, "must fall within the Academic Year")


class CommitTests(ImportFixture):
    def test_full_import_goes_through_applicant_progression(self):
        existing = Guardian.objects.create(full_name="Sita Devi", phone="98480 22338")
        rows = [
            student_row("Asha", dob="05/06/2015", adm="A-101", roll="1",
                        g2=("Sita Devi", "Mother", "+91 98480 22338", "")),
            student_row("Arjun", dob="2017-01-02", adm="A-102", roll="2",
                        g2=("sita devi", "Mother", "9848022338", "")),
            student_row("Kiran", cls="Class 6", sec="B", roll="1",
                        g1=("Meena", "Guardian", "", "meena@example.com")),
        ]
        batch = self.batch_for(workbook(rows, classes=[["Class 6", "B"]]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED, self.messages_of(batch))

        response = self.client.post(reverse("core:import-commit", args=[batch.pk]))
        self.assertRedirects(response, reverse("core:import-detail", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.COMMITTED)
        self.assertEqual(batch.payload, {})
        self.assertEqual(batch.summary["students"], 3)
        self.assertEqual(batch.finished_by, self.admin)

        self.assertEqual(Student.objects.count(), 3)
        for applicant in Applicant.objects.all():
            self.assertEqual(applicant.import_batch, batch)
            self.assertEqual(applicant.admission_status, Applicant.AdmissionStatus.ACCEPTED)
            self.assertTrue(hasattr(applicant, "student"))

        asha = Student.objects.get(full_name="Asha")
        self.assertEqual(asha.date_of_birth, datetime.date(2015, 6, 5))
        self.assertEqual(asha.admission_number, "A-101")
        enrollment = asha.current_enrollment
        self.assertEqual(enrollment.section, self.section_a)
        self.assertEqual(enrollment.start_date, self.start)
        self.assertEqual(enrollment.roll_number, 1)
        self.assertEqual(enrollment.academic_year, self.year)

        # Siblings share one father record; the mother matches the existing guardian.
        father = Guardian.objects.get(full_name="Ravi Kumar")
        self.assertEqual(father.phone, "+919876543210")
        self.assertEqual(father.student_links.count(), 2)
        self.assertEqual(Guardian.objects.filter(full_name__iexact="Sita Devi").count(), 1)
        self.assertEqual(existing.student_links.count(), 2)
        self.assertTrue(StudentGuardian.objects.filter(
            guardian=existing, relationship_type=RelationshipType.MOTHER).exists())
        self.assertEqual(ApplicantGuardian.objects.count(), 5)

        kiran = Student.objects.get(full_name="Kiran")
        self.assertEqual(kiran.current_enrollment.section.class_grade.name, "Class 6")
        self.assertEqual(kiran.current_enrollment.section.name, "B")

        event = SecurityEvent.objects.get(event_type=SecurityEvent.EventType.IMPORT_COMMITTED)
        self.assertEqual(event.actor, self.admin)
        self.assertEqual(event.detail["batch"], batch.pk)
        self.assertEqual(event.event_class, SecurityEvent.EventClass.HISTORY)

    def test_records_changed_after_check_fail_the_whole_batch(self):
        batch = self.batch_for(workbook([
            student_row("Asha", adm="A-1"), student_row("Arjun", adm="A-2"),
        ]))
        other = Applicant.objects.create(full_name="Other", admission_status="ACCEPTED")
        other.progress_to_student().set_admission_number("A-2")

        with self.assertRaises(imports.CommitError):
            imports.commit_batch(batch, user=self.admin)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.FAILED)
        self.assertEqual(batch.payload, {})
        self.assertEqual(Student.objects.count(), 1)
        self.assertFalse(Applicant.objects.filter(import_batch=batch).exists())

    def test_domain_failure_rolls_back_everything(self):
        batch = self.batch_for(workbook([student_row("Asha"), student_row("Arjun")]))
        original = Student.enroll
        calls = []

        def failing_enroll(student, **kwargs):
            calls.append(student)
            if len(calls) == 2:
                from django.core.exceptions import ValidationError
                raise ValidationError("boom")
            return original(student, **kwargs)

        Student.enroll = failing_enroll
        try:
            with self.assertRaises(imports.CommitError):
                imports.commit_batch(batch, user=self.admin)
        finally:
            Student.enroll = original
        self.assertEqual(Student.objects.count(), 0)
        self.assertEqual(Guardian.objects.count(), 0)
        self.assertEqual(AcademicEnrollment.objects.count(), 0)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.FAILED)

    def test_a_batch_commits_only_once(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        imports.commit_batch(batch, user=self.admin)
        with self.assertRaises(imports.CommitError):
            imports.commit_batch(batch, user=self.admin)
        self.assertEqual(Student.objects.count(), 1)

    def test_warnings_need_explicit_review(self):
        Guardian.objects.create(full_name="Someone Else", phone="9876543210")
        batch = self.batch_for(workbook([student_row("Asha")]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)
        self.assertEqual(batch.warning_count, 1)
        self.client.post(reverse("core:import-commit", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)
        self.client.post(reverse("core:import-commit", args=[batch.pk]),
                         {"reviewed_warnings": "yes"})
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.COMMITTED)
        self.assertEqual(Guardian.objects.filter(phone="+919876543210").count(), 1)

    def test_warnings_that_appear_after_the_check_need_review(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        self.assertEqual(batch.warning_count, 0)
        Guardian.objects.create(full_name="Someone Else", phone="9876543210")

        page = self.client.get(reverse("core:import-detail", args=[batch.pk]))
        self.assertContains(page, 'name="reviewed_warnings"')
        self.client.post(reverse("core:import-commit", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)
        self.assertEqual(Student.objects.count(), 0)

        self.client.post(reverse("core:import-commit", args=[batch.pk]),
                         {"reviewed_warnings": "yes"})
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.COMMITTED)

    def test_unexpected_missing_record_fails_the_batch_cleanly(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        original = imports._apply

        def missing(*args, **kwargs):
            raise Guardian.DoesNotExist

        imports._apply = missing
        try:
            with self.assertRaises(imports.CommitError):
                imports.commit_batch(batch, user=self.admin)
        finally:
            imports._apply = original
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.FAILED)

    def test_discard_and_expiry(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        self.client.post(reverse("core:import-discard", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.DISCARDED)
        self.assertEqual(batch.payload, {})

        stale = self.batch_for(workbook([student_row("Arjun")]))
        later = timezone.now() + imports.PENDING_LIFETIME + datetime.timedelta(minutes=1)
        self.assertEqual(imports.expire_stale_batches(now=later), 1)
        stale.refresh_from_db()
        self.assertEqual(stale.status, ImportBatch.Status.EXPIRED)
        with self.assertRaises(imports.CommitError):
            imports.commit_batch(stale, user=self.admin)
        self.assertEqual(Student.objects.count(), 0)


NO_GUARDIAN = ("", "", "", "")


class OptionalGuardianTests(ImportFixture):
    """A student may be imported with 0, 1 or 2 guardians (Phase 1 lifecycle allows none)."""

    def test_a_student_with_no_guardian_is_valid_but_warned(self):
        batch = self.batch_for(workbook([student_row("Asha", g1=NO_GUARDIAN)]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED, self.messages_of(batch))
        self.assertEqual(batch.error_count, 0)
        warnings = " | ".join(self.messages_of(batch, "WARNING"))
        self.assertIn("No guardian", warnings)
        self.assertNotIn("Asha", warnings)

    def test_committing_a_guardianless_student_creates_no_guardian_records(self):
        batch = self.batch_for(workbook([student_row("Asha", g1=NO_GUARDIAN)]))
        imports.commit_batch(batch, user=self.admin, warnings_reviewed=True)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.COMMITTED)
        asha = Student.objects.get(full_name="Asha")
        self.assertFalse(asha.guardian_links.exists())
        self.assertFalse(Guardian.objects.exists())
        self.assertFalse(ApplicantGuardian.objects.exists())
        self.assertEqual(asha.current_enrollment.section, self.section_a)

    def test_the_warning_must_be_reviewed_before_committing(self):
        batch = self.batch_for(workbook([student_row("Asha", g1=NO_GUARDIAN)]))
        with self.assertRaises(imports.CommitError):
            imports.commit_batch(batch, user=self.admin)
        self.assertFalse(Student.objects.exists())

    def test_guardian_two_alone_is_imported(self):
        batch = self.batch_for(workbook([student_row(
            "Asha", g1=NO_GUARDIAN, g2=("Sita Devi", "Mother", "9848022338", ""))]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED, self.messages_of(batch))
        self.assertNotIn("No guardian", " | ".join(self.messages_of(batch, "WARNING")))
        imports.commit_batch(batch, user=self.admin)
        asha = Student.objects.get(full_name="Asha")
        self.assertEqual(asha.guardian_links.get().guardian.full_name, "Sita Devi")

    def test_one_and_two_guardians_still_work(self):
        batch = self.batch_for(workbook([
            student_row("Asha"),
            student_row("Arjun", g2=("Sita Devi", "Mother", "9848022338", "")),
        ]))
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED, self.messages_of(batch))
        imports.commit_batch(batch, user=self.admin)
        self.assertEqual(Student.objects.get(full_name="Asha").guardian_links.count(), 1)
        self.assertEqual(Student.objects.get(full_name="Arjun").guardian_links.count(), 2)

    def test_a_partly_filled_guardian_still_needs_name_and_relationship(self):
        no_name = self.batch_for(workbook([student_row("Asha", g1=("", "", "9876543210", ""))]))
        self.assertEqual(no_name.status, ImportBatch.Status.REJECTED)
        self.assertIn("Guardian 1 name is required.", self.messages_of(no_name))

        no_relationship = self.batch_for(workbook([student_row(
            "Asha", g1=("Ravi Kumar", "", "9876543210", ""))]))
        self.assertEqual(no_relationship.status, ImportBatch.Status.REJECTED)
        self.assertTrue(any("Use Father" in m for m in self.messages_of(no_relationship)))

        bad_second = self.batch_for(workbook([student_row(
            "Asha", g2=("", "Mother", "", ""))]))
        self.assertIn("Guardian 2 name is required.", self.messages_of(bad_second))

    def test_the_template_marks_guardians_as_optional(self):
        required = {label for _, label, needed in imports.STUDENT_COLUMNS if needed}
        self.assertEqual(required, {"Full name", "Class", "Section"})


class PayloadRetentionTests(ImportFixture):
    """Parsed rows must not outlive PENDING_LIFETIME, even if nobody calls an import action."""

    def after_lifetime(self):
        later = timezone.now() + imports.PENDING_LIFETIME + datetime.timedelta(minutes=1)
        # Patch the name inside core.imports only; a global clock jump would
        # also expire the test client's session.
        return mock.patch("core.imports.timezone", now=lambda: later)

    def test_opening_an_old_batch_expires_it_and_clears_the_payload(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        self.assertTrue(batch.payload)
        with self.after_lifetime():
            response = self.client.get(reverse("core:import-detail", args=[batch.pk]))
        self.assertEqual(response.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.EXPIRED)
        self.assertEqual(batch.payload, {})
        self.assertNotContains(response, "Asha")

    def test_discarding_an_old_batch_leaves_no_payload(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        with self.after_lifetime():
            self.client.post(reverse("core:import-discard", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual(batch.payload, {})

    def test_expire_command_clears_old_batches_and_keeps_fresh_ones(self):
        old = self.batch_for(workbook([student_row("Asha")]))
        with self.after_lifetime():
            call_command("expire_import_batches", stdout=StringIO())
        old.refresh_from_db()
        self.assertEqual(old.status, ImportBatch.Status.EXPIRED)
        self.assertEqual(old.payload, {})

        fresh = self.batch_for(workbook([student_row("Arjun")]))
        call_command("expire_import_batches", stdout=StringIO())
        fresh.refresh_from_db()
        self.assertEqual(fresh.status, ImportBatch.Status.VALIDATED)
        self.assertTrue(fresh.payload)


class HistoryGuardTests(ImportFixture):
    def test_batches_and_row_results_are_history(self):
        rejected = self.batch_for(workbook([student_row("Asha", cls="Nope")]))
        result = rejected.row_results.first()
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportBatch.objects.filter(pk=rejected.pk).delete()
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportBatch.objects.filter(pk=rejected.pk).update(status="COMMITTED")
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportRowResult.objects.filter(pk=result.pk).update(message="changed")
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportRowResult.objects.filter(pk=result.pk).delete()

        pending = self.batch_for(workbook([student_row("Asha")]))
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportBatch.objects.filter(pk=pending.pk).update(file_name="other.xlsx")
        imports.commit_batch(pending, user=self.admin)
        with self.assertRaises(DatabaseError), transaction.atomic():
            ImportBatch.objects.filter(pk=pending.pk).update(status="DISCARDED")


class ImportAuthorizationTests(ImportFixture):
    def test_only_administrators_reach_import_pages(self):
        batch = self.batch_for(workbook([student_row("Asha")]))
        urls = [
            reverse("core:import-list"),
            reverse("core:import-upload"),
            reverse("core:import-template"),
            reverse("core:import-detail", args=[batch.pk]),
            reverse("core:import-issues-csv", args=[batch.pk]),
        ]
        User.objects.create_user(username="teacher", password="pass-12345")
        other = self.client_class()
        other.login(username="teacher", password="pass-12345")
        anonymous = self.client_class()
        for url in urls:
            self.assertEqual(other.get(url).status_code, 403, url)
            self.assertEqual(anonymous.get(url).status_code, 302, url)
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for name in ("core:import-commit", "core:import-discard"):
            url = reverse(name, args=[batch.pk])
            self.assertEqual(other.post(url).status_code, 403)
            self.assertEqual(self.client.get(url).status_code, 405)
        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.VALIDATED)

    def test_import_link_in_office_navigation(self):
        page = self.client.get(reverse("core:import-list"))
        self.assertContains(page, f'href="{reverse("core:import-list")}"')
        clerk = User.objects.create_user(username="clerk", password="pass-12345")
        clerk.user_permissions.add(Permission.objects.get(codename="view_student"))
        labels = [link["label"] for group in office_nav(clerk, "") for link in group["links"]]
        self.assertEqual(labels, ["Students"])

    def test_upload_flow_and_downloads(self):
        response = self.client.get(reverse("core:import-template"))
        book = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertIn("Students", book.sheetnames)
        self.assertIn("Classes", book.sheetnames)

        response = self.upload(workbook([student_row("Asha", cls="Nope")]))
        batch = ImportBatch.objects.get()
        self.assertRedirects(response, reverse("core:import-detail", args=[batch.pk]))
        page = self.client.get(reverse("core:import-detail", args=[batch.pk]))
        self.assertContains(page, "does not exist")
        self.assertNotContains(page, "Confirm import")
        csv_response = self.client.get(reverse("core:import-issues-csv", args=[batch.pk]))
        self.assertIn(b"does not exist", csv_response.content)
        # Holds student/guardian data: a shared browser must not keep a copy (audit 18 ERR-03).
        self.assertIn("no-store", csv_response["Cache-Control"])
        self.assertIn("private", csv_response["Cache-Control"])

        self.upload(workbook([student_row("Asha")]))
        pending = ImportBatch.objects.filter(status="VALIDATED").get()
        page = self.client.get(reverse("core:import-detail", args=[pending.pk]))
        self.assertContains(page, "Confirm import")
        self.assertContains(page, "Class 5 - A")


def class_rows(*pairs):
    """Parsed Classes sheet rows (sheet row 2 onwards), as `_read_sheet` hands them over."""
    return [[number, {"class": cls, "section": sec}] for number, (cls, sec) in enumerate(pairs, 2)]


def student_record(name="", *, dob="", adm="", cls="Class 5", sec="A", roll="", g1=None, g2=None):
    """A parsed Students row; guardians are (name, relationship, phone, email)."""
    values = {"full_name": name, "date_of_birth": dob, "admission_number": adm,
              "class": cls, "section": sec, "roll_number": roll}
    for number, guardian in ((1, g1), (2, g2)):
        for key, value in zip(("name", "relationship", "phone", "email"), guardian or ("",) * 4, strict=True):
            values[f"guardian{number}_{key}"] = value
    return values


class ValidateBehaviourTests(ImportFixture):
    """Pins `imports.validate` exactly: every issue in order, and the whole plan.

    Written against the code before `validate` was split into smaller pieces; it must keep
    passing unchanged. Names, numbers and dates are made up.
    """

    def setUp(self):
        super().setUp()
        archived = {"archived_at": timezone.now(), "archived_by": self.admin}
        self.section_b = Section.objects.create(class_grade=self.class5, name="B")
        Section.objects.filter(pk=self.section_b.pk).update(**archived)
        class7 = ClassGrade.objects.create(name="Class 7")
        Section.objects.create(class_grade=class7, name="A")
        ClassGrade.objects.filter(pk=class7.pk).update(**archived)
        ClassGrade.objects.create(name="Class 8")
        old = Applicant.objects.create(full_name="Old Pupil", admission_status="ACCEPTED")
        student = old.progress_to_student()
        student.date_of_birth = datetime.date(2012, 2, 2)
        student.save()
        student.set_admission_number("OLD-1")
        AcademicEnrollment.objects.create(
            student=student, academic_year=self.year, class_grade=self.class5,
            section=self.section_a, start_date=self.start, roll_number=9)
        self.meera = Guardian.objects.create(full_name="Meera Existing", phone="9876500001")

    def run_validate(self, sheets, start=None):
        plan, issues = imports.validate(sheets, self.year, start or self.start)
        found = [(i.sheet, i.row, i.column, i.level, i.message) for i in issues]
        return plan, found

    def test_a_messy_classes_sheet(self):
        classes = class_rows(
            ("", "X"), ("Class 6", ""), ("", ""), ("C" * 101, "A"), ("Class 6", "B"),
            ("class  6", "b"), ("Class 6", "C"), ("Class 7", "A"), ("Class 5", "B"),
            ("Class 8", "D"), ("Class 5", "A"), ("Class 5", "a"),
        )
        plan, found = self.run_validate({"Classes": classes, "Students": []})
        self.assertEqual(found, [
            ("Classes", 2, "Class", "ERROR", "Class is required."),
            ("Classes", 3, "Section", "ERROR", "Section is required."),
            ("Classes", 4, "Class", "ERROR", "Class is required."),
            ("Classes", 4, "Section", "ERROR", "Section is required."),
            ("Classes", 5, "", "ERROR", "Class and Section names are limited to 100 characters."),
            ("Classes", 7, "", "WARNING", "This Class and Section is listed twice."),
            ("Classes", 9, "", "ERROR",
                "This Class and Section is archived. Restore it first or use another."),
            ("Classes", 10, "", "ERROR",
                "This Class and Section is archived. Restore it first or use another."),
            ("Classes", 13, "", "WARNING", "This Class and Section is listed twice."),
            ("Students", None, "", "ERROR", "The Students sheet has no rows to import."),
        ])
        # Only the listed pairs that may be created; "Class 5" "A" already exists.
        self.assertEqual(plan.classes, ["Class 6"])
        self.assertEqual(plan.sections, [("class 6", "B"), ("class 6", "C"), ("class 8", "D")])
        self.assertEqual(plan.guardians, [])
        self.assertEqual(plan.students, [])

    def test_a_messy_students_sheet(self):
        future = (business_today() + datetime.timedelta(days=3)).isoformat()
        rows = [
            [2, student_record("Asha Test", dob="2013-01-05", adm="N-1", roll="1",
                               g1=("Ravi Kumar", "Father", "9876543210", ""))],
            [3, student_record("Arun Test", dob="05/02/2014", adm="n-2", roll="2",
                               g1=("ravi  kumar", "father", "98765 43210", ""),
                               g2=("Meera Existing", "Mother", "+91 98765 00001", "m@example.com"))],
            [4, student_record("", dob="31/02/2012", adm="bad adm!", cls="", roll="abc",
                               g1=("", "Aunt", "123", "nope"),
                               g2=("G" * 256, "Father", "9876500002", ""))],
            [5, student_record("A" * 256, dob=future, adm="old-1", sec="Z", roll="1",
                               g1=("Solo Guardian", "Other", "", ""))],
            [6, student_record("Zoe \u00d1", adm="N-1", sec="B", roll="5",
                               g1=("Ravi Kumar", "Father", "9876543210", ""))],
            [7, student_record("Asha Test", dob="2013-01-05", roll="1")],
            [8, student_record("asha  test", cls="Class 6", sec="B", roll="1")],
            [9, student_record("Old Pupil", dob="2012-02-02", roll="9",
                               g1=("Ravi Kumar", "Father", "9876543210", ""),
                               g2=("ravi kumar", "Mother", "09876543210", ""))],
            [10, student_record("Priya Test", cls="Class 8", sec="D",
                                g1=("Sita Other", "Mother", "9876500001", ""),
                                g2=("Ravi", "Other", "", "R@Example.com"))],
            [11, student_record("Lone Row", sec="")],
            [12, student_record("Max Roll", roll="40000")],
            [13, student_record("Zero Roll", roll="0",
                                g1=("Ravi Kumar", "Father", "9876543210", ""))],
            [14, student_record("Dee Test", dob="2015-05-05", roll="3",
                                g2=("Eve", "Guardian", "", "eve@example.com"))],
            # A row that fails still registers its roll number, admission number and name.
            [15, student_record("Kai Test", sec="B", roll="5")],
            [16, student_record("Zed Test", adm="F-1", roll="abc")],
            [17, student_record("Yan Test", adm="f-1")],
            [18, student_record("A" * 256)],
        ]
        classes = class_rows(("Class 6", "B"), ("Class 8", "D"))
        plan, found = self.run_validate({"Classes": classes, "Students": rows})
        self.assertEqual(found, [
            ("Students", 4, "Full name", "ERROR", "Full name is required."),
            ("Students", 4, "Date of birth", "ERROR", "Use a date cell, YYYY-MM-DD or DD/MM/YYYY."),
            ("Students", 4, "Admission number", "ERROR",
                "Use letters, digits, slash, dot, underscore or hyphen (up to 30)."),
            ("Students", 4, "Class", "ERROR", "Class and Section are required."),
            ("Students", 4, "Roll number", "ERROR", "Roll number must be a positive whole number."),
            ("Students", 4, "Guardian 1 name", "ERROR", "Guardian 1 name is required."),
            ("Students", 4, "Guardian 1 relationship", "ERROR",
                "Use Father, Mother, Guardian, Grandparent or Other."),
            ("Students", 4, "Guardian 1 phone", "ERROR",
                "Phone number not recognised; use a 10-digit mobile or +country code."),
            ("Students", 4, "Guardian 1 email", "ERROR", "Email address is not valid."),
            ("Students", 4, "Guardian 2 name", "ERROR", "Name is longer than 255 characters."),
            ("Students", 5, "Full name", "ERROR", "Full name is longer than 255 characters."),
            ("Students", 5, "Date of birth", "ERROR", "Date of birth cannot be in the future."),
            ("Students", 5, "Admission number", "ERROR",
                "Another Student already has this admission number."),
            ("Students", 5, "Section", "ERROR",
                "This Class and Section does not exist. Create it first or list it on the Classes sheet."),
            ("Students", 5, "Guardian 1 phone", "WARNING",
                "No phone or email: this guardian cannot be matched to siblings or receive messages."),
            ("Students", 6, "Full name", "ERROR",
                "Enter the name in English (Latin letters) only."),
            ("Students", 6, "Admission number", "ERROR", "Same admission number as row 2."),
            ("Students", 6, "Section", "ERROR",
                "This Class and Section is archived. Restore it first or use another."),
            ("Students", 7, "Roll number", "ERROR", "Same roll number and Section as row 2."),
            ("Students", 7, "Full name", "WARNING", "Same name and date of birth as row 2."),
            ("Students", 8, "Guardian 1 name", "WARNING",
                "No guardian listed: this student will have no guardian, so no portal access or messages until one is added."),
            ("Students", 8, "Full name", "WARNING", "Same name as row 2."),
            ("Students", 9, "Roll number", "ERROR",
                "This roll number is already used in this Section for this Academic Year."),
            ("Students", 9, "Guardian 2 name", "ERROR",
                "The same guardian is listed twice for this student."),
            ("Students", 9, "Full name", "WARNING",
                "A Student with the same name and date of birth already exists. Check this is not a duplicate."),
            ("Students", 10, "Guardian 1 phone", "WARNING",
                "This phone belongs to an existing guardian with a different name; a new guardian record will be created. Check before importing."),
            ("Students", 11, "Section", "ERROR", "Class and Section are required."),
            ("Students", 12, "Roll number", "ERROR",
                "Roll number must be a positive whole number."),
            ("Students", 13, "Roll number", "ERROR",
                "Roll number must be a positive whole number."),
            ("Students", 15, "Section", "ERROR",
                "This Class and Section is archived. Restore it first or use another."),
            ("Students", 15, "Roll number", "ERROR", "Same roll number and Section as row 6."),
            ("Students", 16, "Roll number", "ERROR",
                "Roll number must be a positive whole number."),
            ("Students", 17, "Admission number", "ERROR", "Same admission number as row 16."),
            ("Students", 18, "Full name", "ERROR", "Full name is longer than 255 characters."),
            ("Students", 18, "Full name", "WARNING", "Same name as row 5."),
        ])
        self.assertEqual(plan.classes, ["Class 6"])
        self.assertEqual(plan.sections, [("class 6", "B"), ("class 8", "D")])
        # A failing row still adds its guardians (rows 5 and 14 show it), and a guardian
        # shared by several rows is listed once (Ravi Kumar, rows 2 and 3).
        self.assertEqual(plan.guardians, [
            {"full_name": "Ravi Kumar", "phone": "+919876543210", "email": "",
             "existing_id": None, "first_row": 2},
            {"full_name": "Meera Existing", "phone": "+919876500001", "email": "m@example.com",
             "existing_id": self.meera.pk, "first_row": 3},
            {"full_name": "Solo Guardian", "phone": "", "email": "",
             "existing_id": None, "first_row": 5},
            {"full_name": "Sita Other", "phone": "+919876500001", "email": "",
             "existing_id": None, "first_row": 10},
            {"full_name": "Ravi", "phone": "", "email": "R@Example.com",
             "existing_id": None, "first_row": 10},
            {"full_name": "Eve", "phone": "", "email": "eve@example.com",
             "existing_id": None, "first_row": 14},
        ])
        new_b = ("new", "class 6", "b")
        new_d = ("new", "class 8", "d")
        self.assertEqual(plan.students, [
            {"row": 2, "placement": "Class 5 - A", "full_name": "Asha Test",
             "date_of_birth": datetime.date(2013, 1, 5), "admission_number": "N-1",
             "section": self.section_a, "roll_number": 1,
             "links": [{"guardian": 0, "relationship": "FATHER"}]},
            {"row": 3, "placement": "Class 5 - A", "full_name": "Arun Test",
             "date_of_birth": datetime.date(2014, 2, 5), "admission_number": "n-2",
             "section": self.section_a, "roll_number": 2,
             "links": [{"guardian": 0, "relationship": "FATHER"},
                       {"guardian": 1, "relationship": "MOTHER"}]},
            {"row": 8, "placement": "Class 6 - B (new)", "full_name": "asha  test",
             "date_of_birth": None, "admission_number": None,
             "section": new_b, "roll_number": 1, "links": []},
            {"row": 10, "placement": "Class 8 - D (new)", "full_name": "Priya Test",
             "date_of_birth": None, "admission_number": None,
             "section": new_d, "roll_number": None,
             "links": [{"guardian": 3, "relationship": "MOTHER"},
                       {"guardian": 4, "relationship": "OTHER"}]},
            {"row": 14, "placement": "Class 5 - A", "full_name": "Dee Test",
             "date_of_birth": datetime.date(2015, 5, 5), "admission_number": None,
             "section": self.section_a, "roll_number": 3,
             "links": [{"guardian": 5, "relationship": "GUARDIAN"}]},
        ])

    def test_batch_dates_and_an_empty_students_sheet(self):
        far = business_today() + datetime.timedelta(days=1000)
        for start in (far, far.isoformat()):
            with self.subTest(start=start):
                plan, found = self.run_validate({}, start=start)
                self.assertEqual(found, [
                    ("Batch", None, "", "ERROR", "The enrollment start date is outside the Academic Year."),
                    ("Batch", None, "", "ERROR", "The enrollment start date cannot be in the future."),
                    ("Students", None, "", "ERROR", "The Students sheet has no rows to import."),
                ])
                self.assertEqual((plan.classes, plan.sections, plan.guardians, plan.students),
                                 ([], [], [], []))


class GuardianEmailLengthTests(ImportFixture):
    """The column holds 254 characters; a longer address must fail the check, not the commit."""

    def email_of(self, length):
        domain = "@example.com"
        return "a" * (length - len(domain)) + domain

    def batch_with_email(self, email):
        return self.batch_for(workbook([student_row("Asha", g1=("Ravi", "Father", "", email))]))

    def test_254_characters_are_imported(self):
        email = self.email_of(254)
        imports.commit_batch(self.batch_with_email(email), user=self.admin)
        self.assertEqual(Guardian.objects.get().email, email)

    def test_255_characters_are_a_row_error(self):
        batch = self.batch_with_email(self.email_of(255))
        self.assertEqual(batch.status, ImportBatch.Status.REJECTED)
        self.assertEqual(self.messages_of(batch), ["Email is longer than 254 characters."])


class RowLimitTests(ImportFixture):
    """The whole commit runs in one web request, so a file is limited to 300 students."""

    def parse(self, count):
        rows = [student_row(f"Student {n}") for n in range(count)]
        sheets, issues = imports.read_workbook(workbook(rows))
        return len(sheets["Students"]), [issue.message for issue in issues]

    def test_300_rows_are_accepted(self):
        self.assertEqual(self.parse(300), (300, []))

    def test_301_rows_are_refused_and_the_message_says_to_split(self):
        self.assertEqual(self.parse(301), (300, [
            "Too many rows; at most 300 are allowed per import. "
            "Split the file into smaller files."]))

    def test_upload_page_and_template_state_the_limit_from_the_constant(self):
        with mock.patch.object(imports, "MAX_STUDENT_ROWS", 123):
            page = self.client.get(reverse("core:import-upload"))
            book = openpyxl.load_workbook(io.BytesIO(imports.template_workbook()))
        sheet = " ".join(str(row[0].value or "") for row in book["Instructions"].iter_rows())
        for text in (" ".join(page.content.decode().split()), sheet):
            self.assertIn("At most 123 students per file.", text)
            self.assertIn("Split a larger school into several files.", text)
            self.assertIn("keep brothers and sisters in the same file", text)
            self.assertIn("never matched to an existing guardian", text)
            self.assertIn("neither phone nor email is added separately for each student", text)
            self.assertNotIn("always added as a new record", text)
        self.assertIn("shared only within one file (same email and name) and is never",
                      " ".join(page.content.decode().split()))


class GuardianAcrossFilesTests(ImportFixture):
    """Pins what the instructions say about splitting a school into several files."""

    def import_files(self, guardian):
        for names in (("Asha", "Bina"), ("Chetan",)):
            batch = self.batch_for(workbook([student_row(n, g1=guardian) for n in names]))
            imports.commit_batch(batch, user=self.admin, warnings_reviewed=True)

    def test_a_guardian_with_a_phone_is_reused_by_a_second_file(self):
        self.import_files(("Ravi", "Father", "9876543210", ""))
        self.assertEqual(Guardian.objects.count(), 1)

    def test_an_email_only_guardian_is_shared_within_a_file_but_not_across_files(self):
        self.import_files(("Ravi", "Father", "", "ravi@example.com"))
        self.assertEqual(
            sorted(g.student_links.count() for g in Guardian.objects.all()), [1, 2])

    def test_a_guardian_with_no_phone_or_email_is_never_shared(self):
        self.import_files(("Ravi", "Father", "", ""))
        self.assertEqual(Guardian.objects.count(), 3)


class DamagedSheetTests(ImportFixture):
    """Sheets are parsed lazily, after the workbook opens: a damaged one must not be a 500."""

    def damaged(self, edit):
        source = zipfile.ZipFile(io.BytesIO(workbook([student_row("Asha", roll="7777")])))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    changed = edit(data)
                    self.assertNotEqual(changed, data)
                    data = changed
                target.writestr(name, data)
        return output.getvalue()

    def assert_refused(self, data):
        response = self.upload(data)
        self.assertEqual(response.status_code, 200)
        self.assertFormError(response.context["form"], "file", "The workbook could not be read.")
        self.assertFalse(ImportBatch.objects.exists())
        self.assertNotIn("1" * 50, response.content.decode())

    def test_a_number_cell_with_5000_digits(self):
        self.assert_refused(self.damaged(lambda xml: xml.replace(
            b"</row></sheetData>",
            b'<c r="Z2" t="n"><v>' + b"1" * 5000 + b"</v></c></row></sheetData>")))

    def test_sheet_xml_that_is_cut_off(self):
        self.assert_refused(self.damaged(lambda xml: xml[: xml.index(b"</row>")]))

    def test_a_shared_string_that_does_not_exist(self):
        self.assert_refused(self.damaged(lambda xml: xml.replace(
            b"</row></sheetData>",
            b'<c r="Z2" t="s"><v>999</v></c></row></sheetData>')))

    # Damage to the compressed bytes themselves. The sheet has to be large: a small one is read
    # whole while the workbook opens, where every error was already caught.

    def large_sheet_parts(self):
        rows = [student_row(f"Student {n}", roll=str(n + 1)) for n in range(300)]
        source = zipfile.ZipFile(io.BytesIO(workbook(rows)))
        return [(name, source.read(name)) for name in source.namelist()]

    def test_a_sheet_that_fails_its_checksum(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as target:  # stored, so a byte can be changed
            for name, data in self.large_sheet_parts():
                target.writestr(name, data)
                if name == "xl/worksheets/sheet1.xml":
                    sheet = data
        changed = sheet.replace(b"Student 299", b"Student 298")
        self.assertNotEqual(changed, sheet)
        self.assert_refused(output.getvalue().replace(sheet, changed))

    def test_a_sheet_whose_compressed_data_is_invalid(self):
        class Compressor:  # a good deflate block for most of the sheet, then an invalid one
            data = b""

            def compress(self, data):
                self.data += data
                return b""

            def flush(self):
                good = zlib.compressobj(wbits=-15)
                return (good.compress(self.data[: len(self.data) * 9 // 10])
                        + good.flush(zlib.Z_FULL_FLUSH) + b"\x07")

        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for name, data in self.large_sheet_parts():
                if name == "xl/worksheets/sheet1.xml":
                    with mock.patch("zipfile._get_compressor", lambda *args: Compressor()):
                        target.writestr(name, data)
                else:
                    target.writestr(name, data)
        self.assert_refused(output.getvalue())

