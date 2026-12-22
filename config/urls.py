"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

import posixpath
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import admin
from django.http import Http404
from django.urls import include, path
from django.views.generic import TemplateView
from django.views.static import serve

from accounts.views import CustomLoginView


urlpatterns = [
    path('', TemplateView.as_view(template_name='welcome.html'), name='welcome'),
    path("help/", TemplateView.as_view(template_name="help.html"), name="help"),
    path("privacy/", TemplateView.as_view(template_name="privacy.html"), name="privacy"),
    path("admin/", admin.site.urls),
    path("api/", include("profiles.urls")),
    path("api-auth/login/", CustomLoginView.as_view()),
    path("api-auth/", include("rest_framework.urls")),
    path("api/", include("documents.urls")),
    path("accounts/", include("accounts.urls")),
    path("dashboard/", include("dashboards.urls")),
    path("internships/", include("internships.urls")),
    path("assistant/", include("assistant.urls")),
    path("coordinator/", include("coordinator.urls")),
]


def development_media(request, path):
    normalized = posixpath.normpath(path.replace(chr(92), "/"))
    pure_path = PurePosixPath(normalized)
    parts = pure_path.parts
    if pure_path.is_absolute() or len(parts) < 2:
        raise Http404
    directory = parts[0]
    if directory not in {"profile_pictures", "certification"}:
        raise Http404
    if any(part in {"", ".", ".."} for part in parts):
        raise Http404
    root = Path(settings.MEDIA_ROOT).resolve()
    safe_relative = Path(*parts)
    try:
        resolved = (root / safe_relative).resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise Http404 from exc
    if not resolved.is_relative_to(root / directory):
        raise Http404
    return serve(request, str(safe_relative), document_root=root)


if settings.DEBUG and settings.MEDIA_URL and not urlsplit(settings.MEDIA_URL).netloc:
    urlpatterns += [path(settings.MEDIA_URL.lstrip("/") + "<path:path>", development_media)]