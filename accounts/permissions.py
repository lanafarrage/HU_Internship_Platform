"""Role checks shared by every layer.

- Views use the @role_required decorator (Presentation layer).
- Services call require_role() again, so a rule holds even when a service is
  called from somewhere other than a view (the AI layer, a management command...).
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def user_has_role(user, *roles):
    if not (user and user.is_authenticated and user.is_active):
        return False
    return user.is_superuser or user.role in roles


def require_role(user, *roles):
    """Raise PermissionDenied unless the user has one of the roles."""
    if not user_has_role(user, *roles):
        raise PermissionDenied("You don't have permission to do this.")


def role_required(*roles):
    """Usage: @role_required("student") or @role_required("coordinator", "supervisor")"""
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if user_has_role(request.user, *roles):
                return view_func(request, *args, **kwargs)
            raise PermissionDenied
        return wrapper
    return decorator
