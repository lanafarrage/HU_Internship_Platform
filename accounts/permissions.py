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
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if user_has_role(request.user, *roles):
                return view_func(request, *args, **kwargs)
            raise PermissionDenied
        # Lets the login page tell whether a ?next= page is meant for this user's role.
        wrapper.allowed_roles = roles
        return login_required(wrapper)
    return decorator


def can_open(user, path):
    """False when `path` is a page for other roles (so after login we don't send
    a student to a company page that would only answer "access denied")."""
    from django.urls import Resolver404, resolve
    try:
        match = resolve(path)
    except Resolver404:
        return False
    roles = getattr(match.func, "allowed_roles", None)
    return roles is None or user_has_role(user, *roles)
