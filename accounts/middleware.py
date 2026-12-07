"""Session security for every request.

1. Idle timeout: a signed-in user who does nothing for SESSION_IDLE_TIMEOUT
   seconds is signed out and sent to the login page.
2. No caching of private pages: pages served to a signed-in user are marked
   no-store, so after logging out the browser's Back button can't show them
   again; it asks the server, which sends the visitor to the login page.
"""
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect
from django.utils.cache import add_never_cache_headers

ACTIVITY_KEY = "_last_activity"
ACTIVITY_WRITE_EVERY = 60   # seconds; avoids a session write on every single request


class SessionSecurityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        was_authenticated = request.user.is_authenticated
        if was_authenticated:
            now = int(time.time())
            last = request.session.get(ACTIVITY_KEY)
            if last and now - last > settings.SESSION_IDLE_TIMEOUT:
                logout(request)
                messages.info(
                    request,
                    f"You were signed out after {settings.SESSION_IDLE_TIMEOUT // 60} minutes "
                    "of inactivity. Please log in again.")
                if request.method == "GET":
                    response = redirect_to_login(request.get_full_path())
                else:
                    response = redirect(settings.LOGIN_URL)
                add_never_cache_headers(response)
                return response
            if not last or now - last >= ACTIVITY_WRITE_EVERY:
                request.session[ACTIVITY_KEY] = now

        response = self.get_response(request)

        if was_authenticated or request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
