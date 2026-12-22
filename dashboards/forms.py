from django import forms
from django.utils import timezone

from accounts.forms import clean_company_email
from profiles.models import CompanyProfile

from .models import Internship


class InternshipForm(forms.ModelForm):
    class Meta:
        model = Internship
        fields = (
            "title",
            "category",
            "description",
            "required_skills",
            "deadline",
            "location",
            "workplace_address",
            "duration",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "required_skills": forms.Textarea(
                attrs={"rows": 3, "placeholder": "Comma-separated, e.g. Python, Django, SQL"}
            ),
            "deadline": forms.DateInput(attrs={"type": "date"}),
            "workplace_address": forms.TextInput(
                attrs={"placeholder": "e.g. Hamra Street, Beirut"}
            ),
        }
        help_texts = {
            "workplace_address": "Optional. Used to show students their commute distance and travel time.",
        }

    def clean_deadline(self):
        deadline = self.cleaned_data["deadline"]
        if deadline < timezone.localdate() and (self.instance._state.adding or "deadline" in self.changed_data):
            raise forms.ValidationError("Choose today or a future date.")
        return deadline


class CompanyProfileForm(forms.ModelForm):
    """Company Profile & Overview. Name and email are stored on the
    representative's account; the rest on their CompanyProfile."""

    company_name = forms.CharField(label="Company name", max_length=150)
    first_name = forms.CharField(label="Your first name", max_length=150)
    last_name = forms.CharField(label="Your last name", max_length=150)
    email = forms.EmailField(label="Company email", help_text="Students and the university use it to contact you.")

    class Meta:
        model = CompanyProfile
        fields = ("overview", "location", "working_hours")
        labels = {"overview": "Company profile & overview"}
        widgets = {
            "overview": forms.Textarea(attrs={"rows": 6, "placeholder": "What does the company do? What will interns work on and learn?"}),
            "location": forms.TextInput(attrs={"placeholder": "e.g. Hamra Street, Beirut"}),
            "working_hours": forms.TextInput(attrs={"placeholder": "e.g. Monday to Friday, 9:00 to 17:00"}),
        }

    field_order = ("company_name", "first_name", "last_name", "email", "location", "working_hours", "overview")

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        for name in ("company_name", "first_name", "last_name", "email"):
            self.fields[name].initial = getattr(user, name)

    def clean_email(self):
        return clean_company_email(self.cleaned_data["email"], exclude_user=self.user)

    def save(self, commit=True):
        profile = super().save(commit=False)
        profile.user = self.user
        for name in ("company_name", "first_name", "last_name", "email"):
            setattr(self.user, name, self.cleaned_data[name].strip())
        if commit:
            self.user.save(update_fields=["company_name", "first_name", "last_name", "email"])
            profile.save()
        return profile
