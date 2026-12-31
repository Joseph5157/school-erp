"""Phase 6 Gate 6: explicit Term publication and guardian report cards (ADR 0014)."""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import SecurityEvent
from core import publication
from core.models import ResultStatus, StudentResult, TermPublication, TermRemark
from core.tests.test_phase6_access_boundary import BoundaryFixture

Status = TermPublication.Status


class PublicationFixture(BoundaryFixture):
    def setUp(self):
        super().setUp()
        self.bina_e = self.bina.enrollments.get()
        self.ut1 = self.make_assessment(name="UT1", on=date(2026, 7, 15))
        self.result = self.mark(self.ut1, self.asha_e, "15")
        self.mark(self.ut1, self.bina_e, "11")
        self.force_finalize(self.ut1)
        self.remark = TermRemark.objects.create(term=self.term1, student=self.asha,
                                                remark="Steady progress.", written_by=self.rao)
        self.portal = self.guardian_client()

    def mark(self, assessment, enrollment, score):
        return StudentResult.objects.create(
            assessment=assessment, academic_enrollment=enrollment, status=ResultStatus.MARKED,
            score=Decimal(score), entered_by=self.rao)

    def plan(self, include=()):
        return publication.plan_publication(self.term1, self.six_a, include)

    def publish(self, include=()):
        plan = self.plan(include)
        return publication.confirm_publication(term=self.term1, section=self.six_a,
                                               include=include, token=plan["token"],
                                               actor=self.admin)

    def assert_publish_locks_before_reading_remarks(self):
        """Term, then publication rows only, then the remarks (same order as a remark save)."""
        token = self.plan()["token"]
        with CaptureQueriesContext(connection) as queries:
            publication.confirm_publication(term=self.term1, section=self.six_a, include=(),
                                            token=token, actor=self.admin)
        sql = [q["sql"] for q in queries.captured_queries]

        def first(*parts):
            found = (i for i, q in enumerate(sql) if all(part in q for part in parts))
            return next(found, None)

        term_lock = first('FROM "core_academicterm"', "FOR NO KEY UPDATE")
        rows_lock = first('FROM "core_termpublication"', "FOR UPDATE")
        remark_read = first('FROM "core_termremark"')
        self.assertIsNotNone(term_lock, "the Term is not locked")
        self.assertLess(term_lock, rows_lock)
        self.assertTrue(sql[rows_lock].endswith('FOR UPDATE OF "core_termpublication"'),
                        sql[rows_lock])
        self.assertLess(rows_lock, remark_read)

    def cards(self):
        url = reverse("portal:report-cards", args=[self.asha_grant.public_id])
        return self.portal.get(url).context["publications"]

    def raw(self, sql, params):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)


