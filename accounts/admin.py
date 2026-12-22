from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.admin.forms import AdminAuthenticationForm

from .forms import LoginForm
from .models import Roles, User

_admin_has_permission = admin.site.has_permission


def has_admin_permission(request):
    """Coordinators work in the portal only: they can't open Django admin (where roles
    and passwords are managed), even if their account was marked as staff."""
    user = request.user
    if user.is_active and not user.is_superuser and getattr(user, "role", "") == Roles.COORDINATOR:
        return False
    return _admin_has_permission(request)


class RateLimitedAdminLoginForm(LoginForm, AdminAuthenticationForm):
    pass


admin.site.has_permission = has_admin_permission
admin.site.login_form = RateLimitedAdminLoginForm

@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Role", {"fields": ("role", "company_name")}),
        ("Contact", {"fields": ("department", "phone", "office")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (("Role", {"fields": ("email", "role", "company_name")}),)
    list_display = ("username", "email", "role", "company_name", "is_active")
    list_filter = ("role", "is_active")