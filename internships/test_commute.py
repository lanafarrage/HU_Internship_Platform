"""STH-57: commute distance and travel time. The map services are mocked."""
import urllib.error
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.factories import make_company, make_internship, make_student

from . import commute

HAMRA = [{"lat": "33.8966", "lon": "35.4823"}]
JOUNIEH = [{"lat": "33.9808", "lon": "35.6178"}]
ROUTE_OK = {"code": "Ok", "routes": [{"distance": 21400.0, "duration": 1680.0}]}


def fake_services(geo=None, route=ROUTE_OK, route_error=False):
    geo = geo if geo is not None else {"hamra": HAMRA, "jounieh": JOUNIEH}

    def _get_json(url, params):
        if "route" in url:
            if route_error:
                raise urllib.error.URLError("down")
            return route
        query = params["q"].lower()
        return next((v for k, v in geo.items() if k in query), [])
    return mock.patch.object(commute, "_get_json", side_effect=_get_json)


@override_settings(MAPS_ENABLED=True)
class CommuteServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        company = make_company()
        self.listing = make_internship(company, location="Jounieh", workplace_address="Kaslik, Jounieh")

    def test_route_distance_and_time(self):
        with fake_services():
            estimate = commute.estimate_commute("Hamra, Beirut", self.listing)
        self.assertEqual(estimate.status, "ok")
        self.assertEqual(estimate.distance_km, 21.4)
        self.assertEqual(estimate.duration_min, 28)
        self.assertEqual(estimate.duration_label, "28 min")

    def test_missing_student_address(self):
        with fake_services() as service:
            estimate = commute.estimate_commute("", self.listing)
        self.assertEqual(estimate.status, "missing")
        self.assertIn("home address", estimate.message)
        service.assert_not_called()

    def test_location_used_when_no_workplace_address(self):
        self.listing.workplace_address = ""
        with fake_services():
            estimate = commute.estimate_commute("Hamra", self.listing)
        self.assertEqual(estimate.destination, "Jounieh")
        self.assertEqual(estimate.status, "ok")

    def test_remote_internship_has_no_commute(self):
        self.listing.location = "Remote"
        with fake_services() as service:
            estimate = commute.estimate_commute("Hamra", self.listing)
        self.assertEqual(estimate.status, "remote")
        service.assert_not_called()

    def test_address_not_found(self):
        with fake_services(geo={"jounieh": JOUNIEH}):
            estimate = commute.estimate_commute("Nowhere-ville", self.listing)
        self.assertEqual(estimate.status, "not_found")
        self.assertFalse(estimate.has_distance)

    def test_routing_failure_falls_back_to_straight_line(self):
        with fake_services(route_error=True):
            estimate = commute.estimate_commute("Hamra", self.listing)
        self.assertEqual(estimate.status, "straight_line")
        self.assertAlmostEqual(estimate.distance_km, 16.0, delta=1.5)
        self.assertIsNone(estimate.duration_min)

    def test_results_are_cached(self):
        with fake_services() as service:
            commute.estimate_commute("Hamra", self.listing)
            calls = service.call_count
            commute.estimate_commute("Hamra", self.listing)
        self.assertEqual(service.call_count, calls)

    @override_settings(MAPS_ENABLED=False)
    def test_disabled(self):
        self.assertEqual(commute.estimate_commute("Hamra", self.listing).status, "disabled")


@override_settings(MAPS_ENABLED=True)
class ApplyPageCommuteTests(TestCase):
    def setUp(self):
        cache.clear()
        self.listing = make_internship(make_company(), location="Jounieh", workplace_address="Kaslik, Jounieh")

    def test_apply_page_shows_distance_and_time(self):
        student = make_student(home_address="Hamra, Beirut")
        self.client.force_login(student)
        with fake_services():
            response = self.client.get(reverse("apply_internship", args=[self.listing.public_id]))
        self.assertContains(response, "21.4 km")
        self.assertContains(response, "28 min")

    def test_apply_page_handles_missing_address(self):
        self.client.force_login(make_student())
        with fake_services():
            response = self.client.get(reverse("apply_internship", args=[self.listing.public_id]))
        self.assertContains(response, "Add your home address")

    def test_apply_page_survives_map_service_outage(self):
        student = make_student(home_address="Hamra, Beirut")
        self.client.force_login(student)
        with mock.patch.object(commute, "_get_json", side_effect=urllib.error.URLError("down")):
            response = self.client.get(reverse("apply_internship", args=[self.listing.public_id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "couldn")
