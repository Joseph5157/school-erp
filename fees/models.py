"""Fee heads and fee structures (ADR 0030, docs/PHASE_3_FEES_PLAN.md).

A structure says what a Class/Grade is charged in an Academic Year. It is edited only while it is
a draft. Changes of state go through `fees.services`; database triggers (migration 0002) refuse
anything else.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower


class FeeHead(models.Model):
    """A kind of charge, e.g. Tuition. Archived, never deleted."""

    name = models.CharField(max_length=100)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        editable=False, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = [Lower("name")]
        constraints = [
            models.UniqueConstraint(
                Lower("name"), name="fees_head_name_unique",
                violation_error_message="A fee head with this name already exists.",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def is_archived(self):
        return self.archived_at is not None

    @property
    def name_is_fixed(self):
        """An active or retired structure shows this name, so it may no longer change."""
        return self.pk is not None and self.lines.exclude(structure__status="DRAFT").exists()


class FeeStructure(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        ACTIVE = "ACTIVE", "Active"
        RETIRED = "RETIRED", "Retired"

    academic_year = models.ForeignKey(
        "core.AcademicYear", on_delete=models.PROTECT, related_name="+",
        verbose_name="Academic Year",
    )
    class_grade = models.ForeignKey(
        "core.ClassGrade", on_delete=models.PROTECT, related_name="+", verbose_name="Class/Grade",
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.DRAFT, editable=False
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )
    activated_at = models.DateTimeField(null=True, editable=False)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, editable=False,
        related_name="+",
    )
    retired_at = models.DateTimeField(null=True, editable=False)
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, editable=False,
        related_name="+",
    )

    class Meta:
        ordering = ["-academic_year__start_date", "class_grade__display_order", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "class_grade"],
                condition=models.Q(status="ACTIVE"),
                name="fees_one_active_structure_per_year_and_grade",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["DRAFT", "ACTIVE", "RETIRED"]),
                name="fees_structure_status_valid",
            ),
        ]

    def __str__(self):
        return f"{self.class_grade} fees, {self.academic_year.name}"

    @property
    def is_draft(self):
        return self.status == self.Status.DRAFT


class FeeStructureLine(models.Model):
    """One charge of one instalment."""

    structure = models.ForeignKey(
        FeeStructure, on_delete=models.PROTECT, related_name="lines", editable=False
    )
    head = models.ForeignKey(
        FeeHead, on_delete=models.PROTECT, related_name="lines", verbose_name="Fee head"
    )
    instalment_name = models.CharField("Instalment", max_length=100)
    due_date = models.DateField()
    amount = models.DecimalField(
        "Amount (₹)", max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"), "Enter an amount above zero.")],
    )

    class Meta:
        ordering = ["due_date", "instalment_name", "head__name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="fees_line_amount_above_zero"
            ),
            models.UniqueConstraint(
                "structure", "head", Lower("instalment_name"),
                name="fees_line_unique_head_per_instalment",
                violation_error_message="This fee head is already in that instalment.",
            ),
        ]

    def __str__(self):
        return f"{self.head} ({self.instalment_name})"
