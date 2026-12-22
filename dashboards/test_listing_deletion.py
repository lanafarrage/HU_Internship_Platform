from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from assistant import actions
from assistant.models import AIAction
from coordinator.services import approve_placement
from documents.models import Placement
from internships.models import Evaluation, InternshipApplication
from internships.services import PROTECTED_LISTING_MESSAGE, change_application_status


class ListingDeletionTests(TestCase):
    def setUp(self):
        self.company = make_company()
        self.student = make_student()
        self.listing = make_internship(self.company)
        self.url = reverse("dashboards:internship_delete", args=[self.listing.public_id])
        self.client.force_login(self.company)

    def test_manual_delete_preserves_placement_and_evaluation(self):
        application = make_application(
            self.student, self.listing, status="Accepted",
            placement_status=InternshipApplication.PLACEMENT_APPROVED,
        )
        evaluation = Evaluation.objects.create(
            application=application, **dict.fromkeys(Evaluation.RATING_FIELDS, 4),
            would_hire=True, comments="Completed the work.",
        )
        review = self.client.get(self.url)
        self.assertContains(review, PROTECTED_LISTING_MESSAGE)
        self.assertNotContains(review, '<button class="danger-button')
        self.assertRedirects(self.client.post(self.url), reverse("dashboards:company"))
        self.assertTrue(self.listing.__class__.objects.filter(pk=self.listing.pk).exists())
        self.assertTrue(Evaluation.objects.filter(pk=evaluation.pk).exists())

    def test_both_paths_recheck_after_coordinator_decision(self):
        application = make_application(self.student, self.listing)
        self.assertContains(self.client.get(self.url), 'type="submit">Delete listing')
        proposal = actions.propose(
            self.company, AIAction.Kind.DELETE_LISTING, "Delete listing", {"internship_id": self.listing.pk})
        change_application_status(self.company, application.pk, "Accepted")
        approve_placement(make_user(Roles.COORDINATOR), application.pk)
        self.assertRedirects(self.client.post(self.url), reverse("dashboards:company"))
        with self.assertRaisesMessage(ValidationError, PROTECTED_LISTING_MESSAGE):
            actions.confirm(self.company, proposal.pk)
        application.refresh_from_db()
        self.assertEqual(application.placement_status, InternshipApplication.PLACEMENT_APPROVED)

    def test_linked_legacy_placement_also_blocks_deletion(self):
        Placement.objects.create(student=self.student, internship=self.listing, title=self.listing.title)
        self.assertContains(self.client.get(self.url), PROTECTED_LISTING_MESSAGE)
        with self.assertRaisesMessage(ValidationError, PROTECTED_LISTING_MESSAGE):
            actions.propose(self.company, AIAction.Kind.DELETE_LISTING, "Delete listing", {
                "internship_id": self.listing.pk,
            })

    def test_owner_can_still_delete_listing_without_placement_records(self):
        application = make_application(self.student, self.listing)
        self.client.force_login(make_company())
        self.assertEqual(self.client.post(self.url).status_code, 404)
        self.client.force_login(self.company)
        self.assertRedirects(self.client.post(self.url), reverse("dashboards:company"))
        self.assertFalse(InternshipApplication.objects.filter(pk=application.pk).exists())
