"""Subjects, Terms and subject offerings views (ADR 0009 Phase 4 Gate 1). Administrators only."""

import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.authorization import administrator_required
from core.forms import AcademicTermForm, OfferedSubjectsLookupForm, SubjectForm, SubjectOfferingForm
from core.models import AcademicSubjectOffering, AcademicTerm, AcademicYear, ClassGrade, Subject


@administrator_required("core.view_subject")
def subject_list(request):
    return render(request, "core/subject_list.html", {"subjects": Subject.objects.all()})


@administrator_required("core.add_subject")
def subject_create(request):
    form = SubjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Subject created.")
        return redirect("core:subject-list")
    return render(request, "core/subject_form.html", {"form": form, "creating": True})


@administrator_required("core.change_subject")
def subject_update(request, pk):
    subject = get_object_or_404(Subject, pk=pk)
    form = SubjectForm(request.POST or None, instance=subject)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Subject updated.")
        return redirect("core:subject-list")
    return render(
        request, "core/subject_form.html", {"form": form, "creating": False, "subject": subject}
    )


@administrator_required("core.view_academicterm")
def academic_year_terms(request, pk):
    academic_year = get_object_or_404(AcademicYear, pk=pk)
    return render(
        request,
        "core/academic_year_terms.html",
        {"academic_year": academic_year, "terms": academic_year.terms.all()},
    )


@administrator_required("core.add_academicterm")
def term_create(request, pk):
    academic_year = get_object_or_404(AcademicYear, pk=pk)
    form = AcademicTermForm(request.POST or None, academic_year=academic_year)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Term created.")
        return redirect("core:academic-year-terms", pk=academic_year.pk)
    return render(
        request,
        "core/term_form.html",
        {"form": form, "academic_year": academic_year, "creating": True},
    )


@administrator_required("core.change_academicterm")
def term_update(request, pk):
    term = get_object_or_404(AcademicTerm.objects.select_related("academic_year"), pk=pk)
    form = AcademicTermForm(request.POST or None, instance=term)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Term updated.")
        return redirect("core:academic-year-terms", pk=term.academic_year_id)
    return render(
        request,
        "core/term_form.html",
        {"form": form, "academic_year": term.academic_year, "creating": False},
    )


def _grade_sort_key(name):
    """Sort "Grade 2" before "Grade 10"."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def _offering_groups(academic_year):
    """The year's offerings, one group per Class/Grade, each in report card position order."""
    offerings = (
        AcademicSubjectOffering.objects.filter(academic_year=academic_year)
        .select_related("class_grade", "subject")
        .prefetch_related("section_links__section")
        .order_by("display_order", "subject__name")
    )
    groups = {}
    for offering in offerings:
        group = groups.setdefault(
            offering.class_grade_id, {"grade": offering.class_grade, "offerings": []}
        )
        group["offerings"].append(offering)
    return sorted(groups.values(), key=lambda group: _grade_sort_key(group["grade"].name))


def _offerings_url(academic_year_id, class_grade_id):
    """The Subjects offered page, opened at this Class/Grade's group."""
    url = reverse("core:academic-year-offerings", args=[academic_year_id])
    return f"{url}#grade-{class_grade_id}"


@administrator_required("core.view_academicsubjectoffering")
def academic_year_offerings(request, pk):
    academic_year = get_object_or_404(AcademicYear, pk=pk)
    lookup =OfferedSubjectsLookupForm(request.GET or None, academic_year=academic_year)
    offered = None
    if lookup.is_valid():
        section = lookup.cleaned_data["section"]
        term = lookup.cleaned_data.get("term")
        queryset = (
            AcademicSubjectOffering.objects.for_term_section(term, section)
            if term is not None
            else AcademicSubjectOffering.objects.for_section(academic_year, section)
        )
        offered = queryset.select_related("subject").order_by("subject__name")
    return render(
        request,
        "core/academic_year_offerings.html",
        {
            "academic_year": academic_year,
            "grade_groups": _offering_groups(academic_year),
            "lookup": lookup,
            "offered": offered,
        },
    )


@administrator_required("core.change_academicsubjectoffering")
@require_POST
def offering_reorder(request, pk, grade_pk):
    academic_year = get_object_or_404(AcademicYear, pk=pk)
    grade = get_object_or_404(ClassGrade, pk=grade_pk)
    try:
        changed = AcademicSubjectOffering.reorder(
            academic_year.pk, grade.pk, request.POST.getlist("offering")
        )
    except (ValidationError, IntegrityError):
        messages.error(
            request,
            f"Nothing was saved: the Subjects for {grade} changed after this page opened. "
            "Check the list and try again.",
        )
    else:
        if changed:
            messages.success(request, f"Subject order saved for {grade}.")
        else:
            messages.info(request, f"The Subject order for {grade} was not changed.")
    return redirect(_offerings_url(academic_year.pk, grade.pk))


@administrator_required("core.add_academicsubjectoffering")
def offering_create(request, pk):
    academic_year = get_object_or_404(AcademicYear, pk=pk)
    form = SubjectOfferingForm(request.POST or None, academic_year=academic_year)
    if request.method == "POST" and form.is_valid():
        offering = AcademicSubjectOffering(
            academic_year=academic_year,
            class_grade=form.cleaned_data["class_grade"],
            subject=form.cleaned_data["subject"],
            display_order=form.cleaned_data.get("display_order"),
        )
        try:
            with transaction.atomic():
                offering.full_clean()
                offering.save()
                offering.set_sections(form.cleaned_data["sections"])
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(None, "This Subject is already offered to this Class/Grade this year.")
        else:
            messages.success(request, "Subject offering created.")
            return redirect(_offerings_url(academic_year.pk, offering.class_grade_id))
    return render(
        request,
        "core/offering_form.html",
        {"form": form, "academic_year": academic_year, "offering": None},
    )


@administrator_required("core.change_academicsubjectoffering")
def offering_update(request, pk):
    offering = get_object_or_404(
        AcademicSubjectOffering.objects.select_related("academic_year", "class_grade", "subject"),
        pk=pk,
    )
    form = SubjectOfferingForm(
        request.POST or None, academic_year=offering.academic_year, offering=offering
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                order = form.cleaned_data.get("display_order")
                if order is not None and order != offering.display_order:
                    offering.display_order = order
                    offering.full_clean()
                    offering.save(update_fields=["display_order", "updated_at"])
                offering.set_sections(form.cleaned_data["sections"])
        except ValidationError as error:
            offering.refresh_from_db(fields=["display_order"])
            form.add_error(None, error)
        else:
            messages.success(request, "Subject offering updated.")
            return redirect(_offerings_url(offering.academic_year_id, offering.class_grade_id))
    return render(
        request,
        "core/offering_form.html",
        {"form": form, "academic_year": offering.academic_year, "offering": offering},
    )
