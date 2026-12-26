"""Fee heads and structures (ADR 0030, docs/PHASE_3_FEES_PLAN.md)."""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from core import guardian_accounts as ga
from core.models import (
    TEACHERS_GROUP_NAME,
    AcademicYear,
    ClassGrade,
    Guardian,
    GuardianAccount,
)
from fees import services
from fees.models import FeeHead, FeeStructure, FeeStructureLine

User = get_user_model()
PASSWORD = "a-long-test-password-1"


def login_in(username, *groups):
    user = User.objects.create_user(username=username, password=PASSWORD)
    user.groups.add(*[Group.objects.get_or_create(name=name)[0] for name in groups])
    return user


@override_settings(FEES_ENABLED=True)
class FeeCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = login_in("fees-admin", "School Administrators", "Fees Administrators")
        cls.year = AcademicYear.objects.create(
            name="2026-27", start_date=date(2026, 6, 1), end_date=date(2027, 4, 30)
        )
        cls.grade = ClassGrade.objects.create(name="Grade 5", display_order=5)
        cls.head = FeeHead.objects.create(name="Tuition")

    def draft(self):
        return FeeStructure.objects.create(
            academic_year=self.year, class_grade=self.grade, created_by=self.admin
        )

    def charge(self, structure, **changes):
        values = {"head": self.head, "instalment_name": "Term 1",
                  "due_date": date(2026, 6, 10), "amount": Decimal("5000.00")}
        values.update(changes)
        return services.add_line(structure.pk, **values)

    def active(self):
        structure = self.draft()
        self.charge(structure)
        return services.activate(structure.pk, self.admin)


