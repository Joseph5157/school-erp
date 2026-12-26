"""Phase 7 Gate 3 office views: announcements (ADR 0015). Administrators only."""

import hashlib

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html

from core import announcements, notifications, one_time_forms
from core.authorization import administrator_required
from core.forms import AnnouncementForm, WithdrawalForm
from core.models import Announcement, School
from core.tables import Column, build_table, parse_choice, search_text

STATUS_CHOICES = [("live", "Live"), ("withdrawn", "Withdrawn")]

ANNOUNCEMENT_COLUMNS = (
    Column("Published", "published", ("published_at",)),
    Column("Title", "title", ("title",)),
    Column("Audience", "audience", ("audience", "class_grade__display_order",
                                    "section__class_grade__display_order", "section__name")),
    Column("Status", "status", ("withdrawn_at",)),
)


def _announcements():
    return Announcement.objects.select_related(
        "class_grade", "section__class_grade", "published_by", "withdrawn_by")


@administrator_required("core.view_announcement")
def announcement_list(request):
    query = search_text(request)
    status = parse_choice(request, "status", STATUS_CHOICES)
    audience = parse_choice(request, "audience", Announcement.Audience.choices)
    notices = _announcements()
    if query:
        notices = notices.filter(Q(title__icontains=query) | Q(body__icontains=query))
    if status:
        notices = notices.filter(withdrawn_at__isnull=(status == "live"))
    if audience:
        notices = notices.filter(audience=audience)
    table = build_table(request, notices, ANNOUNCEMENT_COLUMNS, "-published")
    return render(request, "core/announcement_list.html", {
        "table": table, "query": query, "status": status, "audience": audience,
        "status_choices": STATUS_CHOICES, "audience_choices": Announcement.Audience.choices,
    })


def _copy_source(request):
    """The notice named by ?from=, if this user may read it. Creating alone does not allow that."""
    source = request.GET.get("from", "")
    if not (source.isascii() and source.isdigit() and len(source) <= 18):
        return None
    if not request.user.has_perm("core.view_announcement"):
        return None
    return Announcement.objects.filter(pk=source).first()


# Publishing goes out to families at once, so Back-then-Publish must not post the same notice twice.
# Each draft gets its own one-time token: two different drafts in two tabs don't block each other.
_PUBLISH_PURPOSE = "announcement-publish:"
_KEEP_PUBLISH_TOKENS = 20


def _publish_purpose(data):
    class_grade, section = data.get("class_grade"), data.get("section")
    draft = "\x1f".join([  # unit separator: "a"+"bc" and "ab"+"c" stay different drafts
        data["title"].strip(), data["body"].strip(), data["audience"],
        str(class_grade.pk if class_grade else ""), str(section.pk if section else ""),
    ])
    return _PUBLISH_PURPOSE + hashlib.sha256(draft.encode()).hexdigest()[:16]


def _publish_token(request, purpose):
    """The draft's token. Previewing a draft makes it the newest; only the newest 20 are kept."""
    token = one_time_forms.token_for(request, purpose)
    tokens = request.session[one_time_forms.SESSION_KEY]
    tokens[purpose] = tokens.pop(purpose)  # move to the end: dicts keep insertion order
    drafts = [key for key in tokens if key.startswith(_PUBLISH_PURPOSE)]
    for old in drafts[:-_KEEP_PUBLISH_TOKENS]:
        del tokens[old]
    request.session.modified = True
    return token


def _published_copy(request, data):
    """The notice this user already published from exactly this draft, or None."""
    audience = data["audience"]
    return (
        Announcement.objects.filter(
            published_by=request.user, title=data["title"].strip(), body=data["body"].strip(),
            audience=audience,
            class_grade=data.get("class_grade") if audience == Announcement.Audience.CLASS else None,
            section=data.get("section") if audience == Announcement.Audience.SECTION else None,
        ).order_by("-pk").first()
    )


def _already_published(request, notice):
    messages.info(request, "This notice was already published, so it was not sent again.")
    if request.user.has_perm("core.view_announcement"):
        return redirect("core:announcement-detail", pk=notice.pk)
    return redirect("core:announcement-create")


