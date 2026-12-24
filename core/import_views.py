"""Phase 7 bulk import views (ADR 0017). Administrators only."""

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import patch_cache_control
from django.views.decorators.http import require_POST

from core import data_access, imports, progress_steps
from core.authorization import administrator_required
from core.forms import ImportUploadForm
from core.models import ImportBatch


@administrator_required("core.view_importbatch")
def import_list(request):
    imports.expire_stale_batches()
    batches = ImportBatch.objects.select_related("academic_year", "uploaded_by")[:50]
    # The original file name is user-controlled and can hold a student's name, so it is working
    # data for whoever may run imports, not batch metadata (Security Gate 4B).
    return render(request, "core/import_list.html", {
        "batches": batches,
        "show_file_name": request.user.has_perm(data_access.RUN_IMPORT),
    })


@administrator_required("core.run_import")
def import_upload(request):
    imports.expire_stale_batches()
    if request.method == "POST":
        form = ImportUploadForm(request.POST, request.FILES)
        if form.is_valid():
            upload = form.cleaned_data["file"]
            try:
                batch = imports.create_batch(
                    user=request.user,
                    file_name=upload.name,
                    data=upload.read(),
                    academic_year=form.cleaned_data["academic_year"],
                    enrollment_start_date=form.cleaned_data["enrollment_start_date"],
                )
            except imports.ImportFileError as problem:
                form.add_error("file", str(problem))
            else:
                return redirect("core:import-detail", pk=batch.pk)
    else:
        form = ImportUploadForm()
    return render(request, "core/import_upload.html", {
        "form": form, "steps": progress_steps.import_steps(),
        "max_students": imports.MAX_STUDENT_ROWS,
    })


@administrator_required("core.view_importbatch")
def import_detail(request, pk):
    # Opening an old batch by URL must not leave its parsed rows in place.
    imports.expire_stale_batches()
    batch = get_object_or_404(
        ImportBatch.objects.select_related("academic_year", "uploaded_by", "finished_by"), pk=pk
    )
    plan = live_errors = None
    new_warnings = []
    results = batch.row_results.all()
    warnings = [r for r in results if r.level == "WARNING"]
    # view_importbatch shows a batch's status, counts and sanitised problems. The staged student
    # rows (names, dates of birth, admission numbers) are the uploader's working data and need
    # run_import, so the preview is only built for them (Security Gate 4B).
    can_run = request.user.has_perm(data_access.RUN_IMPORT)
    if batch.is_pending and can_run:
        plan, live = imports.preview(batch)
        live_errors = [issue for issue in live if issue.level == "ERROR"]
        recorded = {(r.sheet, r.row_number, r.column, r.message) for r in warnings}
        new_warnings = [
            issue for issue in live
            if issue.level == "WARNING"
            and (issue.sheet, issue.row, issue.column[:50], issue.message[:500]) not in recorded
        ]
    return render(request, "core/import_detail.html", {
        "batch": batch,
        "steps": progress_steps.import_steps(batch.status),
        "plan": plan,
        "live_errors": live_errors,
        "new_warnings": new_warnings,
        "needs_review": bool(warnings or new_warnings),
        "errors": [r for r in results if r.level == "ERROR"],
        "warnings": warnings,
        "can_run": can_run,
        "file_label": batch.file_name if can_run else "",
    })


@administrator_required("core.run_import")
@require_POST
def import_commit(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    try:
        batch = imports.commit_batch(
            batch,
            user=request.user,
            warnings_reviewed=request.POST.get("reviewed_warnings") == "yes",
        )
    except imports.CommitError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Imported {batch.summary.get('students', 0)} students.")
    return redirect("core:import-detail", pk=pk)


@administrator_required("core.run_import")
@require_POST
def import_discard(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    if imports.discard_batch(batch, user=request.user):
        messages.info(request, "Import discarded. Nothing was imported.")
    return redirect("core:import-detail", pk=pk)


@administrator_required("core.view_importbatch")
def import_issues_csv(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    response = HttpResponse(imports.issues_csv(batch), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="import-{batch.pk}-problems.csv"'
    # The rows can hold student and guardian names and phones; the middleware only marks HTML
    # no-store, so a shared browser must be told not to keep this file (audit 18 ERR-03).
    patch_cache_control(response, no_store=True, private=True)
    return response


@administrator_required("core.run_import")
def import_template(request):
    response = HttpResponse(
        imports.template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="everclass-erp-import-template.xlsx"'
    return response