class RuleTests(FeeCase):
    def test_a_draft_is_activated_then_retired_with_who_and_when(self):
        structure = self.active()
        self.assertEqual(structure.status, "ACTIVE")
        self.assertEqual(structure.activated_by, self.admin)
        structure = services.retire(structure.pk, self.admin)
        self.assertEqual(structure.status, "RETIRED")
        self.assertIsNotNone(structure.retired_at)

    def test_an_empty_draft_cannot_be_activated(self):
        with self.assertRaisesMessage(ValidationError, "at least one charge"):
            services.activate(self.draft().pk, self.admin)

    def test_only_one_active_structure_per_year_and_class(self):
        first = self.active()
        second = self.draft()
        self.charge(second)
        with self.assertRaisesMessage(ValidationError, "already has an active structure"):
            services.activate(second.pk, self.admin)
        services.retire(first.pk, self.admin)
        self.assertEqual(services.activate(second.pk, self.admin).status, "ACTIVE")

    def test_active_and_retired_structures_take_no_changes(self):
        structure = self.active()
        line = structure.lines.get()
        for state in ("ACTIVE", "RETIRED"):
            with self.subTest(state):
                with self.assertRaisesMessage(ValidationError, "Only a draft"):
                    self.charge(structure, instalment_name="Term 2")
                with self.assertRaisesMessage(ValidationError, "Only a draft"):
                    services.remove_line(structure.pk, line.pk)
                with self.assertRaisesMessage(ValidationError, "Only a draft"):
                    services.activate(structure.pk, self.admin)
            if state == "ACTIVE":
                services.retire(structure.pk, self.admin)

    def test_the_database_itself_refuses_to_rewrite_history(self):
        structure = self.active()
        line = structure.lines.get()
        other = ClassGrade.objects.create(name="Grade 6", display_order=6)
        rows = FeeStructure.objects.filter(pk=structure.pk)
        lines = FeeStructureLine.objects.filter(pk=line.pk)
        attempts = {
            "back to draft": lambda: rows.update(status="DRAFT"),
            "another class": lambda: rows.update(class_grade=other),
            "retire and move": lambda: rows.update(status="RETIRED", class_grade=other),
            "delete structure": lambda: rows.delete(),
            "change amount": lambda: lines.update(amount=Decimal("1.00")),
            "delete charge": lambda: lines.delete(),
            "add charge": lambda: FeeStructureLine.objects.create(
                structure=structure, head=self.head, instalment_name="Term 2",
                due_date=date(2026, 9, 10), amount=Decimal("10.00")),
            "start as active": lambda: FeeStructure.objects.create(
                academic_year=self.year, class_grade=other, status="ACTIVE",
                created_by=self.admin),
        }
        for label, attempt in attempts.items():
            with self.subTest(label), self.assertRaises(IntegrityError), transaction.atomic():
                attempt()
        line.refresh_from_db()
        self.assertEqual(line.amount, Decimal("5000.00"))

    def test_retiring_compares_empty_columns_too(self):
        """A row activated by raw SQL has no activator; it can retire, and only retire."""
        structure = self.draft()
        rows = FeeStructure.objects.filter(pk=structure.pk)
        rows.update(status="ACTIVE")
        for change in ({"activated_by": self.admin}, {"activated_at": "2026-06-01T00:00:00Z"}):
            with self.subTest(change), self.assertRaises(IntegrityError), transaction.atomic():
                rows.update(status="RETIRED", **change)
        self.assertEqual(rows.update(status="RETIRED"), 1)

    def test_a_head_is_renamed_only_while_drafts_alone_use_it(self):
        self.charge(self.draft())
        self.assertEqual(services.rename_head(self.head.pk, "Tuition fee").name, "Tuition fee")
        self.head.refresh_from_db()
        structure = self.active()
        for state in ("ACTIVE", "RETIRED"):
            with self.subTest(state):
                with self.assertRaisesMessage(ValidationError, "cannot be renamed"):
                    services.rename_head(self.head.pk, "Something else")
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeeHead.objects.filter(pk=self.head.pk).update(name="Something else")
            if state == "ACTIVE":
                services.retire(structure.pk, self.admin)
        services.archive_head(self.head, self.admin)  # archiving is still allowed

    def test_an_unexpected_database_error_is_not_reported_as_a_duplicate(self):
        structure = self.draft()
        self.charge(structure)
        with mock.patch.object(FeeStructure, "save", side_effect=IntegrityError("other")):
            with self.assertRaisesMessage(IntegrityError, "other"):
                services.activate(structure.pk, self.admin)

    def test_a_charge_cannot_be_moved_from_a_draft_to_an_active_structure(self):
        active = self.active()
        draft = self.draft()
        line = self.charge(draft, instalment_name="Term 2")
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeeStructureLine.objects.filter(pk=line.pk).update(structure=active)

    def test_amount_must_be_above_zero(self):
        structure = self.draft()
        for amount in (Decimal("0.00"), Decimal("-1.00")):
            with self.subTest(amount), self.assertRaises(ValidationError):
                self.charge(structure, amount=amount)
        self.assertFalse(structure.lines.exists())

    def test_a_head_appears_once_in_an_instalment_whatever_the_capitals(self):
        structure = self.draft()
        self.charge(structure)
        with self.assertRaisesMessage(ValidationError, "already in that instalment"):
            self.charge(structure, instalment_name="term 1")

    def test_the_charges_of_one_instalment_share_one_due_date(self):
        structure = self.draft()
        self.charge(structure)
        exam = FeeHead.objects.create(name="Exam fee")
        with self.assertRaisesMessage(ValidationError, "share one due date"):
            self.charge(structure, head=exam, instalment_name="term 1",
                        due_date=date(2026, 6, 20))
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeeStructureLine.objects.create(
                structure=structure, head=exam, instalment_name="Term 1",
                due_date=date(2026, 6, 20), amount=Decimal("10.00"))
        second = self.charge(structure, head=exam)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeeStructureLine.objects.filter(pk=second.pk).update(due_date=date(2026, 6, 20))
        self.charge(structure, instalment_name="Term 2", due_date=date(2026, 9, 10))

    def test_a_due_date_must_fall_in_the_academic_year(self):
        structure = self.draft()
        for outside in (date(1999, 1, 1), date(2026, 5, 31), date(2027, 5, 1)):
            with self.subTest(due_date=outside):
                with self.assertRaisesMessage(ValidationError, "01 Jun 2026 to 30 Apr 2027"):
                    self.charge(structure, due_date=outside)
        self.charge(structure, instalment_name="First day", due_date=self.year.start_date)
        self.charge(structure, instalment_name="Last day", due_date=self.year.end_date)
        self.assertEqual(structure.lines.count(), 2)

    def test_a_draft_holding_a_date_outside_the_year_cannot_be_activated(self):
        structure = self.draft()
        FeeStructureLine.objects.create(
            structure=structure, head=self.head, instalment_name="Old",
            due_date=date(1999, 1, 1), amount=Decimal("10.00"))
        with self.assertRaisesMessage(ValidationError, "Old is due on 01 Jan 1999"):
            services.activate(structure.pk, self.admin)

    def test_head_names_are_unique_whatever_the_capitals(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeeHead.objects.create(name="TUITION")

    def test_an_archived_head_is_not_added_or_activated(self):
        structure = self.draft()
        self.charge(structure)
        services.archive_head(self.head, self.admin)
        with self.assertRaisesMessage(ValidationError, "archived"):
            self.charge(structure, instalment_name="Term 2")
        with self.assertRaisesMessage(ValidationError, "archived"):
            services.activate(structure.pk, self.admin)

    def test_no_fee_model_is_in_the_django_admin(self):
        self.assertFalse([m for m in admin.site._registry if m._meta.app_label == "fees"])


class PageTests(FeeCase):
    def routes(self):
        structure = self.draft()
        line = self.charge(structure)
        gets = [
            reverse("fees:head-list"), reverse("fees:head-create"),
            reverse("fees:head-update", args=[self.head.pk]),
            reverse("fees:head-archive", args=[self.head.pk]),
            reverse("fees:structure-list"), reverse("fees:structure-create"),
            reverse("fees:structure-detail", args=[structure.pk]),
            reverse("fees:structure-activate", args=[structure.pk]),
            reverse("fees:structure-retire", args=[structure.pk]),
        ]
        posts = [
            reverse("fees:head-restore", args=[self.head.pk]),
            reverse("fees:line-add", args=[structure.pk]),
            reverse("fees:line-remove", args=[line.pk]),
        ]
        return gets, posts

    def assert_every_route(self, status):
        gets, posts = self.routes()
        for url in gets:
            for method in (self.client.get, self.client.post):
                with self.subTest(url=url, method=method.__name__):
                    self.assertEqual(method(url).status_code, status)
        for url in posts:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, status)

    def test_school_administrators_teachers_and_plain_logins_are_refused(self):
        for index, groups in enumerate([("School Administrators",), (TEACHERS_GROUP_NAME,), ()]):
            self.client.force_login(login_in(f"other-{index}", *groups))
            with self.subTest(groups):
                self.assert_every_route(403)
        self.assertEqual(FeeStructure.objects.exclude(status="DRAFT").count(), 0)

    def test_guardians_are_refused(self):
        account, _ = ga.create_guardian_account(
            guardian=Guardian.objects.create(full_name="Meena Rao"), username="meena",
            method=GuardianAccount.VerificationMethod.EXISTING_RECORDS, note="known",
            actor=self.admin)
        account.user.must_change_password = False
        account.user.save(update_fields=["must_change_password"])
        self.client.force_login(account.user)
        self.assert_every_route(403)

    def test_a_fees_administrator_alone_reaches_the_pages_but_gets_no_office_menu(self):
        """Current behaviour, recorded: fees need their own area before the cashier role."""
        self.client.force_login(login_in("fees-only", "Fees Administrators"))
        page = self.client.get(reverse("fees:head-list"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, reverse("fees:structure-list"))
        self.assertNotContains(page, reverse("core:student-list"))

    def test_signed_out_visitors_are_sent_to_sign_in(self):
        response = self.client.get(reverse("fees:head-list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    @override_settings(FEES_ENABLED=False)
    def test_switched_off_every_page_is_not_found_and_the_menu_is_hidden(self):
        self.client.force_login(self.admin)
        self.assert_every_route(404)
        home = self.client.get(reverse("core:admin-overview"))
        self.assertNotContains(home, "/fees/")

    def test_the_menu_shows_only_to_fees_administrators(self):
        self.client.force_login(self.admin)
        self.assertContains(
            self.client.get(reverse("core:admin-overview")), reverse("fees:structure-list"))
        self.client.force_login(login_in("office", "School Administrators"))
        self.assertNotContains(self.client.get(reverse("core:admin-overview")), "/fees/")

    def test_the_office_journey_from_head_to_active_structure(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("fees:head-create"), {"name": "Exam fee"})
        exam = FeeHead.objects.get(name="Exam fee")
        response = self.client.post(reverse("fees:structure-create"), {
            "academic_year": self.year.pk, "class_grade": self.grade.pk})
        structure = FeeStructure.objects.get()
        self.assertRedirects(response, reverse("fees:structure-detail", args=[structure.pk]))
        self.assertEqual(structure.created_by, self.admin)
        self.client.post(reverse("fees:line-add", args=[structure.pk]), {
            "head": exam.pk, "instalment_name": "Term 1", "due_date": "2026-06-10",
            "amount": "1250.50"})
        page = self.client.get(reverse("fees:structure-detail", args=[structure.pk]))
        self.assertContains(page, "1,250.50")
        # Opening the confirmation changes nothing; only its POST does.
        self.client.get(reverse("fees:structure-activate", args=[structure.pk]))
        structure.refresh_from_db()
        self.assertEqual(structure.status, "DRAFT")
        self.client.post(reverse("fees:structure-activate", args=[structure.pk]))
        structure.refresh_from_db()
        self.assertEqual(structure.status, "ACTIVE")
        self.assertContains(self.client.get(reverse("fees:structure-list")), "1,250.50")
        page = self.client.get(reverse("fees:structure-detail", args=[structure.pk]))
        self.assertNotContains(page, "Add a charge")

    def test_renaming_a_head_in_use_shows_why_it_is_refused(self):
        self.active()
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("fees:head-update", args=[self.head.pk]), {"name": "Other"})
        self.assertContains(response, "cannot be renamed")
        self.head.refresh_from_db()
        self.assertEqual(self.head.name, "Tuition")

    def test_a_duplicate_charge_shows_a_message_on_the_form(self):
        self.client.force_login(self.admin)
        structure = self.draft()
        self.charge(structure)
        response = self.client.post(reverse("fees:line-add", args=[structure.pk]), {
            "head": self.head.pk, "instalment_name": "Term 1", "due_date": "2026-06-10",
            "amount": "1"})
        self.assertContains(response, "already in that instalment")
        self.assertEqual(structure.lines.count(), 1)

    def test_a_due_date_outside_the_year_shows_a_message_on_the_form(self):
        self.client.force_login(self.admin)
        structure = self.draft()
        response = self.client.post(reverse("fees:line-add", args=[structure.pk]), {
            "head": self.head.pk, "instalment_name": "Term 1", "due_date": "1999-01-01",
            "amount": "1"})
        self.assertContains(response, "outside the academic year")
        self.assertEqual(structure.lines.count(), 0)

    def test_an_archived_class_is_not_offered(self):
        ClassGrade.objects.filter(pk=self.grade.pk).update(
            archived_at="2026-06-01T00:00:00Z", archived_by=self.admin)
        self.client.force_login(self.admin)
        self.client.post(reverse("fees:structure-create"), {
            "academic_year": self.year.pk, "class_grade": self.grade.pk})
        self.assertFalse(FeeStructure.objects.exists())
