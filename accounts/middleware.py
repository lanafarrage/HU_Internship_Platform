"""Prevent caching of private pages, including after logout."""

from django.utils.cache import add_never_cache_headers


class SessionSecurityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        was_authenticated = request.user.is_authenticated
        response = self.get_response(request)

        if was_authenticated or request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
