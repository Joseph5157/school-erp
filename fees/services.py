"""Every change to fee heads and structures goes through here (ADR 0030)."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from fees.models import FeeHead, FeeStructure, FeeStructureLine

Status = FeeStructure.Status


def _locked(structure_pk, expected, message):
    """The structure, row-locked, if it is still in `expected` state."""
    structure = FeeStructure.objects.select_for_update().get(pk=structure_pk)
    if structure.status != expected:
        raise ValidationError(message)
    return structure


NAME_FIXED = (
    "An active or retired structure uses this fee head, so it cannot be renamed. "
    "Archive it and add a new fee head instead."
)


@transaction.atomic
def rename_head(head_pk, name):
    head = FeeHead.objects.select_for_update(no_key=True).get(pk=head_pk)
    if name != head.name:
        if head.name_is_fixed:
            raise ValidationError(NAME_FIXED)
        head.name = name
        head.save(update_fields=["name", "updated_at"])
    return head


def archive_head(head, actor):
    if not head.is_archived:
        head.archived_at, head.archived_by = timezone.now(), actor
        head.save(update_fields=["archived_at", "archived_by", "updated_at"])


def restore_head(head):
    head.archived_at, head.archived_by = None, None
    head.save(update_fields=["archived_at", "archived_by", "updated_at"])


def _check_due_date(year, instalment_name, due_date):
    if not year.contains(due_date):
        raise ValidationError(
            f"{instalment_name} is due on {due_date:%d %b %Y}, which is outside the academic year "
            f"{year.name} ({year.start_date:%d %b %Y} to {year.end_date:%d %b %Y})."
        )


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
    _check_due_date(structure.academic_year, line.instalment_name, line.due_date)
    # One due date per instalment. The structure row is locked, so this cannot be raced.
    other = structure.lines.filter(instalment_name__iexact=line.instalment_name).exclude(
        due_date=line.due_date
    ).first()
    if other:
        raise ValidationError(
            f"{other.instalment_name} is due on {other.due_date:%d %b %Y}. All charges in an "
            "instalment share one due date."
        )
    line.save()
    return line


@transaction.atomic
def remove_line(structure_pk, line_pk):
    _locked(structure_pk, Status.DRAFT, "Only a draft structure can be changed.")
    FeeStructureLine.objects.filter(pk=line_pk, structure_id=structure_pk).delete()


@transaction.atomic
def activate(structure_pk, actor):
    structure = _locked(structure_pk, Status.DRAFT, "Only a draft structure can be activated.")
    # Lock the heads too, so none is renamed while this structure starts to depend on its name.
    list(FeeHead.objects.select_for_update(no_key=True).filter(
        pk__in=structure.lines.values("head_id")
    ).order_by("pk"))
    lines = list(structure.lines.select_related("head"))
    if not lines:
        raise ValidationError("Add at least one charge before activating.")
    for line in lines:  # an older draft, or a year whose dates changed since
        _check_due_date(structure.academic_year, line.instalment_name, line.due_date)
    if structure.class_grade.archived_at is not None:
        raise ValidationError("This Class/Grade is archived.")
    if any(line.head.is_archived for line in lines):
        raise ValidationError("Remove charges that use an archived fee head, or restore the head.")
    taken = (
        "This Class/Grade already has an active structure for the year. Retire it first."
    )
    others = FeeStructure.objects.filter(
        academic_year=structure.academic_year_id,
        class_grade=structure.class_grade_id,
        status=Status.ACTIVE,
    )
    if others.exists():
        raise ValidationError(taken)
    structure.status = Status.ACTIVE
    structure.activated_at, structure.activated_by = timezone.now(), actor
    try:
        with transaction.atomic():
            structure.save(update_fields=["status", "activated_at", "activated_by"])
    except IntegrityError:
        if others.exists():  # someone else activated one between the check and the save
            raise ValidationError(taken) from None
        raise
    return structure


@transaction.atomic
def retire(structure_pk, actor):
    structure = _locked(structure_pk, Status.ACTIVE, "Only an active structure can be retired.")
    structure.status = Status.RETIRED
    structure.retired_at, structure.retired_by = timezone.now(), actor
    structure.save(update_fields=["status", "retired_at", "retired_by"])
    return structure
