"""Phase 4 Gate 8: Term remarks and result-UI polish (ADR 0009)."""

from datetime import date
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.authorization import can_write_term_remarks
from core.models import Assessment, SectionClassTeacher, Student, TermRemark
from core.tests.phase4_fixtures import Phase4Fixture

TODAY = date(2026, 10, 10)


@mock.patch("core.models.business_today", new=lambda: TODAY)
class TermPlacementTests(Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()
        self.ravi, self.ravi_a = self.make_student("Ravi Rao")
        self.meera, self.meera_a = self.make_student("Meera Rao")

    def test_placement_is_the_section_on_the_last_day(self):
        self.ravi.enroll(
            academic_year=self.year, class_grade=self.grade6, section=self.six_b,
            start_date=date(2026, 8, 1),
        )
        self.assertEqual(self.term1.enrollment_for(self.ravi).section, self.six_b)
        self.assertEqual(self.term1.section_roster(self.six_a), [self.meera])
        self.assertEqual(self.term1.section_roster(self.six_b), [self.ravi])

    def test_student_who_joined_after_the_term_is_not_placed(self):
        late, _ = self.make_student("Dev Nair", start=date(2026, 10, 5))
        self.assertIsNone(self.term1.enrollment_for(late))
        self.assertNotIn(late, self.term1.section_roster(self.six_a))
        self.assertIn(late, self.term2.section_roster(self.six_a))

    def test_roster_is_in_the_database_name_order_in_one_query(self):
        for name in ("Zara Khan", "anita Das", "Desai", "De Souza", "Ajay", "A. Kumar"):
            self.make_student(name)
        with self.assertNumQueries(1):
            roster = self.term1.section_roster(self.six_a)
        self.assertEqual(len(roster), 8)
        self.assertEqual(roster, list(Student.objects.order_by("full_name", "pk")))


@mock.patch("core.models.business_today", new=lambda: TODAY)
class TermRemarkTests(Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()
        self.ravi, _ = self.make_student("Ravi Rao")
        self.assign(self.rao, self.maths, self.six_a)
        self.assign(self.iyer, self.maths, self.six_b)
        # Phase 5 (ADR 0012 D10): remarks belong to the class teacher.
        for teacher, section in ((self.rao, self.six_a), (self.iyer, self.six_b)):
            SectionClassTeacher.assign(teacher=teacher, academic_year=self.year,
                                       section=section, start_date=date(2026, 6, 1))
        self.url = reverse("core:term-remarks", args=[self.term1.pk])
        self.client.login(username="admin", password="pass-12345")
        self.rao_client = self.client_class()
        self.rao_client.login(username="rao", password="pass-12345")
        self.iyer_client = self.client_class()
        self.iyer_client.login(username="iyer", password="pass-12345")

    def test_each_remark_box_is_labelled_with_the_student(self):
        response = self.rao_client.get(self.url, {"section": self.six_a.pk})
        self.assertContains(response, 'aria-label="Remark for Ravi Rao"', count=1)

    def test_who_may_write(self):
        self.assertTrue(can_write_term_remarks(self.admin, self.term1, self.six_a))
        self.assertTrue(can_write_term_remarks(self.rao, self.term1, self.six_a))
        self.assertFalse(can_write_term_remarks(self.iyer, self.term1, self.six_a))
        self.assertFalse(can_write_term_remarks(self.make_user("clerk"), self.term1, self.six_a))

    def test_assigned_teacher_writes_edits_and_clears(self):
        data = {"section": self.six_a.pk, f"remark_{self.ravi.pk}": "Strong progress."}
        response = self.rao_client.post(self.url, data)
        self.assertRedirects(response, f"{self.url}?section={self.six_a.pk}")
        remark = TermRemark.objects.get()
        self.assertEqual((remark.remark, remark.written_by), ("Strong progress.", self.rao))
        original = f"original_{self.ravi.pk}"
        self.client.post(self.url, {**data, f"remark_{self.ravi.pk}": "Excellent term.",
                                    original: "Strong progress."})
        remark.refresh_from_db()
        self.assertEqual((remark.remark, remark.written_by), ("Excellent term.", self.admin))
        self.rao_client.post(self.url, {**data, f"remark_{self.ravi.pk}": "  ",
                                        original: "Excellent term."})
        self.assertFalse(TermRemark.objects.exists())

    def test_other_section_teacher_is_refused(self):
        response = self.iyer_client.post(
            self.url, {"section": self.six_a.pk, f"remark_{self.ravi.pk}": "x"}
        )
        self.assertEqual(response.status_code, 404)  # not one of Iyer's Sections
        self.assertFalse(TermRemark.objects.exists())

    def test_plain_user_is_refused(self):
        self.make_user("clerk")
        clerk = self.client_class()
        clerk.login(username="clerk", password="pass-12345")
        self.assertEqual(clerk.get(self.url).status_code, 403)

    def test_teacher_only_sees_own_sections(self):
        page = self.rao_client.get(self.url)
        self.assertEqual(list(page.context["sections"]), [self.six_a])
        admin_page = self.client.get(self.url)
        self.assertEqual(set(admin_page.context["sections"]), {self.six_a, self.six_b})

    def test_page_lists_term_roster(self):
        page = self.rao_client.get(self.url, {"section": self.six_a.pk})
        self.assertContains(page, "Ravi Rao")
        self.assertContains(page, "never affect marks")

    def test_roster_table_is_a_labelled_panel_region_inside_the_form(self):
        html = self.rao_client.get(self.url, {"section": self.six_a.pk}).content.decode()
        self.assertRegex(
            html,
            r'(?s)<form method="post">.*?<div class="erp-panel mb-4">\s*<div class="erp-table-scroll" '
            r'role="region" aria-label="Term remarks" tabindex="0">\s*'
            r'<table class="table align-middle">.*?</table>\s*</div>\s*</div>.*?</form>',
        )
        # erp-keep must be absent so the table scrolls on phones instead of squeezing.
        self.assertNotIn("erp-keep", html)

    def test_one_non_blank_remark_per_student_per_term(self):
        TermRemark.objects.create(
            term=self.term1, student=self.ravi, remark="a", written_by=self.admin
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            TermRemark.objects.create(
                term=self.term1, student=self.ravi, remark="b", written_by=self.admin
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            TermRemark.objects.create(
                term=self.term2, student=self.ravi, remark="", written_by=self.admin
            )

    def test_my_assessments_links_to_remarks(self):
        page = self.rao_client.get(reverse("core:my-assessments"))
        self.assertContains(page, f"{self.url}?section={self.six_a.pk}")


@mock.patch("core.models.business_today", new=lambda: TODAY)
class TermRemarkLostUpdateTests(Phase4Fixture, TestCase):
    """A save from an older page must not delete or overwrite a newer remark."""

    def setUp(self):
        self.build_phase4()
        self.bina, _ = self.make_student("Bina Das")
        self.ravi, _ = self.make_student("Ravi Rao")
        SectionClassTeacher.assign(teacher=self.rao, academic_year=self.year,
                                   section=self.six_a, start_date=date(2026, 6, 1))
        self.url = reverse("core:term-remarks", args=[self.term1.pk])
        self.client.login(username="rao", password="pass-12345")

    def saved_by_admin(self, student, text):
        remark, _ = TermRemark.objects.update_or_create(
            term=self.term1, student=student,
            defaults={"remark": text, "written_by": self.admin},
        )
        return remark

    def save(self, *rows):
        """POST (student, box text, text the page was opened with or None)."""
        data = {"section": self.six_a.pk}
        for student, text, original in rows:
            data[f"remark_{student.pk}"] = text
            if original is not None:
                data[f"original_{student.pk}"] = original
        return self.client.post(self.url, data)

    def text_of(self, student):
        remark = TermRemark.objects.filter(term=self.term1, student=student).first()
        return None if remark is None else remark.remark

    def row(self, page, student):
        return next(r for r in page.context["rows"] if r["student"] == student)

    def assert_saved(self, response):
        self.assertRedirects(response, f"{self.url}?section={self.six_a.pk}")

    def test_page_carries_the_text_it_was_opened_with(self):
        self.saved_by_admin(self.bina, "Kind.")
        page = self.client.get(self.url, {"section": self.six_a.pk})
        self.assertContains(
            page, f'<input type="hidden" name="original_{self.bina.pk}" value="Kind.">', html=True
        )
        self.assertContains(
            page, f'<input type="hidden" name="original_{self.ravi.pk}" value="">', html=True
        )
        self.assertNotContains(page, "aria-invalid")

    def test_stale_blank_does_not_delete(self):
        self.saved_by_admin(self.bina, "Written meanwhile.")
        self.assert_saved(self.save((self.bina, "", ""), (self.ravi, "Good.", "")))
        self.assertEqual(self.text_of(self.bina), "Written meanwhile.")
        self.assertEqual(self.text_of(self.ravi), "Good.")

    def test_untouched_row_keeps_the_newer_text(self):
        self.saved_by_admin(self.bina, "Newer.")
        self.assert_saved(self.save((self.bina, "Older.", "Older.")))
        self.assertEqual(self.text_of(self.bina), "Newer.")

    def test_missing_remark_field_does_not_delete(self):
        self.saved_by_admin(self.bina, "Kept.")
        self.assert_saved(self.client.post(
            self.url, {"section": self.six_a.pk, f"original_{self.bina.pk}": "Kept."}
        ))
        self.assertEqual(self.text_of(self.bina), "Kept.")

    def test_stale_edit_conflicts_and_keeps_both_texts(self):
        self.saved_by_admin(self.bina, 'Admin says "<well done>".')
        page = self.save((self.bina, "My own words.", "Before."), (self.ravi, "Good.", ""))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.text_of(self.bina), 'Admin says "<well done>".')
        self.assertEqual(self.text_of(self.ravi), "Good.")  # other rows are still saved
        self.assertContains(page, "1 remark was not saved")
        self.assertNotContains(page, "Remarks saved.")
        self.assertContains(page, ">My own words.</textarea>")
        self.assertContains(page, "Saved now, by admin:")
        self.assertContains(  # the visible copy, not the hidden original_ value
            page, '<div class="text-break">Admin says &quot;&lt;well done&gt;&quot;.</div>'
        )
        self.assertNotContains(page, "<well done>")
        error_id = f"remark_error_{self.bina.pk}"
        self.assertContains(page, f'aria-invalid="true" aria-describedby="{error_id}"')
        self.assertContains(page, f'id="{error_id}"')
        self.assertContains(page, "aria-invalid", count=1)
        self.assertEqual(self.row(page, self.bina)["original"], 'Admin says "<well done>".')
        self.assertEqual(self.row(page, self.ravi)["text"], "Good.")
        self.assertEqual(self.row(page, self.ravi)["original"], "Good.")

    def test_saving_again_after_a_conflict_works(self):
        self.saved_by_admin(self.bina, "Admin.")
        page = self.save((self.bina, "Mine.", ""))
        self.assertEqual(self.text_of(self.bina), "Admin.")
        row = self.row(page, self.bina)
        self.assert_saved(self.save((self.bina, row["text"], row["original"])))
        self.assertEqual(self.text_of(self.bina), "Mine.")

    def test_stale_clear_conflicts(self):
        self.saved_by_admin(self.bina, "Changed meanwhile.")
        page = self.save((self.bina, "", "Before."))
        self.assertEqual(self.text_of(self.bina), "Changed meanwhile.")
        self.assertContains(page, "an empty box removes it")

    def test_two_conflicts_are_counted(self):
        self.saved_by_admin(self.bina, "A.")
        self.saved_by_admin(self.ravi, "B.")
        page = self.save((self.bina, "x", ""), (self.ravi, "y", ""))
        self.assertContains(page, "2 remarks were not saved")

    def test_edit_of_a_remark_removed_meanwhile_conflicts(self):
        page = self.save((self.bina, "My edit.", "Removed since."))
        self.assertIsNone(self.text_of(self.bina))
        self.assertContains(page, "was removed after you opened this page")
        self.assertNotContains(page, "Saved now, by")
        row = self.row(page, self.bina)
        self.assertEqual((row["text"], row["original"]), ("My edit.", ""))
        self.assert_saved(self.save((self.bina, row["text"], row["original"])))
        self.assertEqual(self.text_of(self.bina), "My edit.")

    def test_missing_original_with_a_saved_remark_conflicts(self):
        self.saved_by_admin(self.bina, "Saved.")
        for text in ("Other.", ""):
            self.assertEqual(self.save((self.bina, text, None)).status_code, 200)
            self.assertEqual(self.text_of(self.bina), "Saved.")

    def test_missing_original_without_a_saved_remark_creates(self):
        self.assert_saved(self.save((self.bina, "First.", None)))
        self.assertEqual(self.text_of(self.bina), "First.")

    def test_line_endings_are_not_a_false_conflict(self):
        self.saved_by_admin(self.bina, "One.\r\nTwo.")
        # An old-style CR original and a CRLF box against the CRLF row: nothing changed.
        self.assert_saved(self.save((self.bina, "One.\r\nTwo.\r\n", "One.\rTwo.")))
        self.assertEqual(TermRemark.objects.get().written_by, self.admin)
        self.assert_saved(self.save((self.bina, "One.\r\nThree.", "One.\nTwo.")))
        self.assertEqual(self.text_of(self.bina), "One.\r\nThree.")

    def test_deliberate_clear_still_works(self):
        self.saved_by_admin(self.bina, "Gone soon.")
        self.assert_saved(self.save((self.bina, " ", "Gone soon.")))
        self.assertIsNone(self.text_of(self.bina))

    def test_bad_section_ids_are_not_found(self):
        for value in ("abc", "\u00b2", "9" * 30):
            with self.subTest(value=value):
                self.assertEqual(
                    self.client.get(self.url, {"section": value}).status_code, 404
                )
                self.assertEqual(
                    self.client.post(self.url, {"section": value}).status_code, 404
                )

    def test_locks_come_before_reading_saved_remarks_and_writing(self):
        self.saved_by_admin(self.bina, "Old.")
        with CaptureQueriesContext(connection) as queries:
            self.assert_saved(self.save((self.bina, "New.", "Old.")))
        sql = [q["sql"] for q in queries.captured_queries]

        def first(*parts):
            return next(i for i, q in enumerate(sql) if all(part in q for part in parts))

        term_lock = first('FROM "core_academicterm"', "FOR NO KEY UPDATE")
        publication_lock = first('FROM "core_termpublication"', "FOR UPDATE")
        # Only publication rows: the default ordering also joins the Term, and
        # locking it from publishing would deadlock with the Term lock above.
        self.assertTrue(sql[publication_lock].endswith('FOR UPDATE OF "core_termpublication"'))
        self.assertLess(term_lock, publication_lock)
        self.assertLess(publication_lock, first('FROM "core_termremark"'))


@mock.patch("core.models.business_today", new=lambda: TODAY)
class AssessmentListStatusFilterTests(Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()
        self.client.login(username="admin", password="pass-12345")

    def test_status_filter(self):
        draft = self.make_assessment()
        finalized = self.make_assessment(name="Done")
        self.force_finalize(finalized)
        url = reverse("core:academic-year-assessments", args=[self.year.pk])
        self.assertEqual(
            list(self.client.get(url, {"status": Assessment.Status.DRAFT}).context["assessments"]),
            [draft],
        )
        self.assertEqual(
            list(
                self.client.get(url, {"status": Assessment.Status.FINALIZED}).context[
                    "assessments"
                ]
            ),
            [finalized],
        )


class NavigationTests(Phase4Fixture, TestCase):
    def setUp(self):
        self.build_phase4()

    def test_teacher_menu_shows_only_teacher_pages(self):
        self.client.login(username="rao", password="pass-12345")
        page = self.client.get(reverse("core:my-assessments"))
        self.assertContains(page, reverse("core:my-assessments"))
        for name in ("core:student-list", "core:attendance-register-list", "core:subject-list"):
            self.assertNotContains(page, f'href="{reverse(name)}"')

    def test_administrator_menu_shows_admin_pages(self):
        self.client.login(username="admin", password="pass-12345")
        page = self.client.get(reverse("core:subject-list"))
        for name in ("core:student-list", "core:attendance-register-list", "core:subject-list"):
            self.assertContains(page, f'href="{reverse(name)}"')
        self.assertNotContains(page, reverse("core:my-assessments"))
