"""Commute distance and travel time between a student and a workplace (STH-57).

Business-logic service. It uses two free OpenStreetMap services by default:
  - Nominatim to turn an address into coordinates (geocoding)
  - OSRM to get the driving route distance and duration
Both URLs are settings, so another provider can be swapped in.

Nothing here raises: every problem (missing address, address not found, the
routing service being down) comes back as a CommuteEstimate with a friendly
`message`, so the apply page always renders.
"""
import hashlib
import json
import logging
import math
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


@dataclass
class CommuteEstimate:
    status: str                         # "ok", "straight_line", "remote", "missing", "not_found", "disabled"
    message: str = ""
    distance_km: float | None = None
    duration_min: int | None = None
    origin: str = ""
    destination: str = ""

    @property
    def has_distance(self):
        return self.distance_km is not None

    @property
    def duration_label(self):
        if self.duration_min is None:
            return ""
        hours, minutes = divmod(self.duration_min, 60)
        return f"{hours} h {minutes} min" if hours else f"{minutes} min"

    def as_dict(self):
        return {
            "status": self.status, "message": self.message,
            "distance_km": self.distance_km, "duration_min": self.duration_min,
            "origin": self.origin, "destination": self.destination,
        }


# ---------------- HTTP helpers ----------------

def _get_json(url, params):
    full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    request = urllib.request.Request(full_url, headers={
        "User-Agent": settings.MAPS_USER_AGENT,
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=settings.MAPS_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _normalise(address):
    return " ".join((address or "").split()).lower()


def geocode(address):
    """'Hamra, Beirut' -> (lat, lon) or None. Cached, including misses."""
    key = "commute:geo:" + hashlib.sha256(_normalise(address).encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return tuple(cached) if cached else None

    params = {"q": address, "format": "json", "limit": 1}
    if settings.MAPS_COUNTRY_CODES:
        params["countrycodes"] = settings.MAPS_COUNTRY_CODES
    try:
        results = _get_json(settings.MAPS_GEOCODER_URL, params)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        logger.warning("Geocoding failed for an address", exc_info=True)
        return None          # don't cache: the service may be back soon

    point = None
    if isinstance(results, list) and results:
        try:
            point = (float(results[0]["lat"]), float(results[0]["lon"]))
        except (KeyError, TypeError, ValueError):
            point = None
    cache.set(key, list(point) if point else [], settings.MAPS_CACHE_SECONDS)
    return point


def route(origin, destination):
    """Driving route between two (lat, lon) points -> (metres, seconds) or None."""
    key = "commute:route:%.5f,%.5f:%.5f,%.5f" % (*origin, *destination)
    cached = cache.get(key)
    if cached is not None:
        return tuple(cached)

    # OSRM wants lon,lat order
    coords = f"{origin[1]},{origin[0]};{destination[1]},{destination[0]}"
    try:
        data = _get_json(f"{settings.MAPS_ROUTER_URL.rstrip('/')}/{coords}", {"overview": "false"})
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        logger.warning("Routing request failed", exc_info=True)
        return None
    try:
        if data.get("code") != "Ok" or not data.get("routes"):
            return None
        best = data["routes"][0]
        result = (float(best["distance"]), float(best["duration"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    cache.set(key, list(result), settings.MAPS_CACHE_SECONDS)
    return result


def haversine_km(a, b):
    """Straight-line distance between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(math.sqrt(h))


# ---------------- Public API ----------------

def estimate_commute(student_address, internship):
    """Distance and travel time from the student's address to the internship."""
    origin_text = (student_address or "").strip()
    destination_text = internship.commute_address

    if internship.is_remote:
        return CommuteEstimate("remote", "This is a remote internship, so there's no commute.")
    if not origin_text:
        return CommuteEstimate(
            "missing", "Add your home address on your profile to see the distance and travel time.")
    if not destination_text:
        return CommuteEstimate("missing", "This company hasn't given a workplace address yet.")
    if not settings.MAPS_ENABLED:
        return CommuteEstimate("disabled", "Commute estimates are turned off on this server.")

    estimate = CommuteEstimate("not_found", origin=origin_text, destination=destination_text)
    origin = geocode(origin_text)
    if origin is None:
        estimate.message = f"We couldn't find “{origin_text}” on the map. Try a more precise address on your profile."
        return estimate
    destination = geocode(destination_text)
    if destination is None:
        estimate.message = f"We couldn't find the workplace “{destination_text}” on the map."
        return estimate

    driving = route(origin, destination)
    if driving is None:
        estimate.status = "straight_line"
        estimate.distance_km = round(haversine_km(origin, destination), 1)
        estimate.message = "Route information is unavailable right now, so this is the straight-line distance."
        return estimate

    metres, seconds = driving
    estimate.status = "ok"
    estimate.distance_km = round(metres / 1000, 1)
    estimate.duration_min = max(1, round(seconds / 60))
    estimate.message = "Estimated driving distance and time without traffic."
    return estimate