class PreviewAndConfirmTests(PublicationFixture, TestCase):
    def test_finalized_but_unpublished_is_invisible(self):
        self.assertEqual(self.cards(), [])

    def test_preview_lists_exact_content_and_writes_nothing(self):
        plan = self.plan()
        rows = {row["student"]: row for row in plan["rows"]}
        self.assertEqual(rows[self.asha]["action"], publication.PUBLISH)
        self.assertEqual([e["score"] for e in rows[self.asha]["content"]["entries"]],
                         [Decimal("15")])
        self.assertEqual(rows[self.asha]["content"]["remark"]["text"], "Steady progress.")
        self.assertFalse(TermPublication.objects.exists())

    def test_confirm_publishes_and_guardian_sees_snapshot(self):
        created = self.publish()
        self.assertEqual({p.student for p in created}, {self.asha, self.bina})
        cards = self.cards()
        self.assertEqual([p.term for p in cards], [self.term1])
        page = self.portal.get(reverse("portal:report-card",
                                       args=[self.asha_grant.public_id, cards[0].public_id]))
        self.assertContains(page, "UT1")
        self.assertContains(page, "15 / 20")
        self.assertContains(page, "Steady progress.")
        self.assertTrue(SecurityEvent.objects.filter(
            event_type=SecurityEvent.EventType.TERM_PUBLISHED, event_class="HISTORY").exists())

    def test_confirming_twice_publishes_nothing_new(self):
        plan = self.plan()
        publication.confirm_publication(term=self.term1, section=self.six_a, include=(),
                                        token=plan["token"], actor=self.admin)
        with self.assertRaises(ValidationError):
            publication.confirm_publication(term=self.term1, section=self.six_a, include=(),
                                            token=plan["token"], actor=self.admin)
        self.assertEqual(TermPublication.objects.count(), 2)
        self.assertEqual({row["action"] for row in self.plan()["rows"]}, {publication.SKIP_ALREADY})

    def test_first_publication_locks_the_term(self):
        # No publication row exists yet, so only the Term lock holds off a remark edit.
        self.assertFalse(TermPublication.objects.exists())
        self.assert_publish_locks_before_reading_remarks()

    def test_republication_locks_in_the_same_order(self):
        self.publish()
        TermRemark.objects.filter(pk=self.remark.pk).update(remark="Changed.")
        self.assert_publish_locks_before_reading_remarks()

    def test_stale_token_writes_nothing(self):
        token = self.plan()["token"]
        self.result.correct(new_status=ResultStatus.MARKED, new_score="16", actor=self.admin,
                            reason="Recount")
        with self.assertRaises(ValidationError):
            publication.confirm_publication(term=self.term1, section=self.six_a, include=(),
                                            token=token, actor=self.admin)
        self.assertFalse(TermPublication.objects.exists())

    def test_incomplete_students_flagged_and_excluded_unless_selected(self):
        self.make_assessment(name="UT2", on=date(2026, 8, 1))  # DRAFT, both on roster
        rows = {row["student"]: row for row in self.plan()["rows"]}
        self.assertEqual(rows[self.asha]["action"], publication.INCOMPLETE)
        self.assertFalse(rows[self.asha]["selected"])
        with self.assertRaises(ValidationError):
            self.publish()  # nothing selected
        created = self.publish(include=[self.asha.pk])
        self.assertEqual([p.student for p in created], [self.asha])
        self.assertTrue(created[0].is_partial)
        page = self.portal.get(reverse("portal:report-card",
                                       args=[self.asha_grant.public_id, created[0].public_id]))
        self.assertContains(page, "Some results for this Term are not yet published.")

    def test_allowed_before_term_ends(self):
        ut = self.make_assessment(name="Oct test", on=date(2026, 10, 5), term=self.term2)
        self.mark(ut, self.asha_e, "18")
        self.mark(ut, self.bina_e, "12")
        self.force_finalize(ut)
        plan = publication.plan_publication(self.term2, self.six_a)
        created = publication.confirm_publication(term=self.term2, section=self.six_a,
                                                  include=(), token=plan["token"],
                                                  actor=self.admin)
        self.assertEqual(len(created), 2)

    def test_nothing_to_publish_is_skipped(self):
        rows = {row["student"]: row for row in publication.plan_publication(
            self.term2, self.six_a)["rows"]}
        self.assertEqual(rows[self.asha]["action"], publication.SKIP_NOTHING)

    def test_views_preview_and_confirm(self):
        url = reverse("core:term-publication", args=[self.term1.pk])
        page = self.client.get(url, {"section": self.six_a.pk})
        self.assertContains(page, "Will publish")
        self.assertFalse(TermPublication.objects.exists())
        self.client.post(url, {"section": self.six_a.pk, "token": page.context["plan"]["token"]})
        self.assertEqual(TermPublication.objects.count(), 2)

    def test_teacher_cannot_publish(self):
        teacher = self.client_class()
        teacher.login(username="rao", password="pass-12345")
        url = reverse("core:term-publication", args=[self.term1.pk])
        self.assertEqual(teacher.post(url, {"section": self.six_a.pk}).status_code, 403)
        with self.assertRaises(ValidationError):
            publication.confirm_publication(term=self.term1, section=self.six_a, include=(),
                                            token=self.plan()["token"], actor=self.rao)


