"""Every change to fee heads and structures goes through here (ADR 0030)."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from fees.models import FeeStructure, FeeStructureLine

Status = FeeStructure.Status


def _locked(structure_pk, expected, message):
    """The structure, row-locked, if it is still in `expected` state."""
    structure = FeeStructure.objects.select_for_update().get(pk=structure_pk)
    if structure.status != expected:
        raise ValidationError(message)
    return structure


def archive_head(head, actor):
    if not head.is_archived:
        head.archived_at, head.archived_by = timezone.now(), actor
        head.save(update_fields=["archived_at", "archived_by", "updated_at"])


def restore_head(head):
    head.archived_at, head.archived_by = None, None
    head.save(update_fields=["archived_at", "archived_by", "updated_at"])


@transaction.atomic
def add_line(structure_pk, *, head, instalment_name, due_date, amount):
    structure = _locked(structure_pk, Status.DRAFT, "Only a draft structure can be changed.")
    if head.is_archived:
        raise ValidationError("An archived fee head cannot be added.")
    line = FeeStructureLine(
        structure=structure, head=head, instalment_name=instalment_name,
        due_date=due_date, amount=amount,
    )
    line.full_clean()
    line.save()
    return line


@transaction.atomic
def remove_line(structure_pk, line_pk):
    _locked(structure_pk, Status.DRAFT, "Only a draft structure can be changed.")
    FeeStructureLine.objects.filter(pk=line_pk, structure_id=structure_pk).delete()


@transaction.atomic
def activate(structure_pk, actor):
    structure = _locked(structure_pk, Status.DRAFT, "Only a draft structure can be activated.")
    lines = list(structure.lines.select_related("head"))
    if not lines:
        raise ValidationError("Add at least one charge before activating.")
    if structure.class_grade.archived_at is not None:
        raise ValidationError("This Class/Grade is archived.")
    if any(line.head.is_archived for line in lines):
        raise ValidationError("Remove charges that use an archived fee head, or restore the head.")
    taken = (
        "This Class/Grade already has an active structure for the year. Retire it first."
    )
    if FeeStructure.objects.filter(
        academic_year=structure.academic_year_id,
        class_grade=structure.class_grade_id,
        status=Status.ACTIVE,
    ).exists():
        raise ValidationError(taken)
    structure.status = Status.ACTIVE
    structure.activated_at, structure.activated_by = timezone.now(), actor
    try:
        with transaction.atomic():
            structure.save(update_fields=["status", "activated_at", "activated_by"])
    except IntegrityError:  # someone else activated one between the check and the save
        raise ValidationError(taken) from None
    return structure


@transaction.atomic
def retire(structure_pk, actor):
    structure = _locked(structure_pk, Status.ACTIVE, "Only an active structure can be retired.")
    structure.status = Status.RETIRED
    structure.retired_at, structure.retired_by = timezone.now(), actor
    structure.save(update_fields=["status", "retired_at", "retired_by"])
    return structure
