from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.core.exceptions import ValidationError

from . import security
from .models import User

FREE_EMAIL_DOMAINS = (
    "aol.com", "gmail.com", "googlemail.com", "gmx.com", "gmx.de", "hotmail.com",
    "icloud.com", "live.com", "mail.com", "me.com", "msn.com", "outlook.com",
    "pm.me", "proton.me", "protonmail.com", "protonmail.ch", "yahoo.com",
    "ymail.com", "tuta.com", "tutanota.com",
)


def _matches_email_domain(domain, blocked_domain):
    return domain == blocked_domain or domain.endswith(f".{blocked_domain}")


def clean_company_email(email, exclude_user=None):
    """Shared by company sign-up and the company profile page."""
    email = (email or "").strip().lower()
    domain = email.split("@")[-1]
    if _matches_email_domain(domain, settings.UNIVERSITY_EMAIL_DOMAIN):
        raise forms.ValidationError("University emails must register as students.")
    if ("." not in domain or domain.startswith("[")
            or any(_matches_email_domain(domain, free_domain) for free_domain in FREE_EMAIL_DOMAINS)):
        raise forms.ValidationError("Please use your company email address.")
    taken = User.objects.filter(email__iexact=email)
    if exclude_user is not None:
        taken = taken.exclude(pk=exclude_user.pk)
    if taken.exists():
        raise forms.ValidationError("Another account already uses this email address.")
    return email


class NamedUserCreationForm(UserCreationForm):
    """Sign-up form where first and last name are required: they are what the
    platform shows instead of the university ID / username."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name", "email"):
            self.fields[name].required = True

    def clean_first_name(self):
        return self.cleaned_data["first_name"].strip()

    def clean_last_name(self):
        return self.cleaned_data["last_name"].strip()


class StudentRegisterForm(NamedUserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")
        labels = {"username": "University ID"}

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        domain = settings.UNIVERSITY_EMAIL_DOMAIN
        if email.rsplit("@", 1)[-1] != domain:
            raise forms.ValidationError(f"Please use your university email address (@{domain}).")
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Another account already uses this email address.")
        return email


class CompanyRegisterForm(NamedUserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email", "company_name")
        labels = {"email": "Work email"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company_name"].required = True   # model allows blank, form doesn't

    def clean_email(self):
        return clean_company_email(self.cleaned_data["email"])


class LoginForm(AuthenticationForm):
    """Adds a lockout after repeated failed attempts (see accounts.security)."""
    username = forms.CharField(label="University ID / Username", max_length=150)
    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Invalid credentials. Please check your ID/username and password.",
        "locked_out": ("Too many failed login attempts. For your security, please wait "
                       "%(minutes)s minute(s) before trying again."),
    }

    def clean(self):
        username = self.cleaned_data.get("username", "")
        ip = security.client_ip(self.request)

        wait = security.lockout_remaining(username, ip)
        if wait:
            raise ValidationError(self.error_messages["locked_out"], code="locked_out",
                                  params={"minutes": security.lockout_minutes(wait)})
        try:
            cleaned = super().clean()
        except ValidationError as error:
            if error.code == "invalid_login":
                security.record_failure(username, ip)
                wait = security.lockout_remaining(username, ip)
                if wait:
                    raise ValidationError(self.error_messages["locked_out"], code="locked_out",
                                          params={"minutes": security.lockout_minutes(wait)})
            raise
        security.record_success(username, ip)
        return cleaned
