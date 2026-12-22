"""STH-45: company applicant review and status updates, plus the student's
withdraw / archive actions."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from coordinator import services as coordinator_services
from internships import services
from internships.models import InternshipApplication


@override_settings(MAPS_ENABLED=False)
class CompanyApplicantReviewTests(TestCase):
    def setUp(self):
        self.acme = make_company("acme", "Acme")
        self.beta = make_company("beta", "Beta")
        self.student = make_student("sara", skills=["Python"], full_name="Sara Ali")
        self.listing = make_internship(self.acme, "Acme Backend")
        self.beta_listing = make_internship(self.beta, "Beta Data")
        self.app = make_application(self.student, self.listing, cover_letter="Hi Acme")
        self.beta_app = make_application(make_student("karim", full_name="Karim N"), self.beta_listing)

    def test_dashboard_shows_only_own_applications(self):
        self.client.force_login(self.acme)
        response = self.client.get(reverse("dashboards:company"))
        self.assertContains(response, "Sara Ali")
        self.assertNotContains(response, "Karim N")

    def test_applications_page_lists_only_own_applications(self):
        self.client.force_login(self.acme)
        response = self.client.get(reverse("company_applications"))
        self.assertContains(response, "Sara Ali")
        self.assertNotContains(response, "Karim N")

    def test_listing_applicants_page_loads_without_a_filter(self):
        self.client.force_login(self.acme)
        response = self.client.get(reverse("listing_applicants", args=[self.listing.public_id]))
        self.assertContains(response, "Sara Ali")

    def test_cannot_open_another_companys_listing_applicants(self):
        self.client.force_login(self.acme)
        response = self.client.get(reverse("listing_applicants", args=[self.beta_listing.public_id]))
        self.assertEqual(response.status_code, 404)

    def test_company_updates_status_and_student_sees_it(self):
        self.client.force_login(self.acme)
        self.client.post(reverse("update_application_status", args=[self.app.pk]), {"status": "Rejected"})
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "Rejected")
        self.assertIsNotNone(self.app.status_updated_at)

        self.client.force_login(self.student)
        response = self.client.get(reverse("my_applications"))
        self.assertContains(response, "Rejected")

    def test_cannot_update_another_companys_application(self):
        self.client.force_login(self.acme)
        response = self.client.post(
            reverse("update_application_status", args=[self.beta_app.pk]), {"status": "Accepted"})
        self.assertEqual(response.status_code, 403)
        self.beta_app.refresh_from_db()
        self.assertEqual(self.beta_app.status, "Pending")

    def test_invalid_status_is_refused(self):
        with self.assertRaises(ValidationError):
            services.change_application_status(self.acme, self.app.pk, "Withdrawn")

    def test_accepting_sends_the_placement_to_the_coordinator_and_undo_takes_it_back(self):
        services.change_application_status(self.acme, self.app.pk, "Accepted")
        self.app.refresh_from_db()
        self.assertTrue(self.app.is_placement)
        self.assertEqual(self.app.placement_status, InternshipApplication.PLACEMENT_PENDING)
        self.assertEqual(self.app.placement_label, "Awaiting coordinator approval")

        services.change_application_status(self.acme, self.app.pk, "Pending")
        self.app.refresh_from_db()
        self.assertFalse(self.app.is_placement)

    def test_status_is_locked_once_coordinator_approves(self):
        services.change_application_status(self.acme, self.app.pk, "Accepted")
        coordinator_services.approve_placement(make_user(Roles.COORDINATOR), self.app.pk)
        for status in ("Rejected", "Pending", "Interview"):
            with self.assertRaises(ValidationError):
                services.change_application_status(self.acme, self.app.pk, status)

    def test_status_is_locked_once_coordinator_rejects(self):
        services.change_application_status(self.acme, self.app.pk, "Accepted")
        coordinator_services.reject_placement(make_user(Roles.COORDINATOR), self.app.pk, "No credit")
        with self.assertRaises(ValidationError):
            services.change_application_status(self.acme, self.app.pk, "Pending")
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "Accepted")
        self.assertEqual(self.app.placement_status, InternshipApplication.PLACEMENT_REJECTED)

    def test_withdrawn_application_cannot_be_changed_by_company(self):
        services.withdraw_application(self.student, self.app.pk)
        with self.assertRaises(ValidationError):
            services.change_application_status(self.acme, self.app.pk, "Accepted")


class StudentApplicationActionTests(TestCase):
    def setUp(self):
        company = make_company()
        self.student = make_student()
        self.other = make_student()
        self.app = make_application(self.student, make_internship(company, "One"))

    def test_withdraw_then_archive(self):
        self.client.force_login(self.student)
        self.client.post(reverse("withdraw_application", args=[self.app.pk]))
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "Withdrawn")

        self.client.post(reverse("archive_application", args=[self.app.pk]))
        self.app.refresh_from_db()
        self.assertTrue(self.app.archived_by_student)
        listed = self.client.get(reverse("my_applications")).context["applications"]
        self.assertNotIn(self.app, list(listed))
        archived = self.client.get(reverse("my_applications") + "?archived=1").context["applications"]
        self.assertIn(self.app, list(archived))

        url = reverse("unarchive_application", args=[self.app.pk])
        self.assertContains(self.client.get(reverse("my_applications") + "?archived=1"), url)
        self.assertEqual(self.client.get(url).status_code, 405)

        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.app.refresh_from_db()
        self.assertTrue(self.app.archived_by_student)

        self.client.force_login(self.student)
        response = self.client.post(url, follow=True)
        self.assertRedirects(response, reverse("my_applications"))
        self.assertIn(self.app, response.context["applications"])
        self.app.refresh_from_db()
        self.assertFalse(self.app.archived_by_student)
        self.assertEqual(self.app.status, "Withdrawn")

    def test_only_pending_can_be_withdrawn(self):
        self.app.status = "Accepted"
        self.app.save()
        with self.assertRaises(ValidationError):
            services.withdraw_application(self.student, self.app.pk)

    def test_pending_cannot_be_archived(self):
        with self.assertRaises(ValidationError):
            services.archive_application(self.student, self.app.pk)

    def test_cannot_touch_another_students_application(self):
        with self.assertRaises(PermissionDenied):
            services.withdraw_application(self.other, self.app.pk)
        self.client.force_login(self.other)
        response = self.client.post(reverse("withdraw_application", args=[self.app.pk]))
        self.assertEqual(response.status_code, 403)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, InternshipApplication.STATUS_CHOICES[0][0])
