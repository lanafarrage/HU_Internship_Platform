import json

from django.test import TestCase
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from coordinator.services import approve_placement
from internships.models import InternshipApplication

from .models import AIAction


class CoordinatorApprovalTests(TestCase):
    def setUp(self):
        self.coordinator = make_user(Roles.COORDINATOR)
        self.company = make_company()
        self.client.force_login(self.coordinator)

    def ask(self, message):
        response = self.client.post(reverse("assistant:ask"), json.dumps({"message": message}),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        action = AIAction.objects.get(user=self.coordinator, kind=AIAction.Kind.APPROVE_PLACEMENTS)
        self.assertEqual(response.json()["action_url"], reverse("assistant:action_detail", args=[action.pk]))
        return action

    def test_top_three_previews_only_company_accepted_placements(self):
        listing = make_internship(self.company, "Cybersecurity Intern", category="Cybersecurity",
                                  required_skills="Python, SQL")
        ranked = [make_application(make_student(skills=skills), listing, status="Accepted")
                  for skills in (["Python", "SQL"], ["Python"], ["SQL"], ["Excel"])]
        pending = make_application(make_student(skills=["Python", "SQL"]), listing)
        action = self.ask("accept top 3 applicants for cybersecurity internship")
        self.assertCountEqual(action.target_ids, [row.pk for row in ranked[:3]])
        review = self.client.get(reverse("assistant:action_detail", args=[action.pk]))
        self.assertContains(review, "100% skill match")
        self.assertContains(review, "Confirming makes these placements official")
        self.assertFalse(InternshipApplication.objects.filter(placement_status="Approved").exists())

        self.client.post(reverse("assistant:action_confirm", args=[action.pk]))
        self.assertCountEqual(InternshipApplication.objects.filter(placement_status="Approved")
                             .values_list("pk", flat=True), action.target_ids)
        pending.refresh_from_db()
        self.assertEqual(pending.status, "Pending")

    def test_approve_all_category_and_never_grab_records_added_after_preview(self):
        rows = [make_application(make_student(), make_internship(company, "Developer"), status="Accepted")
                for company in (self.company, make_company())]
        make_application(make_student(), make_internship(self.company, "Cybersecurity Intern", category="Cybersecurity"),
                         status="Accepted")
        action = self.ask("accept all applicants for software engineering internship")
        self.assertCountEqual(action.target_ids, [row.pk for row in rows])
        late = make_application(make_student(), rows[0].listing, status="Accepted")
        confirm_url = reverse("assistant:action_confirm", args=[action.pk])
        self.client.force_login(make_user(Roles.COORDINATOR))
        self.assertEqual(self.client.post(confirm_url).status_code, 403)
        self.client.force_login(self.coordinator)
        self.client.post(confirm_url)
        late.refresh_from_db()
        self.assertEqual(late.placement_status, "Pending")
        for row in rows:
            row.refresh_from_db()
            self.assertEqual(row.placement_status, "Approved")

    def test_a_stale_approval_leaves_the_remaining_placement_unchanged(self):
        listing = make_internship(self.company, "Cybersecurity Intern", category="Cybersecurity")
        first, second = [make_application(make_student(), listing, status="Accepted") for _ in range(2)]
        action = self.ask("approve all placements for cybersecurity")
        approve_placement(self.coordinator, first.pk)
        self.client.post(reverse("assistant:action_confirm", args=[action.pk]))
        second.refresh_from_db()
        action.refresh_from_db()
        self.assertEqual(second.placement_status, "Pending")
        self.assertEqual(action.status, AIAction.Status.PROPOSED)
