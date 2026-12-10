from django import forms

from accounts.models import User
from internships.models import InternshipApplication


class ApproveForm(forms.Form):
    note = forms.CharField(
        label="Note (optional)", required=False, max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "e.g. Meets the credit requirements."}))


class RejectForm(forms.Form):
    # required: the browser blocks an empty submit, and the service checks again
    reason = forms.CharField(
        label="Reason (the student will see it)", max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "required": True,
                                     "placeholder": "Why is this placement rejected?"}))

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise forms.ValidationError("Give a reason for rejecting this placement.")
        return reason


class CompleteForm(forms.Form):
    result = forms.ChoiceField(
        label="Final result", choices=InternshipApplication.FINAL_RESULT_CHOICES,
        widget=forms.RadioSelect)
    comment = forms.CharField(
        label="Comment (optional)", required=False, max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}))


class CoordinatorProfileForm(forms.ModelForm):
    """Name, email, department, phone and office. The role is never a field here."""

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "department", "phone", "office")
        labels = {"first_name": "First name", "last_name": "Last name"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name", "email"):
            self.fields[name].required = True

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this email address.")
        return email
