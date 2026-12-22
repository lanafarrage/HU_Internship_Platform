from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from urllib.parse import urlsplit
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from .forms import StudentRegisterForm, CompanyRegisterForm, LoginForm
from .permissions import can_open
from . import security

# Where each role lands after login
ROLE_HOME = {
    "student": "dashboards:student",
    "company_rep": "dashboards:company",
    "coordinator": "dashboards:coordinator",
    "supervisor": "dashboards:supervisor",
}


def role_home_url(user):
    return reverse(ROLE_HOME.get(getattr(user, "role", ""), "accounts:home"))


class CustomLoginView(LoginView):
    """Login with lockout after repeated failures (LoginForm), a fresh session id
    on every login (Django's login()), and no caching of the page."""
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Logged in as {form.get_user().display_name}.")
        return response

    def get_success_url(self):
        # Go back to the page they wanted (same site only, and only if it belongs to
        # their role); otherwise to their role's dashboard.
        wanted = self.get_redirect_url()
        if wanted and can_open(self.request.user, urlsplit(wanted).path):
            return wanted
        return role_home_url(self.request.user)


class CustomLogoutView(LogoutView):
    """POST-only logout (a link or an image on another site can't log you out).
    The whole session is deleted, and the middleware marks the response no-store."""

    def post(self, request, *args, **kwargs):
        was_logged_in = request.user.is_authenticated
        response = super().post(request, *args, **kwargs)
        if was_logged_in:
            messages.success(request, "You have been logged out securely.")
        return response


def _signup_view(request, form_class, role, is_company):
    if request.user.is_authenticated:
        return redirect(role_home_url(request.user))

    form = form_class(request.POST if request.method == "POST" else None)
    if request.method == "POST" and not security.allow_signup(request):
        form.add_error(None, "Too many signup attempts. Try again in ten minutes.")
        return render(request, "accounts/signup.html", {"form": form, "is_company": is_company}, status=429)
    if form.is_valid():
        user = form.save(commit=False)   # password is already hashed here
        user.role = role                 # set by the server, not the browser
        try:
            with transaction.atomic():
                user.save()
        except IntegrityError:
            form.add_error(None, "A signup already exists for this username or email.")
            return render(request, "accounts/signup.html", {"form": form, "is_company": is_company})
        messages.success(request, "Account created. You can now sign in.")
        return redirect("accounts:login")
    return render(request, "accounts/signup.html", {"form": form, "is_company": is_company})


@never_cache
def register_choice_view(request):
    if request.user.is_authenticated:
        return redirect(role_home_url(request.user))
    return render(request, "accounts/role.html")


@never_cache
@sensitive_post_parameters("password1", "password2")
def register_student_view(request):
    return _signup_view(request, StudentRegisterForm, "student", is_company=False)


@never_cache
@sensitive_post_parameters("password1", "password2")
def register_company_view(request):
    return _signup_view(request, CompanyRegisterForm, "company_rep", is_company=True)


@login_required
def home_view(request):
    target = ROLE_HOME.get(request.user.role)
    if target:
        return redirect(target)
    messages.error(request, "Invalid role. Please contact support.")
    return redirect("accounts:login")


def site_home(request):
    """The HUIntern logo link: dashboard if logged in, welcome page if not."""
    if request.user.is_authenticated:
        target = ROLE_HOME.get(request.user.role)
        if target:
            return redirect(target)
    return redirect("welcome")