class PreviewBatchTests(PublicationFixture, TestCase):
    """The preview reads a whole Section at once, whatever its size."""

    def add_students(self, count):
        """`count` more Students, each with one finalized result and a remark."""
        test = self.make_assessment(name=f"Extra {count}", on=date(2026, 7, 20))
        for number in range(count):
            student, enrollment = self.make_student(f"Extra {count}-{number}")
            self.mark(test, enrollment, str(number + 1))
            TermRemark.objects.create(term=self.term1, student=student,
                                      remark=f"Remark {number}", written_by=self.rao)
        self.force_finalize(test)

    def preview_queries(self):
        with CaptureQueriesContext(connection) as queries:
            plan = self.plan()
        return len(queries), {row["action"] for row in plan["rows"]}

    def assert_same_queries_when_section_grows(self, action, publish=None):
        if publish:
            publish()
        small, actions = self.preview_queries()
        self.assertEqual(actions, {action})
        self.add_students(6)
        if publish:
            publish()
        large, actions = self.preview_queries()
        self.assertEqual(actions, {action})
        self.assertEqual(large, small)

    def test_unpublished_section(self):
        self.assert_same_queries_when_section_grows(publication.PUBLISH)

    def test_section_with_draft_work(self):
        self.make_assessment(name="Draft", on=date(2026, 8, 1))
        self.assert_same_queries_when_section_grows(publication.INCOMPLETE)

    def test_published_section(self):
        self.assert_same_queries_when_section_grows(publication.SKIP_ALREADY, self.publish)

    def test_section_published_with_scheme_1(self):
        def publish():
            with mock.patch.object(publication, "FINGERPRINT_SCHEME", 1):
                self.publish()
        self.assert_same_queries_when_section_grows(publication.SKIP_ALREADY, publish)

    def test_each_student_gets_only_their_own_content(self):
        self.add_students(3)
        blank, _ = self.make_student("No Work")
        rows = {row["student"].full_name: row for row in self.plan()["rows"]}
        for number in range(3):
            content = rows[f"Extra 3-{number}"]["content"]
            self.assertEqual([e["score"] for e in content["entries"]], [Decimal(number + 1)])
            self.assertEqual(content["remark"]["text"], f"Remark {number}")
        self.assertIsNone(rows["Bina Other"]["content"]["remark"])
        self.assertEqual(rows["No Work"]["action"], publication.SKIP_NOTHING)
        self.assertEqual(rows["No Work"]["content"], publication.release_content(blank, self.term1))

    def test_results_from_before_a_section_change_are_kept(self):
        student, first = self.make_student("Mover")
        before = self.make_assessment(name="Before", on=date(2026, 7, 20))
        self.mark(before, first, "7")
        self.force_finalize(before)
        second = student.enroll(academic_year=self.year, class_grade=self.grade6,
                                section=self.six_b, start_date=date(2026, 8, 1))
        after = self.make_assessment(name="After", section=self.six_b, on=date(2026, 8, 10))
        self.mark(after, second, "9")
        self.force_finalize(after)
        rows = {row["student"]: row
                for row in publication.plan_publication(self.term1, self.six_b)["rows"]}
        self.assertEqual([e["assessment_label"] for e in rows[student]["content"]["entries"]],
                         ["Before", "After"])
        self.assertEqual(rows[student]["placement"], second)
        self.assertEqual(rows[student]["placement"], self.term1.enrollment_for(student))
        self.assertNotIn(student, {row["student"] for row in self.plan()["rows"]})

    def test_student_who_left_during_the_term_is_still_listed(self):
        student, enrollment = self.make_student("Leaver")
        test = self.make_assessment(name="Before leaving", on=date(2026, 7, 20))
        self.mark(test, enrollment, "8")
        self.force_finalize(test)
        type(enrollment).objects.filter(pk=enrollment.pk).update(
            end_date=date(2026, 8, 15), status="COMPLETED")
        row = next(row for row in self.plan()["rows"] if row["student"] == student)
        self.assertEqual((row["placement"], row["action"]), (enrollment, publication.PUBLISH))
        self.assertEqual([e["score"] for e in row["content"]["entries"]], [Decimal("8")])
        self.assertNotIn(student, {row["student"] for row in publication.plan_publication(
            self.term2, self.six_a)["rows"]})

    def test_empty_section_has_nothing_to_confirm(self):
        empty = type(self.six_a).objects.create(class_grade=self.grade6, name="C")
        plan = publication.plan_publication(self.term1, empty)
        self.assertEqual((plan["rows"], plan["selected"]), ([], []))
        with self.assertRaisesMessage(ValidationError, "Nothing is selected"):
            publication.confirm_publication(term=self.term1, section=empty, include=(),
                                            token=plan["token"], actor=self.admin)


