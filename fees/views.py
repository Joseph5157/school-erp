"""Office pages for fee heads and structures. Fees administrators only (ADR 0030)."""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.authorization import administrator_required
from fees import services
from fees.forms import FeeHeadForm, FeeStructureForm, FeeStructureLineForm
from fees.models import FeeHead, FeeStructure, FeeStructureLine


def fees_enabled(view_func):
    """Every fee page is "not found" unless this installation has fees switched on."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if not settings.FEES_ENABLED:
            raise Http404
        return view_func(request, *args, **kwargs)

    return wrapped


@fees_enabled
@administrator_required("fees.view_feehead")
def head_list(request):
    return render(request, "fees/head_list.html", {"heads": FeeHead.objects.all()})


def _head_form(request, head):
    creating = head.pk is None
    form = FeeHeadForm(request.POST or None, instance=head)
    if request.method == "POST" and form.is_valid():
        try:
            if creating:
                form.save()
            else:
                services.rename_head(head.pk, form.cleaned_data["name"])
        except ValidationError as error:
            form.add_error("name", error.messages)
        else:
            messages.success(request, "Fee head created." if creating else "Fee head updated.")
            return redirect("fees:head-list")
    return render(request, "fees/head_form.html", {"form": form, "creating": creating})


@fees_enabled
@administrator_required("fees.add_feehead")
def head_create(request):
    return _head_form(request, FeeHead())


@fees_enabled
@administrator_required("fees.change_feehead")
def head_update(request, pk):
    return _head_form(request, get_object_or_404(FeeHead, pk=pk))


@fees_enabled
@administrator_required("fees.change_feehead")
def head_archive(request, pk):
    head = get_object_or_404(FeeHead, pk=pk)
    if request.method == "POST":
        services.archive_head(head, request.user)
        messages.success(request, "Fee head archived.")
        return redirect("fees:head-list")
    return render(request, "fees/confirm.html", {
        "title": f"Archive {head.name}",
        "lines": [
            "It cannot be added to any structure after this.",
            "Structures that already use it keep it. A draft that uses it cannot be activated.",
        ],
        "action": "Archive fee head",
        "back_url": reverse("fees:head-list"),
    })


@fees_enabled
@administrator_required("fees.change_feehead")
@require_POST
def head_restore(request, pk):
    services.restore_head(get_object_or_404(FeeHead, pk=pk))
    messages.success(request, "Fee head restored.")
    return redirect("fees:head-list")


@fees_enabled
@administrator_required("fees.view_feestructure")
def structure_list(request):
    structures = (
        FeeStructure.objects.select_related("academic_year", "class_grade")
        .annotate(line_count=Count("lines"), total=Sum("lines__amount"))
        .order_by("-academic_year__start_date", "class_grade__display_order", "-created_at")
    )
    return render(request, "fees/structure_list.html", {"structures": structures})


@fees_enabled
@administrator_required("fees.add_feestructure")
def structure_create(request):
    form = FeeStructureForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.instance.created_by = request.user
        structure = form.save()
        messages.success(request, "Draft created. Add the charges below.")
        return redirect("fees:structure-detail", pk=structure.pk)
    return render(request, "fees/structure_form.html", {"form": form})


def _structure(pk):
    return get_object_or_404(
        FeeStructure.objects.select_related("academic_year", "class_grade"), pk=pk
    )


def _detail(request, structure, form=None):
    lines = structure.lines.select_related("head")
    return render(request, "fees/structure_detail.html", {
        "structure": structure,
        "lines": lines,
        "total": lines.aggregate(total=Sum("amount"))["total"],
        "form": form or FeeStructureLineForm(),
    })


@fees_enabled
@administrator_required("fees.view_feestructure")
def structure_detail(request, pk):
    return _detail(request, _structure(pk))


@fees_enabled
@administrator_required("fees.add_feestructureline")
@require_POST
def line_add(request, pk):
    structure = _structure(pk)
    form = FeeStructureLineForm(request.POST)
    if form.is_valid():
        try:
            services.add_line(structure.pk, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Charge added.")
            return redirect("fees:structure-detail", pk=structure.pk)
    return _detail(request, structure, form)


@fees_enabled
@administrator_required("fees.delete_feestructureline")
@require_POST
def line_remove(request, pk):
    line = get_object_or_404(FeeStructureLine, pk=pk)
    try:
        services.remove_line(line.structure_id, line.pk)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Charge removed.")
    return redirect("fees:structure-detail", pk=line.structure_id)


def _change_state(request, pk, change, *, title, lines, action, done):
    structure = _structure(pk)
    url = reverse("fees:structure-detail", args=[structure.pk])
    if request.method == "POST":
        try:
            change(structure.pk, request.user)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, done)
        return redirect(url)
    return render(request, "fees/confirm.html", {
        "title": f"{title}: {structure}", "lines": lines, "action": action, "back_url": url,
    })


@fees_enabled
@administrator_required("fees.change_feestructure")
def structure_activate(request, pk):
    return _change_state(
        request, pk, services.activate, title="Activate", action="Activate structure",
        done="Structure activated.",
        lines=["An active structure and its charges cannot be edited.",
               "To change fees later, retire it and activate a new one."],
    )


@fees_enabled
@administrator_required("fees.change_feestructure")
def structure_retire(request, pk):
    return _change_state(
        request, pk, services.retire, title="Retire", action="Retire structure",
        done="Structure retired.",
        lines=["A retired structure stays on record and cannot be used or activated again."],
    )