@administrator_required("core.add_announcement")
def announcement_create(request):
    """Form -> preview -> publish. Nothing is stored until `confirm` is posted, and
    confirm re-validates everything the preview carried in hidden fields."""
    if request.method != "POST":
        source = _copy_source(request)
        initial = {}
        if source is not None:
            # An archived class or section is no longer on the form, so it is simply not chosen.
            initial = {
                "title": source.title, "body": source.body, "audience": source.audience,
                "class_grade": source.class_grade_id, "section": source.section_id,
            }
        return render(request, "core/announcement_form.html", {
            "form": AnnouncementForm(initial=initial), "copied_from": source,
        })
    if "edit" in request.POST:
        # Back from the preview: refill the form without showing validation noise.
        form = AnnouncementForm(initial=request.POST.dict())
        return render(request, "core/announcement_form.html", {"form": form})
    form = AnnouncementForm(request.POST)
    if not form.is_valid():
        return render(request, "core/announcement_form.html", {"form": form})
    purpose = _publish_purpose(form.cleaned_data)
    if "confirm" in request.POST:
        # A stale token alone never blocks a send: only a notice this draft already made does.
        # (A very old preview whose token was trimmed from the session still publishes.)
        if one_time_forms.is_repeat(request, purpose):
            copy = _published_copy(request, form.cleaned_data)
            if copy is not None:
                return _already_published(request, copy)
        notice = announcements.publish(actor=request.user, **form.cleaned_data)
        messages.success(request, "Notice published. Guardians can read it in the portal now.")
        return redirect("core:announcement-detail", pk=notice.pk)
    data = form.cleaned_data
    audience = data["audience"]
    is_class = audience == Announcement.Audience.CLASS
    is_section = audience == Announcement.Audience.SECTION
    preview = Announcement(
        title=data["title"].strip(), body=data["body"].strip(), audience=audience,
        class_grade=data["class_grade"] if is_class else None,
        section=data["section"] if is_section else None,
    )
    counts = announcements.preview_counts(
        audience=audience, class_grade=data["class_grade"], section=data["section"])
    return render(request, "core/announcement_preview.html", {
        "form": form, "notice": preview, "counts": counts,
        "one_time_token": _publish_token(request, purpose),
    })


@administrator_required("core.view_announcement")
def announcement_detail(request, pk):
    notice = get_object_or_404(_announcements(), pk=pk)
    assist = notifications.school_mode() == School.NotificationMode.ASSIST
    can_send = request.user.has_perm("core.send_notification")
    message_counts = announcements.message_counts(notice) if can_send else None
    return render(request, "core/announcement_detail.html", {
        "notice": notice,
        "counts": announcements.audience_counts(notice),
        "can_prepare": assist and can_send and not notice.is_withdrawn,
        "message_counts": message_counts,
    })


def _stale_notice(notice, *, preparing):
    """Message for a notice that can no longer take this action, else None."""
    if notice.is_withdrawn:
        return ("This notice has been withdrawn." if preparing
                else "This notice has already been withdrawn.")
    if preparing and notifications.school_mode() != School.NotificationMode.ASSIST:
        return "WhatsApp sending is switched off for this school."
    return None


@administrator_required("core.send_notification")
def announcement_prepare(request, pk):
    notice = get_object_or_404(Announcement, pk=pk)
    stale = _stale_notice(notice, preparing=True)
    if stale:
        messages.error(request, stale)
        return redirect("core:announcement-detail", pk=pk)
    if request.method == "POST":
        try:
            result = announcements.prepare_messages(notice)
        except ValidationError as problem:
            messages.error(request, problem.messages[0])
        else:
            text = (f"Messages ready on the Message queue page: {result['prepared']}. "
                    f"Not sent (no WhatsApp consent): {result['skipped']}.")
            if result["done"]:
                text += f" Already sent or dismissed: {result['done']}."
            if result["failed"]:
                text += f" Could not prepare: {result['failed']}."
            messages.success(request, format_html(
                '{} <a href="{}">Open the Message queue</a>.',
                text, reverse("core:notifications-to-send")))
        return redirect("core:announcement-detail", pk=pk)
    return render(request, "core/announcement_prepare_confirm.html", {
        "notice": notice, "counts": announcements.audience_counts(notice),
    })


@administrator_required("core.withdraw_announcement")
def announcement_withdraw(request, pk):
    notice = get_object_or_404(Announcement, pk=pk)
    stale = _stale_notice(notice, preparing=False)
    if stale:
        messages.error(request, stale)
        return redirect("core:announcement-detail", pk=pk)
    form = WithdrawalForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            announcements.withdraw(notice, actor=request.user, reason=form.cleaned_data["reason"])
        except ValidationError as problem:
            messages.error(request, problem.messages[0])
        else:
            messages.info(request, "Notice withdrawn. Guardians no longer see it.")
        return redirect("core:announcement-detail", pk=pk)
    return render(request, "core/announcement_withdraw_confirm.html", {
        "notice": notice, "form": form,
    })