class StalenessTests(PublicationFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.v1 = next(p for p in self.publish() if p.student == self.asha)

    def test_correction_makes_it_stale_and_hidden(self):
        self.result.correct(new_status=ResultStatus.MARKED, new_score="17", actor=self.admin,
                            reason="Recount")
        self.v1.refresh_from_db()
        self.assertEqual(self.v1.status, Status.STALE)
        self.assertEqual(self.cards(), [])
        self.assertIn(self.v1, publication.stale_publications())

    def test_republish_creates_v2_and_v1_stays_reconstructable(self):
        self.result.correct(new_status=ResultStatus.MARKED, new_score="17", actor=self.admin,
                            reason="Recount")
        rows = {row["student"]: row for row in self.plan()["rows"]}
        self.assertEqual(rows[self.asha]["action"], publication.REPUBLISH)
        v2 = self.publish()[0]
        self.v1.refresh_from_db()
        self.assertEqual((self.v1.status, v2.version, v2.status),
                         (Status.SUPERSEDED, 2, Status.PUBLISHED))
        self.assertEqual(self.v1.entries.get().score, Decimal("15"))
        self.assertEqual(v2.entries.get().score, Decimal("17"))
        admin_page = self.client.get(reverse("core:publication-detail", args=[self.v1.pk]))
        self.assertContains(admin_page, "15 / 20")
        self.assertEqual([p.version for p in self.cards()], [2])
        old = reverse("portal:report-card", args=[self.asha_grant.public_id, self.v1.public_id])
        self.assertEqual(self.portal.get(old).status_code, 404)

    def test_remark_change_and_removal_make_it_stale(self):
        url = reverse("core:term-remarks", args=[self.term1.pk])
        self.client.post(url, {"section": self.six_a.pk, f"remark_{self.asha.pk}": "Changed.",
                               f"original_{self.asha.pk}": "Steady progress."})
        self.v1.refresh_from_db()
        self.assertEqual(self.v1.status, Status.STALE)

    def test_remark_removal_makes_it_stale(self):
        url = reverse("core:term-remarks", args=[self.term1.pk])
        self.client.post(url, {"section": self.six_a.pk, f"remark_{self.asha.pk}": "",
                               f"original_{self.asha.pk}": "Steady progress."})
        self.v1.refresh_from_db()
        self.assertEqual(self.v1.status, Status.STALE)

    def test_new_remark_where_none_was_released_does_not_stale(self):
        bina_v1 = TermPublication.objects.get(student=self.bina)
        url = reverse("core:term-remarks", args=[self.term1.pk])
        self.client.post(url, {"section": self.six_a.pk,
                               f"remark_{self.asha.pk}": "Steady progress.",
                               f"original_{self.asha.pk}": "Steady progress.",
                               f"remark_{self.bina.pk}": "New remark",
                               f"original_{self.bina.pk}": ""})
        bina_v1.refresh_from_db()
        self.assertEqual(bina_v1.status, Status.PUBLISHED)

    def test_conflicting_or_skipped_remark_does_not_stale(self):
        url = reverse("core:term-remarks", args=[self.term1.pk])
        box, original = f"remark_{self.asha.pk}", f"original_{self.asha.pk}"
        for data in (
            {box: "Mine.", original: "Older."},  # conflict
            {box: "", original: "Older."},  # conflict
            {box: "Older.", original: "Older."},  # untouched on an old page
            {original: "Steady progress."},  # field missing
        ):
            self.client.post(url, {"section": self.six_a.pk, **data})
            self.v1.refresh_from_db()
            self.assertEqual(self.v1.status, Status.PUBLISHED, data)

    def test_fingerprint_backstop_hides_silent_changes(self):
        StudentResult.objects.filter(pk=self.result.pk).update(score=Decimal("19"))
        self.v1.refresh_from_db()
        self.assertEqual(self.v1.status, Status.PUBLISHED)
        self.assertEqual(self.cards(), [])

    def test_withdraw_hides_and_is_final(self):
        publication.withdraw(self.v1, actor=self.admin, reason="Published by mistake")
        self.assertEqual(self.cards(), [])
        with self.assertRaises(ValidationError):
            publication.withdraw(self.v1, actor=self.admin, reason="again")
        with self.assertRaises(IntegrityError):
            self.raw("UPDATE core_termpublication SET status = 'PUBLISHED' WHERE id = %s",
                     [self.v1.pk])


class PublicationHistoryProtectionTests(PublicationFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.v1 = next(p for p in self.publish() if p.student == self.asha)

    def test_versions_and_entries_cannot_be_deleted_or_rewritten(self):
        entry = self.v1.entries.get()
        statements = [
            ("DELETE FROM core_termpublication WHERE id = %s", [self.v1.pk]),
            ("UPDATE core_termpublication SET fingerprint = 'x' WHERE id = %s", [self.v1.pk]),
            ("UPDATE core_termpublication SET remark_text = 'x' WHERE id = %s", [self.v1.pk]),
            ("UPDATE core_termpublicationentry SET score = 20 WHERE id = %s", [entry.pk]),
            ("DELETE FROM core_termpublicationentry WHERE id = %s", [entry.pk]),
        ]
        for sql, params in statements:
            with self.subTest(sql=sql), self.assertRaises(IntegrityError):
                self.raw(sql, params)

    def test_only_one_current_version(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            TermPublication.objects.create(
                student=self.asha, term=self.term1, placement=self.asha_e, version=2,
                term_label="x", academic_year_label="x", class_grade_label="x",
                section_label="x", fingerprint="x", published_by=self.admin)

    def test_other_family_cannot_open_the_card(self):
        bina_v1 = TermPublication.objects.get(student=self.bina)
        url = reverse("portal:report-card", args=[self.asha_grant.public_id, bina_v1.public_id])
        self.assertEqual(self.portal.get(url).status_code, 404)
        url = reverse("portal:report-cards", args=[self.bina_grant.public_id])
        self.assertEqual(self.portal.get(url).status_code, 404)
