"""Production settings for direct WSGI and ASGI deployments."""

import os

os.environ["DJANGO_DEBUG"] = "0"

from .settings import *  # noqa: E402,F403
