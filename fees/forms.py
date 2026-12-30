from django import forms

from core.models import ClassGrade
from fees.models import FeeHead, FeeStructure, FeeStructureLine


class FeeHeadForm(forms.ModelForm):
    class Meta:
        model = FeeHead
        fields = ["name"]
        help_texts = {"name": "For example Tuition, Admission or Exam fee."}


class FeeStructureForm(forms.ModelForm):
    class Meta:
        model = FeeStructure
        fields = ["academic_year", "class_grade"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["class_grade"].queryset = ClassGrade.objects.active()


class FeeStructureLineForm(forms.ModelForm):
    class Meta:
        model = FeeStructureLine
        fields = ["head", "instalment_name", "due_date", "amount"]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}
        help_texts = {
            "instalment_name": "For example Term 1 or April.",
            "due_date": "Within the academic year. All charges in one instalment share this date.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["head"].queryset = FeeHead.objects.filter(archived_at__isnull=True)
