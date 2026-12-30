import datetime
import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator

from accounts.usernames import USERNAME_HELP
from core import school_logo
from core.documents import bonafide
from core.models import (
    ENGLISH_NAME_VALIDATOR,
    TEACHERS_GROUP_NAME,
    AcademicEnrollment,
    AcademicSubjectOffering,
    AcademicTerm,
    AcademicYear,
    Announcement,
    Applicant,
    ApplicantGuardian,
    Assessment,
    AttendanceRegister,
    AttendanceStatus,
    ClassGrade,
    GradeBoundary,
    GradingScale,
    Guardian,
    GuardianAccount,
    GuardianContactConsent,
    ResultStatus,
    School,
    SchoolCalendarDay,
    Section,
    Student,
    StudentGuardian,
    Subject,
    TimetablePeriod,
    business_today,
)


class _ParentedChoicesMixin:
    """Render ``data-parent="<pk>"`` on each option, naming the parent record it belongs to.

    ``parent_attr`` is the attribute of the option's record holding the parent's pk
    (for a Section, ``class_grade_id``). ``depends_on`` is the id of the field this one
    narrows by; static/js/erp.js hides the options whose parent does not match.
    Nothing is filtered here: without JavaScript every option stays usable, and the
    form's own clean() still rejects a mismatched pair.
    """

    def __init__(self, *args, parent_attr, depends_on=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.parent_attr = parent_attr
        if depends_on:
            self.attrs["data-erp-depends-on"] = depends_on

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        instance = getattr(value, "instance", None)
        if instance is not None:
            option["attrs"]["data-parent"] = getattr(instance, self.parent_attr)
        return option


class ParentedSelect(_ParentedChoicesMixin, forms.Select):
    pass


class ParentedCheckboxSelectMultiple(_ParentedChoicesMixin, forms.CheckboxSelectMultiple):
    pass


class SchoolForm(forms.ModelForm):
    SELECTABLE_MODES = (School.NotificationMode.PORTAL_ONLY, School.NotificationMode.ASSIST)
    CHANNEL_LABELS = {
        School.NotificationMode.ASSIST: "Prepare WhatsApp messages for office staff to send",
    }
    CHANNEL_HELP = (
        "The ERP prepares approved message content. It does not send WhatsApp messages "
        "automatically. Office staff review the message and record whether it was sent or skipped. "
        "With Portal only, guardians see messages after signing in to the Guardian Portal."
    )

    class Meta:
        model = School
        fields = ["name", "address", "affiliation_number", "principal_name",
                  "register_cutoff", "notification_channel"]
        widgets = {
            "notification_channel": forms.RadioSelect,
            "address": forms.Textarea(attrs={"rows": 3}),
            "register_cutoff": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A blank cut-off keeps the default (see clean_register_cutoff).
        self.fields["register_cutoff"].required = False
        # Labels and help are wording only; the stored values (PORTAL_ONLY, ASSIST) are unchanged.
        self.fields["notification_channel"].choices = [
            (value, self.CHANNEL_LABELS.get(value, label))
            for value, label in School.NotificationMode.choices
            if value in self.SELECTABLE_MODES
        ]
        self.fields["notification_channel"].help_text = self.CHANNEL_HELP

    def clean_register_cutoff(self):
        value = self.cleaned_data.get("register_cutoff")
        if value is None:
            return self.instance.register_cutoff or School._meta.get_field("register_cutoff").default
        return value

    def clean_notification_channel(self):
        mode = self.cleaned_data["notification_channel"]
        if mode == School.NotificationMode.ASSIST and not settings.PORTAL_BASE_URL:
            raise forms.ValidationError(
                "Set the portal address (PORTAL_BASE_URL) before sending WhatsApp messages."
            )
        return mode


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ["name", "start_date", "end_date", "saturdays_instructional"]
        labels = {"saturdays_instructional": "Saturdays are instructional days"}
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }


class SchoolCalendarDayForm(forms.ModelForm):
    """Record one calendar exception for a specific Academic Year.

    `academic_year` comes from the URL, not the request body
    (docs/adr/0008-phase-2-school-calendar-rules.md).
    """

    is_instructional = forms.TypedChoiceField(
        label="Type",
        choices=[
            ("False", "Holiday / closure (no attendance expected)"),
            ("True", "Extra instructional day (e.g. working Saturday)"),
        ],
        coerce=lambda value: value == "True",
        widget=forms.RadioSelect,
    )

    class Meta:
        model = SchoolCalendarDay
        fields = ["date", "is_instructional", "label"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        if academic_year is not None:
            self.instance.academic_year = academic_year

    def clean(self):
        cleaned_data = super().clean()
        # The (academic_year, date) uniqueness rule cannot be seen by the
        # automatic unique check because academic_year is not a form field.
        date = cleaned_data.get("date")
        if date and SchoolCalendarDay.objects.filter(
            academic_year=self.instance.academic_year, date=date
        ).exists():
            raise ValidationError(
                {"date": "This date already has a calendar exception for this Academic Year."}
            )
        return cleaned_data


class SchoolCalendarDayLabelForm(forms.ModelForm):
    """Change only the label of an existing calendar exception."""

    class Meta:
        model = SchoolCalendarDay
        fields = ["label"]


class CalendarDateCheckForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ["name", "code", "is_active"]
        labels = {"is_active": "Active"}
        help_texts = {
            "name": "Renaming applies to draft and future assessments. Finalized results keep "
                    "the name they were finalized with.",
            "code": "Optional short code, e.g. MATH. Stored in capitals.",
        }


class AcademicTermForm(forms.ModelForm):
    """Create or change a Term; `academic_year` comes from the URL."""

    class Meta:
        model = AcademicTerm
        fields = ["name", "start_date", "end_date", "display_order"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        if academic_year is not None:
            self.instance.academic_year = academic_year

    def clean(self):
        cleaned_data = super().clean()
        year = self.instance.academic_year
        for field in ("name", "display_order"):
            value = cleaned_data.get(field)
            if value in (None, ""):
                continue
            clash = AcademicTerm.objects.filter(academic_year=year, **{field: value})
            if self.instance.pk is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error(field, "Another Term in this Academic Year already uses this.")
        return cleaned_data


class FieldAccessibilityMixin:
    """Wire the ids written by partials/_form_field.html onto the inputs.

    The partial renders helper text as `<id>_helptext` and errors as `<id>_error`.
    This links them to the input (`aria-describedby`), flags invalid inputs
    (`aria-invalid`) and starts focus on the first invalid input (`autofocus`),
    all server-rendered so the form works with JavaScript off (UI_DESIGN_RULES 6).
    """

    focus_summary = False  # True when only non-field errors exist: focus the summary

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._describe_fields()

    def _describe_fields(self):
        for name, field in self.fields.items():
            # erp.js turns off the browser's pop-up checks on forms holding this marker,
            # so errors come back through the summary and aria wiring above.
            field.widget.attrs["data-erp-validate"] = "server"
            bound = self[name]
            ids = []
            if field.help_text:
                ids.append(f"{bound.auto_id}_helptext")
            if self.is_bound and self._errors is not None and name in self._errors:
                ids.append(f"{bound.auto_id}_error")
            if ids:
                field.widget.attrs["aria-describedby"] = " ".join(ids)
            else:
                field.widget.attrs.pop("aria-describedby", None)

    def apply_error_state(self):
        """Mark invalid inputs and pick the focus target; call again after `add_error`."""
        self._describe_fields()
        for field in self.fields.values():
            field.widget.attrs.pop("aria-invalid", None)
            field.widget.attrs.pop("autofocus", None)
        invalid = [name for name in self.fields if name in self.errors]
        for name in invalid:
            self.fields[name].widget.attrs["aria-invalid"] = "true"
        if invalid:
            self.fields[invalid[0]].widget.attrs["autofocus"] = True
        self.focus_summary = bool(self.errors) and not invalid

    def full_clean(self):
        super().full_clean()
        self.apply_error_state()


class SchoolLogoForm(FieldAccessibilityMixin, forms.Form):
    """Upload or replace the school logo (ADR 0020). The view stores the result.

    Audit 19: the chooser offers PNG/JPEG only and carries the limits so erp.js can warn before
    previewing; `accept` is advisory, the server still decodes and checks every file.
    """

    image = forms.FileField(
        label="Logo image",
        help_text="PNG or JPEG, up to 512 KB and 2000 × 2000 pixels. It is stored "
                  "at most 600 pixels wide.",
        widget=forms.FileInput(attrs={
            "accept": "image/png,image/jpeg,.png,.jpg,.jpeg",
            "data-erp-max-bytes": school_logo.MAX_UPLOAD_BYTES,
            "data-erp-max-px": school_logo.MAX_DIMENSION,
        }),
    )

    def clean_image(self):
        data = school_logo.read_upload(self.cleaned_data["image"])
        school_logo.normalize(data)  # surface problems as field errors
        return data


class TimetablePeriodForm(FieldAccessibilityMixin, forms.ModelForm):
    """Create or change a Period; the Academic Year is fixed by the URL or the record."""

    DUPLICATE_MESSAGES = {
        "sequence": "Another period in this Academic Year already uses this order number. "
        "Choose a different one.",
        "label": "Another period in this Academic Year already uses this label. "
        "Choose a different one.",
    }

    class Meta:
        model = TimetablePeriod
        fields = ["sequence", "label"]
        widgets = {"sequence": forms.NumberInput(attrs={"min": 1, "inputmode": "numeric"})}
        help_texts = {
            "sequence": "Position in the school day (1 is first). Periods are ordered by this.",
            "label": "The name shown on timetables, for example P1.",
        }
        error_messages = {
            "sequence": {
                "required": "Enter a position, for example 1.",
                "invalid": "Enter a whole number, for example 1.",
                "min_value": "Enter a position of 1 or more.",
                "max_value": "Enter a smaller position (32767 at most).",
            },
            "label": {"required": "Enter a label, for example P1."},
        }

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        if academic_year is not None:
            self.instance.academic_year = academic_year
        # Django derives min=0 from the unsigned column; a period starts at 1.
        self.fields["sequence"].widget.attrs["min"] = 1

    def clean(self):
        cleaned_data = super().clean()
        year = self.instance.academic_year
        for field in ("sequence", "label"):
            value = cleaned_data.get(field)
            if value in (None, ""):
                continue
            clash = TimetablePeriod.objects.filter(academic_year=year, **{field: value})
            if self.instance.pk is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error(field, self.DUPLICATE_MESSAGES[field])
        return cleaned_data


_DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def _long_date(value):
    return f"{value.day} {value:%b %Y}"


class ScheduleDateForm(FieldAccessibilityMixin, forms.Form):
    """The one date the weekly grid represents (TDB-4D). Not a domain field."""

    date = forms.DateField(
        label="Schedule date",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="The timetable in force on this date is shown.",
        error_messages={"required": "Enter a date.", "invalid": "Enter a valid date."},
    )

    def __init__(self, *args, academic_year, **kwargs):
        super().__init__(*args, **kwargs)
        self.academic_year = academic_year

    def clean_date(self):
        value = self.cleaned_data["date"]
        year = self.academic_year
        if not year.contains(value):
            raise ValidationError(
                f"Choose a date between {_long_date(year.start_date)} and "
                f"{_long_date(year.end_date)}, inside {year.name}."
            )
        return value


class ReportDateForm(ScheduleDateForm):
    """The one date the timetable issues report is evaluated on (TDB-4E)."""

    date = forms.DateField(
        label="Report date",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        help_text="Slots with no teacher are checked on this date. Teacher clashes are "
        "listed for the whole Academic Year and marked against it.",
        error_messages={"required": "Enter a date.", "invalid": "Enter a valid date."},
    )


class OfferingChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.subject.name


def _section_offerings(academic_year, section):
    return (
        AcademicSubjectOffering.objects.for_section(academic_year, section)
        .select_related("subject")
        .order_by("subject__name")
    )


def _offering_field(help_text):
    return OfferingChoiceField(
        queryset=AcademicSubjectOffering.objects.none(),
        label="Subject",
        help_text=help_text,
        error_messages={
            "required": "Choose a Subject.",
            "invalid_choice": "Choose one of the Subjects offered to this Section this year.",
        },
    )


class TimetableSlotCreateForm(FieldAccessibilityMixin, forms.Form):
    """Add a slot to one cell; period, weekday and Section come from the URL."""

    offering = _offering_field("Only Subjects offered to this Section this year are listed.")
    start_date = forms.DateField(
        label="Start date", widget=_DATE_WIDGET,
        help_text="First day the slot applies. It cannot be in the past.",
        error_messages={"required": "Enter a start date.", "invalid": "Enter a valid date."},
    )
    end_date = forms.DateField(
        label="End date", required=False, widget=_DATE_WIDGET,
        help_text="Last day the slot applies, inclusive. Optional: blank runs to the end of "
        "the Academic Year.",
        error_messages={"invalid": "Enter a valid date."},
    )

    def __init__(self, *args, academic_year, section, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.today = today
        self.fields["offering"].queryset = _section_offerings(academic_year, section)

    def clean_start_date(self):
        value = self.cleaned_data["start_date"]
        if value < self.today:
            raise ValidationError(
                f"This date is in the past. Choose {_long_date(self.today)} or later: the "
                "timetable only changes going forward."
            )
        return value

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date cannot be before the start date.")
        return cleaned


class TimetableSlotChangeForm(FieldAccessibilityMixin, forms.Form):
    """Replace a slot from a date: the old row is ended the day before (TDB-4B).

    Period, weekday and Section stay fixed; only the Subject, the start of the
    replacement and its optional end are chosen.
    """

    offering = _offering_field("Only Subjects offered to this Section this year are listed.")
    effective_from = forms.DateField(
        label="Effective from", widget=_DATE_WIDGET,
        error_messages={"required": "Enter the first day of the change.",
                        "invalid": "Enter a valid date."},
    )
    end_date = forms.DateField(
        label="End date", required=False, widget=_DATE_WIDGET,
        help_text="Last day the new slot applies, inclusive. Optional: blank runs to the end "
        "of the Academic Year.",
        error_messages={"invalid": "Enter a valid date."},
    )

    def __init__(self, *args, slot, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.slot = slot
        self.today = today
        started = slot.start_date <= today
        self.min_date = (
            max(today, slot.start_date + datetime.timedelta(days=1)) if started else today
        )
        self.fields["offering"].queryset = _section_offerings(
            slot.period.academic_year, slot.section
        )
        self.fields["effective_from"].help_text = (
            "The old slot's history is kept; it ends the day before this date. "
            f"The earliest date is {_long_date(self.min_date)}."
            if started
            else "This slot has not started, so it is replaced from this date."
        )
        # BoundField copies help_text when first built; rebuild so the new text renders.
        self._bound_fields_cache.pop("effective_from", None)
        self._describe_fields()
        self.initial.setdefault("offering", slot.offering_id)
        self.initial.setdefault("effective_from", self.min_date if started else slot.start_date)
        self.initial.setdefault("end_date", slot.end_date)

    def clean_effective_from(self):
        value = self.cleaned_data["effective_from"]
        if value < self.min_date:
            raise ValidationError(
                f"This date is in the past. Choose {_long_date(self.min_date)} or later: "
                "history is never rewritten."
            )
        last = self.slot.end_date
        if self.slot.start_date <= self.today and last is not None and value > last:
            raise ValidationError(
                f"This slot has already ended (last day {_long_date(last)}). Choose a date "
                "up to then, or add a new slot."
            )
        return value

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("effective_from"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error("end_date", "End date cannot be before the effective-from date.")
        return cleaned


class TimetableSlotEndForm(FieldAccessibilityMixin, forms.Form):
    """End a slot on a date (inclusive). It can only be shortened, never extended."""

    end_date = forms.DateField(
        label="Last day", widget=_DATE_WIDGET,
        help_text="The last day the slot applies, inclusive: the slot still runs on this day.",
        error_messages={"required": "Enter the last day.", "invalid": "Enter a valid date."},
    )

    def __init__(self, *args, slot, today, **kwargs):
        super().__init__(*args, **kwargs)
        self.slot = slot
        self.min_date = max(today, slot.start_date)
        self.today = today
        self.initial.setdefault("end_date", self.min_date)

    def clean_end_date(self):
        value = self.cleaned_data["end_date"]
        if value < self.min_date:
            raise ValidationError(
                f"This date is in the past. Choose {_long_date(self.min_date)} or later: "
                "history is never rewritten."
            )
        if self.slot.end_date is not None and value > self.slot.end_date:
            raise ValidationError(
                f"A slot can only be ended earlier, not extended. It already ends on "
                f"{_long_date(self.slot.end_date)}."
            )
        return value


class SubjectOfferingForm(forms.Form):
    """Offer a Subject to a Class/Grade in an Academic Year, optionally to some Sections.

    Leaving every Section unticked means the offering applies to all Sections
    of the Grade (ADR 0009).
    """

    class_grade = forms.ModelChoiceField(queryset=ClassGrade.objects.active(), label="Class/Grade")
    subject = forms.ModelChoiceField(queryset=Subject.objects.filter(is_active=True))
    sections = forms.ModelMultipleChoiceField(
        queryset=Section.objects.active().select_related("class_grade"),
        required=False,
        widget=ParentedCheckboxSelectMultiple(
            parent_attr="class_grade_id", depends_on="id_class_grade"
        ),
        help_text="Leave all unticked to offer the Subject to every Section of the Grade.",
    )
    display_order = forms.IntegerField(
        min_value=1,
        required=False,
        label="Report card position",
        help_text=(
            "Where this Subject appears on report cards for the Class/Grade: 1 is shown first "
            "(for example first language, second language, third language, then the other "
            "Subjects). Each Subject in a Class/Grade needs a different number. Applies to "
            "report cards published from now on; released report cards keep their order. "
            "Leave blank to place a new Subject last."
        ),
    )

    def __init__(self, *args, academic_year=None, offering=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.academic_year = academic_year
        self.offering = offering
        if offering is not None:
            # Grade and Subject are fixed once offered; only the scope and order change.
            del self.fields["class_grade"]
            del self.fields["subject"]
            self.fields["sections"].queryset = offering.class_grade.sections.active_or(
                offering.sections.values("pk")
            )
            order_field = self.fields["display_order"]
            order_field.help_text = order_field.help_text.replace(
                "place a new Subject last", "keep the current number"
            )
            if not self.is_bound:
                self.fields["sections"].initial = list(offering.sections)
                self.fields["display_order"].initial = offering.display_order

    def clean(self):
        cleaned_data = super().clean()
        grade = (
            self.offering.class_grade if self.offering else cleaned_data.get("class_grade")
        )
        sections = cleaned_data.get("sections") or []
        if grade is not None and any(s.class_grade_id != grade.pk for s in sections):
            self.add_error("sections", "Every Section must belong to the selected Class/Grade.")
        subject = cleaned_data.get("subject")
        if (
            self.offering is None
            and grade is not None
            and subject is not None
            and AcademicSubjectOffering.objects.filter(
                academic_year=self.academic_year, class_grade=grade, subject=subject
            ).exists()
        ):
            raise ValidationError("This Subject is already offered to this Class/Grade this year.")
        return cleaned_data


class ClassTeacherAssignForm(forms.Form):
    """Make a teacher class teacher of a Section from a date (ADR 0011)."""

    section = forms.ModelChoiceField(queryset=Section.objects.active().select_related("class_grade"))
    teacher = forms.ModelChoiceField(queryset=get_user_model().objects.none())
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.academic_year = academic_year
        self.fields["teacher"].queryset = (
            get_user_model()
            .objects.filter(groups__name=TEACHERS_GROUP_NAME, is_active=True)
            .order_by("username")
        )
        self.fields["teacher"].label_from_instance = (
            lambda user: f"{user.get_full_name() or user.username} ({user.username})"
        )


class ClassTeacherEndForm(forms.Form):
    end_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Last day (inclusive) this teacher is class teacher.",
    )


class AssignmentEndForm(forms.Form):
    end_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Last day (inclusive) this teacher owns the marks for this Subject and Section.",
    )


class TeacherAssignmentForm(forms.Form):
    """Assign, or reassign from a date, the teacher who enters results for one
    offering in one Section (ADR 0018)."""

    teacher = forms.ModelChoiceField(queryset=get_user_model().objects.none())
    offering = forms.ModelChoiceField(
        queryset=AcademicSubjectOffering.objects.none(),
        label="Subject offering",
        widget=ParentedSelect(parent_attr="class_grade_id"),
    )
    section = forms.ModelChoiceField(
        queryset=Section.objects.active().select_related("class_grade"),
        widget=ParentedSelect(parent_attr="class_grade_id", depends_on="id_offering"),
    )
    start_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="If the Subject and Section already have a teacher on this date, "
        "that assignment ends the day before.",
    )

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.academic_year = academic_year
        self.fields["teacher"].queryset = (
            get_user_model()
            .objects.filter(groups__name=TEACHERS_GROUP_NAME, is_active=True)
            .order_by("username")
        )
        self.fields["teacher"].label_from_instance = (
            lambda user: f"{user.get_full_name() or user.username} ({user.username})"
        )
        if academic_year is not None:
            self.fields["offering"].queryset = AcademicSubjectOffering.objects.filter(
                academic_year=academic_year
            ).select_related("class_grade", "subject", "academic_year")

    def clean(self):
        cleaned_data = super().clean()
        offering = cleaned_data.get("offering")
        section = cleaned_data.get("section")
        if offering is None or section is None:
            return cleaned_data
        if not offering.applies_to(section):
            self.add_error("section", "This Section does not take this Subject offering.")
        return cleaned_data


class GradingScaleForm(forms.Form):
    """Name a grading scale and choose the Grades it applies to."""

    name = forms.CharField(max_length=100)
    class_grades = forms.ModelMultipleChoiceField(
        queryset=ClassGrade.objects.active(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Applies to Class/Grades",
        help_text="Each Grade can use only one scale per Academic Year.",
    )

    def __init__(self, *args, academic_year=None, scale=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.academic_year = academic_year
        self.scale = scale
        if scale is not None:
            self.fields["class_grades"].queryset = ClassGrade.objects.active_or(
                scale.class_grades.values("pk")
            )
        if scale is not None and not self.is_bound:
            self.fields["name"].initial = scale.name
            self.fields["class_grades"].initial = list(scale.class_grades)

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = GradingScale.objects.filter(academic_year=self.academic_year, name=name)
        if self.scale is not None:
            clash = clash.exclude(pk=self.scale.pk)
        if clash.exists():
            raise ValidationError("Another scale in this Academic Year has this name.")
        return name


class GradeBoundaryForm(forms.ModelForm):
    class Meta:
        model = GradeBoundary
        fields = ["min_percentage", "label"]
        labels = {"min_percentage": "From percentage", "label": "Grade"}

    def __init__(self, *args, scale=None, **kwargs):
        super().__init__(*args, **kwargs)
        if scale is not None:
            self.instance.scale = scale

    def clean(self):
        cleaned_data = super().clean()
        scale = self.instance.scale
        for field in ("label", "min_percentage"):
            value = cleaned_data.get(field)
            if value not in (None, "") and scale.boundaries.filter(**{field: value}).exists():
                self.add_error(field, "This scale already has a band with this value.")
        return cleaned_data


class AssessmentForm(forms.ModelForm):
    """Plan an assessment in one Academic Year (ADR 0009)."""

    class Meta:
        model = Assessment
        fields = [
            "term", "offering", "section", "name", "assessment_date",
            "maximum_marks", "pass_mark",
        ]
        labels = {"offering": "Subject"}
        help_texts = {"pass_mark": "Optional. Leave empty for no pass/fail."}
        widgets = {"assessment_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        year = academic_year or (self.instance.term.academic_year if self.instance.pk else None)
        if year is not None:
            self.fields["term"].queryset = year.terms.all()
            self.fields["offering"].queryset = AcademicSubjectOffering.objects.filter(
                academic_year=year
            ).select_related("class_grade", "subject", "academic_year")
        self.fields["section"].queryset = Section.objects.active_or(
            [self.instance.section_id] if self.instance.pk else []
        ).select_related("class_grade")
        if self.instance.pk and self.instance.is_locked:
            for name in ("term", "offering", "section", "assessment_date", "maximum_marks"):
                self.fields[name].disabled = True


class FilterLabelsMixin:
    """Filter toolbars: labels without a trailing colon."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)


PROGRESS_MARKING = "marking"
PROGRESS_READY = "ready"


class AssessmentFilterForm(FilterLabelsMixin, forms.Form):
    term = forms.ModelChoiceField(
        queryset=AcademicTerm.objects.none(), required=False, empty_label="All terms"
    )
    status = forms.ChoiceField(
        choices=[("", "Any status"), *Assessment.Status.choices], required=False
    )
    section = forms.ModelChoiceField(
        queryset=Section.objects.select_related("class_grade"), required=False,
        empty_label="All sections",
    )
    # Option A3: "due by today" and the marking progress of a due DRAFT. Both use the single
    # business date the view works out per request (core.assessment_progress).
    due = forms.BooleanField(required=False, label="Due by today")
    progress = forms.ChoiceField(
        choices=[
            ("", "Any progress"),
            (PROGRESS_MARKING, "Marking in progress"),
            (PROGRESS_READY, "Ready to finalize"),
        ],
        required=False,
    )

    # A checkbox widget turns any text except "true"/"false" into True, so the raw value is read
    # here: "1", "true" and "on" mean due by today; "", "0" and "false" mean off; anything else
    # makes the form invalid and no filter is applied.
    DUE_ON = {"1", "true", "on"}
    DUE_OFF = {"", "0", "false"}

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        if academic_year is not None:
            self.fields["term"].queryset = academic_year.terms.all()

    def clean_due(self):
        raw = self.data.get(self.add_prefix("due"), "") if self.is_bound else ""
        raw = str(raw).strip().lower()
        if raw not in self.DUE_ON | self.DUE_OFF:
            raise ValidationError("Tick the box, or leave it empty.")
        return raw in self.DUE_ON

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("progress") and cleaned_data.get("status") == Assessment.Status.FINALIZED:
            self.add_error(
                "progress", "Marking progress applies only to draft assessments, not finalized ones."
            )
        return cleaned_data


def _plain_score(score):
    """A saved score without trailing zeros for the input box: 20.00 -> 20, 16.50 -> 16.5."""
    if score is None:
        return None
    if score == score.to_integral_value():
        return int(score)  # normalize() alone would turn 20 into 2E+1
    return score.normalize()


def result_value(status, score):
    """One marks row as marks autosave compares it (Option B OD-B1): `(status, Decimal or None)`.

    "" means not entered. Absent never carries a score, and "42", "42.0" and "42.00" are equal.
    Raises ValueError for a status or score the entry page could not have sent.
    """
    status = status or ""
    if status not in ("", *ResultStatus.values):
        raise ValueError("unknown status")
    if status == ResultStatus.ABSENT or score in (None, ""):
        return status, None
    try:
        number = Decimal(str(score))
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not number.is_finite():
        raise ValueError("not a number")
    return status, number


def plain_result_value(value):
    """`(status, score)` from `result_value` as the strings the entry page shows and posts."""
    status, score = value
    plain = _plain_score(score)
    return status, "" if plain is None else str(plain)


class ResultEntryForm(FieldAccessibilityMixin, forms.Form):
    """Bulk DRAFT marks entry for an assessment's date-effective roster.

    One optional status (Marked/Absent) and score per Student, pre-filled
    from saved results. A score with no status counts as Marked; Absent takes
    no score; unanswered rows stay unmarked (never Absent).
    """

    def __init__(self, *args, assessment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.assessment = assessment
        saved = {r.academic_enrollment_id: r for r in assessment.results.all()}
        self.saved = saved
        self.enrollments = list(assessment.roster())
        for enrollment in self.enrollments:
            result = saved.get(enrollment.pk)
            self.fields[self.status_name(enrollment)] = forms.ChoiceField(
                # A saved result cannot be un-entered here, so do not offer it.
                choices=(list(ResultStatus.choices) if result
                         else [("", "Not entered"), *ResultStatus.choices]),
                required=False,
                label=str(enrollment.student),
                initial=result.status if result else "",
                widget=forms.RadioSelect,
            )
            self.fields[self.score_name(enrollment)] = forms.DecimalField(
                required=False,
                min_value=0,
                max_value=assessment.maximum_marks,
                decimal_places=2,
                max_digits=6,
                label=f"Score for {enrollment.student.full_name}",  # read in the error summary
                initial=_plain_score(result.score) if result else None,
                widget=forms.NumberInput(attrs={
                    "step": "0.01", "inputmode": "decimal", "enterkeyhint": "next",
                    "class": "form-control erp-score",
                }),
            )
        self._describe_fields()  # the fields above are added after the mixin's own pass

    def _describe_fields(self):
        # Keep the browser's own number check on this form: a typo such as "1e" reaches the
        # server as an empty score, which would quietly count as "not entered". Server errors
        # (the summary, ids and focus above) still apply after any rejected save.
        super()._describe_fields()
        for field in self.fields.values():
            field.widget.attrs.pop("data-erp-validate", None)

    @staticmethod
    def status_name(enrollment):
        return f"status_{enrollment.pk}"

    @staticmethod
    def score_name(enrollment):
        return f"score_{enrollment.pk}"

    def has_marks_off_roster(self):
        """Were marks sent for a Student this form has no row for? Then the page was out of
        date (say, the assessment changed Section), and those marks would be dropped silently."""
        return any(
            value.strip() and re.fullmatch(r"(status|score)_\d+", name) and name not in self.fields
            for name, value in self.data.items()
        )

    def clean(self):
        cleaned_data = super().clean()
        for enrollment in self.enrollments:
            status = cleaned_data.get(self.status_name(enrollment))
            score = cleaned_data.get(self.score_name(enrollment))
            if not status and score is not None:
                cleaned_data[self.status_name(enrollment)] = status = ResultStatus.MARKED
            if status == ResultStatus.MARKED and score is None:
                self.add_error(self.score_name(enrollment), "Enter a score or choose Absent.")
            if status == ResultStatus.ABSENT and score is not None:
                self.add_error(self.score_name(enrollment), "An absent Student has no score.")
        return cleaned_data

    def rows(self):
        for enrollment in self.enrollments:
            yield (
                enrollment,
                self[self.status_name(enrollment)],
                self[self.score_name(enrollment)],
            )

    def autosave_rows(self):
        """`rows()` plus each row's last saved value, as the strings marks autosave compares
        against (Option B §4.4 base inputs). Empty strings for a row never saved."""
        for enrollment, status_field, score_field in self.rows():
            result = self.saved.get(enrollment.pk)
            base = (plain_result_value(result_value(result.status, result.score))
                    if result else ("", ""))
            yield enrollment, status_field, score_field, base[0], base[1]

    def counts(self):
        """Display counts: a score with no status is marked; blank is never absent."""
        marked = absent = 0
        for enrollment in self.enrollments:
            status = self[self.status_name(enrollment)].value() or ""
            score = self[self.score_name(enrollment)].value()
            if status == ResultStatus.ABSENT:
                absent += 1
            elif status == ResultStatus.MARKED or score not in (None, ""):
                marked += 1
        total = len(self.enrollments)
        return {"all": total, "marked": marked, "absent": absent,
                "unmarked": total - marked - absent}

    def answers(self):
        for enrollment in self.enrollments:
            status = self.cleaned_data.get(self.status_name(enrollment))
            if status:
                yield enrollment, status, self.cleaned_data.get(self.score_name(enrollment))


class ResultCorrectionForm(forms.Form):
    """Correct one finalized result, with a required reason."""

    status = forms.ChoiceField(choices=ResultStatus.choices, label="Correct result")
    score = forms.DecimalField(
        required=False, min_value=0, decimal_places=2, max_digits=6,
        help_text="Required for Marked; leave empty for Absent.",
    )
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, result=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.result = result
        self.fields["score"].max_value = result.assessment.maximum_marks
        self.fields["score"].validators.append(
            MaxValueValidator(
                result.assessment.maximum_marks
            )
        )
        if not self.is_bound:
            self.fields["status"].initial = result.status
            self.fields["score"].initial = _plain_score(result.score)

    def clean(self):
        cleaned_data = super().clean()
        status, score = cleaned_data.get("status"), cleaned_data.get("score")
        if status == ResultStatus.MARKED and score is None:
            self.add_error("score", "Enter the corrected score.")
        if status == ResultStatus.ABSENT and score is not None:
            self.add_error("score", "An absent Student has no score.")
        return cleaned_data


class OfferedSubjectsLookupForm(forms.Form):
    section = forms.ModelChoiceField(queryset=Section.objects.select_related("class_grade"))
    term = forms.ModelChoiceField(queryset=AcademicTerm.objects.none(), required=False)

    def __init__(self, *args, academic_year=None, **kwargs):
        super().__init__(*args, **kwargs)
        if academic_year is not None:
            self.fields["term"].queryset = academic_year.terms.all()


class ClassGradeForm(forms.ModelForm):
    class Meta:
        model = ClassGrade
        fields = ["name"]
        help_texts = {"name": "Examples: Nursery, LKG, Grade 1."}


class SectionForm(forms.ModelForm):
    """Create a Section within a specific Class/Grade context.

    `class_grade` is supplied by the view from the URL rather than taken from
    the request, so a Section cannot be created against an arbitrary or
    missing Class/Grade. Because `class_grade` is not a form field, Django's
    automatic unique validation cannot see it, so the per-Class/Grade name
    uniqueness rule (docs/adr/0001) is checked explicitly here.
    """

    class Meta:
        model = Section
        fields = ["name"]
        help_texts = {"name": "Examples: A, B, Morning."}

    def __init__(self, *args, class_grade=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.class_grade = class_grade
        if class_grade is not None:
            self.instance.class_grade = class_grade

    def clean_name(self):
        name = self.cleaned_data["name"]
        class_grade = self.class_grade or self.instance.class_grade
        duplicates = Section.objects.filter(class_grade=class_grade, name=name)
        if self.instance.pk is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise ValidationError("A Section with this name already exists for this Class/Grade.")
        return name


class AcademicEnrollmentForm(forms.ModelForm):
    """Create a new ACTIVE Academic Enrollment for a Student.

    `status` is intentionally excluded: a new placement is always ACTIVE, and
    the previous ACTIVE placement is completed by `Student.enroll` rather than
    through this form (docs/adr/0003-phase-1-status-and-transition-rules.md).
    The Section-must-belong-to-Class/Grade rule is checked here for a friendly
    error and again in the model workflow.

    `start_date` is the business-effective date of the new placement
    (docs/adr/0006-academic-enrollment-effective-dating.md). It must be stated
    explicitly; when it replaces a current placement, that placement is closed
    on the day before.
    """

    class Meta:
        model = AcademicEnrollment
        fields = ["academic_year", "class_grade", "section", "start_date"]
        labels = {"start_date": "Effective start date"}
        widgets = {"start_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["class_grade"].queryset = ClassGrade.objects.active()
        self.fields["section"].queryset = Section.objects.active()

    def clean(self):
        cleaned_data = super().clean()
        class_grade = cleaned_data.get("class_grade")
        section = cleaned_data.get("section")
        if class_grade is not None and section is not None:
            if section.class_grade_id != class_grade.pk:
                raise ValidationError(
                    {"section": "Selected Section does not belong to the selected Class/Grade."}
                )
        return cleaned_data


class ApplicantForm(FieldAccessibilityMixin, forms.ModelForm):
    """Register an Applicant.

    `admission_status` is intentionally excluded: the admission state changes
    only through the explicit admission-decision workflow
    (docs/adr/0003-phase-1-status-and-transition-rules.md), so a new
    Applicant is always created as PENDING.
    """

    class Meta:
        model = Applicant
        fields = ["full_name", "date_of_birth", "email", "phone"]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            "phone": forms.TextInput(attrs={"type": "tel"}),
        }


class AdmissionDecisionForm(forms.Form):
    """The explicit admission decision for a pending Applicant.

    Only the two Phase 1 final decisions are offered; PENDING is not a
    choosable value, so this form can never move an Applicant back to
    pending (docs/adr/0003-phase-1-status-and-transition-rules.md).
    """

    decision = forms.ChoiceField(
        choices=[
            (Applicant.AdmissionStatus.ACCEPTED, "Accepted"),
            (Applicant.AdmissionStatus.REJECTED, "Rejected"),
        ]
    )
    reason = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class StudentStatusForm(forms.Form):
    """The explicit Student status change permitted in Phase 1.

    Only the frozen ACTIVE/INACTIVE set is offered
    (docs/adr/0003-phase-1-status-and-transition-rules.md); the model workflow
    rejects unknown values or no-op changes as a second line of defence.
    """

    status = forms.ChoiceField(choices=Student.Status.choices)
    reason = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class StudentReactivateForm(forms.Form):
    """Reactivating a Student needs a reason, which joins the status history."""

    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))


class GuardianForm(forms.ModelForm):
    class Meta:
        model = Guardian
        fields = ["full_name", "phone", "email"]
        widgets = {"phone": forms.TextInput(attrs={"type": "tel"})}


class ApplicantGuardianForm(FieldAccessibilityMixin, forms.ModelForm):
    """Associate a Guardian with a specific Applicant.

    `applicant` is supplied by the view from the URL rather than taken from
    the request, so a relationship cannot be created against an arbitrary or
    missing Applicant. Because `applicant` is not a form field, Django's
    automatic unique validation cannot see it, so the one-Guardian-per-
    Applicant rule is checked explicitly here.
    """

    class Meta:
        model = ApplicantGuardian
        fields = ["guardian", "relationship_type"]

    def __init__(self, *args, applicant=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Chosen through the search on the page, so no dropdown of every Guardian.
        self.fields["guardian"].widget = forms.HiddenInput()
        self.applicant = applicant
        if applicant is not None:
            self.instance.applicant = applicant

    def clean(self):
        cleaned_data = super().clean()
        guardian = cleaned_data.get("guardian")
        if self.applicant is not None and guardian is not None:
            duplicates = ApplicantGuardian.objects.filter(
                applicant=self.applicant, guardian=guardian
            )
            if self.instance.pk is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                raise ValidationError("This Guardian is already associated with this Applicant.")
        return cleaned_data


class StudentGuardianForm(FieldAccessibilityMixin, forms.ModelForm):
    """Associate a Guardian with an existing Student.

    `student` comes from the URL, not the request. It is not a form field, so
    the one-link-per-Guardian rule is checked explicitly, as for Applicants.
    """

    class Meta:
        model = StudentGuardian
        fields = ["guardian", "relationship_type"]

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        # Chosen through the search on the page, so no dropdown of every Guardian.
        self.fields["guardian"].widget = forms.HiddenInput()
        self.student = student
        self.instance.student = student

    def clean(self):
        cleaned_data = super().clean()
        guardian = cleaned_data.get("guardian")
        if guardian is not None and StudentGuardian.objects.current().filter(
            student=self.student, guardian=guardian
        ).exists():
            raise ValidationError("This Guardian is already associated with this Student.")
        return cleaned_data


class StudentGuardianRelationshipForm(FieldAccessibilityMixin, forms.ModelForm):
    """Change only the relationship type of an existing Student-Guardian link."""

    class Meta:
        model = StudentGuardian
        fields = ["relationship_type"]


class AttendanceRegisterForm(forms.ModelForm):
    """Open an attendance register for a Class/Grade + Section and a date.

    The Section-belongs-to-Class/Grade rule is checked here for a friendly
    error and again in the model (docs/adr/0007). The date-within-Academic-Year
    rule and the one-register-per-section-per-date rule are enforced by the
    model's clean/constraints when the form is validated. `status` and the
    submission fields are deliberately not form fields: a register opened
    here is always DRAFT, and submission is a separate Gate 4 workflow.
    """

    class Meta:
        model = AttendanceRegister
        fields = ["academic_year", "class_grade", "section", "date"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "section": ParentedSelect(parent_attr="class_grade_id", depends_on="id_class_grade"),
        }

    PREFILL_FIELDS = ("academic_year", "class_grade", "section")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["class_grade"].queryset = ClassGrade.objects.active()
        self.fields["section"].queryset = Section.objects.active()

    @classmethod
    def prefilled(cls, query):
        """An unbound form pre-filled from a link's query string (Option A1 "Take register").

        Only fills `initial`; nothing is validated or saved until the form is posted. A value
        that does not parse, or names a record outside the field's choices (for example an
        archived Section), is ignored without an error.
        """
        initial = {}
        choices = cls().fields
        for name in cls.PREFILL_FIELDS:
            raw = query.get(name, "")
            # isdigit() is also true for characters int() rejects, such as "²"; ASCII only.
            # The length cap keeps int() from raising on thousands of digits.
            if (raw.isascii() and raw.isdigit() and len(raw) <= 18
                    and choices[name].queryset.filter(pk=int(raw)).exists()):
                initial[name] = int(raw)
        try:
            initial["date"] = datetime.date.fromisoformat(query.get("date", ""))
        except ValueError:
            pass
        return cls(initial=initial)

    def clean(self):
        cleaned_data = super().clean()
        class_grade = cleaned_data.get("class_grade")
        section = cleaned_data.get("section")
        if class_grade is not None and section is not None:
            if section.class_grade_id != class_grade.pk:
                raise ValidationError(
                    {"section": "Selected Section does not belong to the selected Class/Grade."}
                )
        return cleaned_data


class AttendanceCaptureForm(forms.Form):
    """Mark the date-effective roster of a DRAFT register.

    One optional PRESENT/ABSENT choice and one optional absence note per
    roster enrollment, pre-filled from any existing entries. Unanswered rows
    stay unmarked (a draft may be incomplete; unmarked is never ABSENT). A
    note is accepted only for an ABSENT choice.
    """

    def __init__(self, *args, register=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.register = register
        self.enrollments = []
        if register is not None:
            existing = {
                entry.academic_enrollment_id: entry for entry in register.entries.all()
            }
            self.enrollments = list(register.eligible_enrollments())
            for enrollment in self.enrollments:
                entry = existing.get(enrollment.pk)
                self.fields[self.field_name(enrollment)] = forms.ChoiceField(
                    choices=AttendanceStatus.choices,
                    required=False,
                    widget=forms.RadioSelect,
                    label=str(enrollment.student),
                    initial=entry.status if entry else None,
                )
                self.fields[self.note_name(enrollment)] = forms.CharField(
                    required=False,
                    label="Absence note",
                    initial=entry.absence_note if entry else "",
                    widget=forms.TextInput(attrs={"placeholder": "Optional, absent only"}),
                )

    @staticmethod
    def field_name(enrollment):
        return f"status_{enrollment.pk}"

    @staticmethod
    def note_name(enrollment):
        return f"note_{enrollment.pk}"

    def clean(self):
        cleaned_data = super().clean()
        for enrollment in self.enrollments:
            status = cleaned_data.get(self.field_name(enrollment))
            note = (cleaned_data.get(self.note_name(enrollment)) or "").strip()
            if note and status != AttendanceStatus.ABSENT:
                self.add_error(
                    self.note_name(enrollment), "Only an absent Student can have a note."
                )
        return cleaned_data

    def rows(self):
        """(enrollment, status bound field, note bound field) for templates."""
        for enrollment in self.enrollments:
            yield enrollment, self[self.field_name(enrollment)], self[self.note_name(enrollment)]

    def statuses(self):
        """(enrollment, status, note) for every answered roster row."""
        for enrollment in self.enrollments:
            status = self.cleaned_data.get(self.field_name(enrollment))
            if status:
                note = (self.cleaned_data.get(self.note_name(enrollment)) or "").strip()
                yield enrollment, status, note

    def counts(self):
        """Roster counts for display: all, present, absent and unmarked rows.

        Uses each field's current value, so a re-rendered bound form counts
        the posted choices. Unanswered rows are unmarked, never absent.
        """
        values = [self[self.field_name(e)].value() or "" for e in self.enrollments]
        present = sum(1 for v in values if v == AttendanceStatus.PRESENT)
        absent = sum(1 for v in values if v == AttendanceStatus.ABSENT)
        return {
            "all": len(values),
            "present": present,
            "absent": absent,
            "unmarked": len(values) - present - absent,
        }


class AttendanceCorrectionForm(forms.Form):
    """Correct submitted attendance, recording a reason and optional absence note."""

    status = forms.ChoiceField(choices=AttendanceStatus.choices)
    absence_note = forms.CharField(
        required=False,
        label="Absence note",
        help_text="Optional; only for a correction to Absent.",
    )
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        cleaned_data = super().clean()
        note = (cleaned_data.get("absence_note") or "").strip()
        if note and cleaned_data.get("status") != AttendanceStatus.ABSENT:
            self.add_error("absence_note", "Only an absent Student can have a note.")
        return cleaned_data

    def __init__(self, *args, entry=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.entry = entry
        if entry is not None and not self.is_bound:
            self.fields["status"].initial = entry.status


class AttendanceRangeForm(FilterLabelsMixin, forms.Form):
    """An optional start/end date range for attendance reporting."""

    start = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("start")
        end = cleaned_data.get("end")
        if start is not None and end is not None and start > end:
            raise ValidationError("Start date must not be after the end date.")
        return cleaned_data


class AttendanceDateForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))


class MissingAttendanceForm(AttendanceRangeForm):
    """Date range (required) and optional Section for the missing report."""

    start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    section = forms.ModelChoiceField(
        queryset=Section.objects.select_related("class_grade"), required=False,
        empty_label="All sections",
    )

    MAX_DAYS = 400

    def clean(self):
        cleaned_data = super().clean()
        start, end = cleaned_data.get("start"), cleaned_data.get("end")
        if start and end and (end - start).days > self.MAX_DAYS:
            raise ValidationError(f"Choose a range of at most {self.MAX_DAYS} days.")
        return cleaned_data


class AbsenceRunsForm(forms.Form):
    """Optional Section and the run length to flag for "Absent in a row" (Option A2, OD-2)."""

    section = forms.ModelChoiceField(
        queryset=Section.objects.select_related("class_grade"), required=False,
        empty_label="All sections",
    )
    threshold = forms.TypedChoiceField(
        label="At least",
        choices=[(n, f"{n} school days") for n in (3, 5, 10)],
        coerce=int,
        initial=3,
    )


class MonthlySectionSummaryForm(forms.Form):
    section = forms.ModelChoiceField(queryset=Section.objects.select_related("class_grade"))
    month = forms.CharField(
        widget=forms.DateInput(attrs={"type": "month"}), help_text="YYYY-MM"
    )

    def clean_month(self):
        value = self.cleaned_data["month"].strip()
        try:
            year, month = (int(part) for part in value.split("-"))
            if not 1 <= month <= 12 or year < 1900:
                raise ValueError
        except ValueError:
            raise ValidationError("Enter a month as YYYY-MM.") from None
        return year, month


class AttendanceRegisterFilterForm(AttendanceRangeForm):
    """Optional Section and date-range filter for the register list."""

    section = forms.ModelChoiceField(
        queryset=Section.objects.select_related("class_grade"), required=False,
        empty_label="All sections",
    )
    status = forms.ChoiceField(
        choices=[("", "All")] + list(AttendanceRegister.Status.choices), required=False
    )


# --- Phase 6 Gate 1: guardian accounts (ADR 0013) ----------------------------


class GuardianVerificationForm(forms.Form):
    identity_verification_method = forms.ChoiceField(
        choices=GuardianAccount.VerificationMethod.choices,
        label="How was the guardian's identity verified?",
    )
    identity_verification_note = forms.CharField(
        max_length=200, label="Verification note",
        help_text="For example which document was seen and by whom. No document numbers.",
    )


class TeacherCreateForm(FieldAccessibilityMixin, forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    username = forms.CharField(max_length=30, help_text=USERNAME_HELP)
    email = forms.EmailField(required=False)


class ResetStaffAddForm(forms.Form):
    """Choose an eligible administrator for the password reset staff (G-06 reset spec §6a)."""

    user = forms.ModelChoiceField(queryset=None, label="Staff member", empty_label="Choose…")

    def __init__(self, *args, **kwargs):
        from core import reset_staff

        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = reset_staff.eligible_users()
        self.fields["user"].label_from_instance = (
            lambda user: f"{user.get_full_name() or user.username} ({user.username})"
        )


class ResetStaffRemoveForm(forms.Form):
    def __init__(self, *args, **kwargs):
        from core import reset_staff

        super().__init__(*args, **kwargs)
        self.fields["reason"] = forms.ChoiceField(choices=reset_staff.REMOVE_REASONS, label="Reason")


class GuardianResetForm(forms.Form):
    """The office reset (G-06 reset spec §4.1). The service checks the same rules again."""

    method = forms.ChoiceField(
        choices=[
            (GuardianAccount.VerificationMethod.IN_PERSON_DOCUMENTS, "In person, with identity documents"),
            (GuardianAccount.VerificationMethod.OTHER, "Other"),
        ],
        widget=forms.RadioSelect,
        label="How was this person's identity checked?",
    )
    note = forms.CharField(
        max_length=100, required=False, label="Note (only for Other)",
        help_text="No phone numbers, addresses or other personal details.",
    )
    confirmed = forms.BooleanField(label="I checked this person's identity myself")

    def __init__(self, *args, in_person_only=False, **kwargs):
        super().__init__(*args, **kwargs)
        if in_person_only:
            self.fields["method"].choices = self.fields["method"].choices[:1]
            del self.fields["note"]  # notes belong to "Other", which is not offered


class GuardianAccountCreateForm(GuardianVerificationForm):
    username = forms.CharField(max_length=30, help_text=USERNAME_HELP)
    field_order = ["username", "identity_verification_method", "identity_verification_note"]


class GuardianAccountLinkForm(GuardianVerificationForm):
    username = forms.CharField(
        max_length=150, label="Existing login username",
        help_text="The exact username of the person's existing login. Nothing is matched "
                  "by name, phone or email.",
    )
    field_order = ["username", "identity_verification_method", "identity_verification_note"]


class GuardianUsernameForm(forms.Form):
    username = forms.CharField(max_length=30, label="New username", help_text=USERNAME_HELP)


class TeacherUsernameForm(FieldAccessibilityMixin, forms.Form):
    username = forms.CharField(max_length=30, label="New username", help_text=USERNAME_HELP)


class TeacherDeactivateForm(FieldAccessibilityMixin, forms.Form):
    reason = forms.CharField(
        max_length=200, help_text="Recorded permanently with the deactivation."
    )


class WithdrawalForm(FieldAccessibilityMixin, forms.Form):
    reason = forms.CharField(
        max_length=200, label="Reason for withdrawing",
        help_text="Recorded permanently with the withdrawal.",
        error_messages={"required": "Give a reason for withdrawing this notice."},
    )


class EndRelationshipForm(FieldAccessibilityMixin, forms.Form):
    reason = forms.CharField(
        max_length=200, help_text="Kept permanently with this Student's record."
    )


class RevocationForm(forms.Form):
    reason = forms.CharField(max_length=200, help_text="Recorded permanently with the revocation.")


# --- Phase 6 Gate 4: administrator-entered identifiers (ADR 0014, OD-1) ------


class RecordCorrectionForm(FieldAccessibilityMixin, forms.Form):
    """Correct an Applicant's or Student's details, with the reason kept in their history.

    Status and admission number are deliberately absent: each keeps its own workflow.
    """

    full_name = forms.CharField(max_length=255, validators=[ENGLISH_NAME_VALIDATOR])
    date_of_birth = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    email = forms.EmailField(required=False)
    phone = forms.CharField(
        max_length=50, required=False, widget=forms.TextInput(attrs={"type": "tel"})
    )
    reason = forms.CharField(
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Kept permanently with this record, with your name and the old values.",
    )

    def clean_date_of_birth(self):
        value = self.cleaned_data["date_of_birth"]
        if value and value > business_today():
            raise ValidationError("Date of birth cannot be in the future.")
        return value


class AdmissionNumberForm(forms.Form):
    admission_number = forms.CharField(
        max_length=30, required=False,
        help_text="Leave empty to clear. Never generated; must be unique in the school.",
    )


class RollNumberForm(forms.Form):
    roll_number = forms.IntegerField(
        min_value=1, max_value=32767, required=False,
        help_text="Leave empty to clear. Unique within this Section and Academic Year.",
    )


# --- Phase 7: bulk import (ADR 0017) -----------------------------------------


class ImportUploadForm(FieldAccessibilityMixin, forms.Form):
    """Choose the Academic Year, the enrollment start date and the workbook."""

    academic_year = forms.ModelChoiceField(queryset=AcademicYear.objects.all())
    enrollment_start_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Every imported student is placed from this date. It must fall within "
        "the Academic Year and cannot be in the future.",
    )
    file = forms.FileField(
        help_text="An .xlsx workbook based on the import template, up to 2 MB.",
        # Advisory filter only (audit 19 UPL-03); clean_file still checks the name and size.
        widget=forms.FileInput(attrs={
            "accept": ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }),
    )

    def clean_file(self):
        from core.imports import MAX_FILE_BYTES

        upload = self.cleaned_data["file"]
        if not upload.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Upload an Excel .xlsx workbook.")
        if upload.size > MAX_FILE_BYTES:
            raise forms.ValidationError("The file is larger than 2 MB.")
        return upload

    def clean(self):
        cleaned = super().clean()
        year = cleaned.get("academic_year")
        start = cleaned.get("enrollment_start_date")
        if year and start:
            if not year.contains(start):
                self.add_error("enrollment_start_date",
                               "The start date must fall within the Academic Year.")
            elif start > business_today():
                self.add_error("enrollment_start_date", "The start date cannot be in the future.")
        return cleaned


# --- Phase 7 Gate 1: guardian consent (ADR 0015) ---------------------------


class ContactConsentForm(forms.Form):
    status = forms.ChoiceField(
        choices=GuardianContactConsent.Status.choices, widget=forms.RadioSelect, label="Decision"
    )
    source = forms.ChoiceField(
        choices=GuardianContactConsent.Source.choices, label="How",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    note = forms.CharField(
        max_length=200, required=False, label="Note (optional)",
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}),
    )

    def __init__(self, *args, current_status=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_status = current_status

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        note = (cleaned.get("note") or "").strip()
        cleaned["note"] = note
        if self.current_status and status and status != self.current_status and not note:
            self.add_error("note", "Add a note saying why the decision is changing.")
        return cleaned


class AttendanceSummaryForm(forms.Form):
    section = forms.ModelChoiceField(
        Section.objects.select_related("class_grade").order_by("class_grade__display_order", "name")
    )
    start = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))


class DocumentStudentForm(forms.Form):
    student = forms.ModelChoiceField(Student.objects.order_by("full_name"))


class BonafideForm(forms.Form):
    student = forms.ModelChoiceField(Student.objects.order_by("full_name"))
    purpose = forms.ChoiceField(choices=bonafide.PURPOSES)
    purpose_text = forms.CharField(
        max_length=120, required=False, label="Purpose (if Other)",
    )


class AnnouncementForm(forms.Form):
    title = forms.CharField(max_length=120)
    body = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 6}),
                           label="Message", help_text="Plain text. Line breaks are kept.")
    audience = forms.ChoiceField(choices=Announcement.Audience.choices,
                                 widget=forms.RadioSelect, initial=Announcement.Audience.ALL)
    class_grade = forms.ModelChoiceField(ClassGrade.objects.active(), required=False,
                                         label="Class")
    section = forms.ModelChoiceField(
        Section.objects.active().select_related("class_grade").order_by(
            "class_grade__display_order", "name"
        ),
        required=False,
    )

    def clean(self):
        data = super().clean()
        audience = data.get("audience")
        if audience == Announcement.Audience.CLASS and not data.get("class_grade"):
            self.add_error("class_grade", "Choose the class.")
        if audience == Announcement.Audience.SECTION and not data.get("section"):
            self.add_error("section", "Choose the section.")
        return data
