from django import forms

from documents.models import Placement

from .models import Evaluation, ProgressReport
from .selectors import faculty_supervisors


class PlacementDecisionForm(forms.Form):
    decision = forms.ChoiceField(choices=[
        (Placement.Status.APPROVED, "Approve"),
        (Placement.Status.REJECTED, "Reject"),
    ])
    note = forms.CharField(
        required=False, label="Decision notes",
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Required when rejecting"}))


class SupervisorChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, user):
        return f"{user.display_name} ({user.active_students} active)"


class SupervisorAssignmentForm(forms.Form):
    supervisor = SupervisorChoiceField(
        queryset=faculty_supervisors(), empty_label="Choose a faculty supervisor")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supervisor"].queryset = faculty_supervisors()   # fresh each request


class ProgressReportForm(forms.ModelForm):
    class Meta:
        model = ProgressReport
        fields = ("title", "period_start", "period_end", "hours_worked",
                  "tasks_completed", "challenges", "next_steps")
        labels = {"tasks_completed": "What did you work on?"}
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "e.g. Week 3 report"}),
            "period_start": forms.DateInput(attrs={"type": "date"}),
            "period_end": forms.DateInput(attrs={"type": "date"}),
            "tasks_completed": forms.Textarea(attrs={"rows": 5}),
            "challenges": forms.Textarea(attrs={"rows": 3}),
            "next_steps": forms.Textarea(attrs={"rows": 3}),
        }


class ReportFeedbackForm(forms.Form):
    status = forms.ChoiceField(choices=[
        (ProgressReport.Status.REVIEWED, "Reviewed"),
        (ProgressReport.Status.NEEDS_REVISION, "Needs revision"),
    ])
    feedback = forms.CharField(widget=forms.Textarea(attrs={"rows": 5}))


RATING_CHOICES = [(i, f"{i} – {label}") for i, label in
                  [(5, "Excellent"), (4, "Very good"), (3, "Good"), (2, "Fair"), (1, "Poor")]]


class EvaluationForm(forms.ModelForm):
    class Meta:
        model = Evaluation
        fields = ("kind", "technical_skills", "communication", "professionalism", "teamwork",
                  "overall_rating", "strengths", "areas_for_improvement", "comments")
        labels = {"kind": "Evaluation type"}
        widgets = {
            "strengths": forms.Textarea(attrs={"rows": 3}),
            "areas_for_improvement": forms.Textarea(attrs={"rows": 3}),
            "comments": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in Evaluation.RATING_FIELDS:
            self.fields[name] = forms.TypedChoiceField(
                choices=RATING_CHOICES, coerce=int, label=self.fields[name].label)

    # Field groups for the template
    def rating_fields(self):
        return [self[name] for name in Evaluation.RATING_FIELDS]

    def text_fields(self):
        return [self[name] for name in ("strengths", "areas_for_improvement", "comments")]
