"""Login protection.

- Repeated failed sign-ins lock that username (from that address) for a while,
  and too many failures from one address lock the address.
- Sign-ins, failures, lockouts and sign-outs are written to the
  "accounts.security" log.
"""
import hashlib
import logging
import math
import time

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.core.cache import cache
from django.dispatch import receiver

logger = logging.getLogger("accounts.security")


def client_ip(request):
    # REMOTE_ADDR only: X-Forwarded-For can be forged unless a trusted proxy sets it.
    return request.META.get("REMOTE_ADDR", "") if request is not None else ""


def allow_signup(request):
    """Limit repeated signup requests from the same address."""
    address = hashlib.sha256(client_ip(request).encode()).hexdigest()
    key = f"signup:{address}"
    if cache.add(key, 1, timeout=600):
        return True
    try:
        return cache.incr(key) <= 30
    except ValueError:
        return cache.add(key, 1, timeout=600)


def _limits(username, ip):
    username = (username or "").strip().lower()
    return [
        (f"login-fail:user:{username}:{ip}", settings.LOGIN_MAX_FAILED_ATTEMPTS),
        (f"login-fail:ip:{ip}", settings.LOGIN_MAX_FAILED_ATTEMPTS_PER_IP),
    ]


def lockout_remaining(username, ip):
    """Seconds before this username / address may try again (0 = not locked)."""
    now = time.time()
    remaining = 0
    for key, _limit in _limits(username, ip):
        record = cache.get(key)
        if record and record.get("locked_until", 0) > now:
            remaining = max(remaining, record["locked_until"] - now)
    return remaining


def lockout_minutes(seconds):
    return max(1, math.ceil(seconds / 60))


def record_failure(username, ip):
    window = settings.LOGIN_LOCKOUT_SECONDS
    for key, limit in _limits(username, ip):
        record = cache.get(key) or {"count": 0, "locked_until": 0}
        record["count"] += 1
        if record["count"] >= limit:
            record["locked_until"] = time.time() + window
            logger.warning("Login locked for %s: %s failed attempts (username=%r, ip=%s)",
                           key.split(":")[1], record["count"], username, ip)
        cache.set(key, record, window)
    logger.info("Failed login (username=%r, ip=%s)", username, ip)


def record_success(username, ip):
    # Only the username's counter resets: one success must not unlock an address
    # that is guessing many accounts.
    cache.delete(_limits(username, ip)[0][0])


@receiver(user_logged_in)
def _log_login(sender, request, user, **kwargs):
    logger.info("Login: %s (role=%s, ip=%s)", user.username, user.role, client_ip(request))


@receiver(user_logged_out)
def _log_logout(sender, request, user, **kwargs):
    if user is not None:
        logger.info("Logout: %s (ip=%s)", user.username, client_ip(request))
