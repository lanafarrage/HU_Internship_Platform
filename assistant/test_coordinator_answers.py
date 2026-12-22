import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from internships.models import InternshipApplication

from .services import ask_assistant


class CoordinatorAnswerTests(TestCase):
    def setUp(self):
        self.coordinator = make_user(Roles.COORDINATOR)
        self.student = make_student(
            full_name="Sara Ali", home_address="Private address")
        self.student.first_name = "Sara"
        self.student.last_name = "Ali"
        self.student.save(update_fields=["first_name", "last_name"])
        self.listing = make_internship(make_company(company_name="Acme Software"), "Frontend Internship")
        self.application = make_application(self.student, self.listing, status="Accepted",
                                            placement_status=InternshipApplication.PLACEMENT_APPROVED)

    @override_settings(AI_API_KEY="")
    def test_coordinator_chat_uses_live_placement_records_without_a_model(self):
        self.client.force_login(self.coordinator)
        response = self.client.post(reverse("assistant:ask"), json.dumps({
            "message": "What is Sara Ali's placement status?",
        }), content_type="application/json")
        message = response.json()["reply"]
        self.assertEqual(response.status_code, 200)
        for expected in ("Sara Ali", "Frontend Internship", "Acme Software", "Approved", "evaluation pending"):
            self.assertIn(expected, message)
        self.assertNotIn("Private address", message)
        self.assertNotIn(self.student.email, message)

    @override_settings(AI_API_KEY="")
    def test_lists_and_counts_use_coordinator_statuses(self):
        pending = make_student(full_name="Pending Person")
        make_application(pending, self.listing, status="Accepted")
        result = ask_assistant(self.coordinator, "How many placements are waiting for approval?")
        self.assertIn("Placements awaiting approval: 1.", result)
        self.assertNotIn("Pending Person", result)
        self.assertIn("Sara Ali", ask_assistant(self.coordinator, "List approved placements"))

    @override_settings(AI_API_KEY="test-key")
    def test_natural_language_classifier_cannot_supply_placement_data(self):
        with patch("assistant.coordinator_answers.complete_json", return_value={
            "kind": "placements", "query": "Frontend Internship", "status": "approved",
            "placements": [{"student": "Invented student"}],
        }) as classify:
            response = ask_assistant(self.coordinator, "Can you summarize the approved placement at Frontend Internship?")
        self.assertIn("Sara Ali", response)
        self.assertNotIn("Invented student", response)
        self.assertEqual(classify.call_args.args[1], {
            "question": "Can you summarize the approved placement at Frontend Internship?",
        })

    @override_settings(AI_API_KEY="")
    def test_other_roles_cannot_use_the_coordinator_answers(self):
        from .services import AssistantError

        for other in (self.student, self.listing.company, make_user(Roles.SUPERVISOR)):
            with self.subTest(role=other.role), self.assertRaises(AssistantError):
                ask_assistant(other, "What is Sara Ali's placement status?")
