"""STH-53: role-based dashboards and access control."""
from django.test import TestCase
from django.urls import reverse

from accounts.factories import make_company, make_internship, make_student, make_user
from accounts.models import Roles

DASHBOARDS = {
    Roles.STUDENT: "dashboards:student",
    Roles.COMPANY_REP: "dashboards:company",
    Roles.COORDINATOR: "dashboards:coordinator",
    Roles.SUPERVISOR: "dashboards:supervisor",
}


class RoleDashboardTests(TestCase):
    def setUp(self):
        self.users = {
            Roles.STUDENT: make_student(),
            Roles.COMPANY_REP: make_company(),
            Roles.COORDINATOR: make_user(Roles.COORDINATOR),
            Roles.SUPERVISOR: make_user(Roles.SUPERVISOR),
        }

    def test_each_role_is_sent_to_its_own_dashboard(self):
        for role, url_name in DASHBOARDS.items():
            self.client.force_login(self.users[role])
            response = self.client.get(reverse("accounts:home"))
            self.assertRedirects(response, reverse(url_name), msg_prefix=role)

    def test_each_role_can_open_only_its_own_dashboard(self):
        for role, user in self.users.items():
            self.client.force_login(user)
            for other_role, url_name in DASHBOARDS.items():
                status = self.client.get(reverse(url_name)).status_code
                self.assertEqual(status, 200 if role == other_role else 403,
                                 f"{role} opening {url_name}")

    def test_anonymous_users_are_sent_to_login(self):
        for url_name in DASHBOARDS.values():
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("accounts:login"), response["Location"])

    def test_students_are_blocked_from_coordinator_and_company_actions(self):
        self.client.force_login(self.users[Roles.STUDENT])
        listing = make_internship(self.users[Roles.COMPANY_REP])
        blocked = [
            ("get", reverse("dashboards:coordinator")),
            ("get", reverse("coordinator:queue")),
            ("post", reverse("coordinator:approve", args=[1])),
            ("post", reverse("coordinator:reject", args=[1])),
            ("post", reverse("coordinator:complete", args=[1])),
            ("get", reverse("company_applications")),
            ("get", reverse("listing_applicants", args=[listing.public_id])),
            ("post", reverse("update_application_status", args=[1])),
            ("get", reverse("assistant:rank_applicants", args=[listing.public_id])),
            ("get", reverse("dashboards:internship_create")),
        ]
        for method, url in blocked:
            response = getattr(self.client, method)(url)
            self.assertEqual(response.status_code, 403, url)

    def test_company_cannot_open_coordinator_or_supervisor_pages(self):
        self.client.force_login(self.users[Roles.COMPANY_REP])
        for url in (reverse("dashboards:coordinator"), reverse("dashboards:supervisor"),
                    reverse("coordinator:students"), reverse("coordinator:evaluations")):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_forbidden_page_is_friendly(self):
        self.client.force_login(self.users[Roles.STUDENT])
        response = self.client.get(reverse("dashboards:coordinator"))
        self.assertContains(response, "You don't have access to this page", status_code=403)
