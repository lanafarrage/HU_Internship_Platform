"""The university's "Evaluation of Intern" form, filled in by the company."""
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.factories import make_application, make_company, make_internship, make_student, make_user
from accounts.models import Roles
from internships import services as application_services
from placements.models import InternEvaluationReport


def report_data(**extra):
    data = {
        "organization_name": "Acme (IT department)", "organization_work_type": "Software development",
        "supervisor_name": "Lea Mansour", "supervisor_position": "Team lead",
        "supervisor_email": "lea@acme.example", "supervisor_phone": "01 234 567 ext. 12",
        "intern_name": "ignored", "tasks_done": "Built a reporting dashboard.",
        "would_hire": "True", "comments": "Great intern.", "signature": "Lea Mansour",
        "signed_on": timezone.localdate().isoformat(),
    }
    for name in InternEvaluationReport.rating_field_names():
        data[name] = "4"
    data["punctuality"] = "2"
    data.update(extra)
    return data


class InternReportTests(TestCase):

    def setUp(self):
        self.company = make_company(company_name="Acme")
        self.listing = make_internship(self.company)
        self.student = make_student()
        self.application = make_application(self.student, self.listing)
        self.url = reverse("placements:intern_report_create", args=[self.application.pk])

    def accept(self):
        application_services.change_application_status(self.company, self.application.pk, "Accepted")

    def test_only_accepted_applicants_can_be_evaluated(self):
        self.client.force_login(self.company)
        self.assertRedirects(self.client.get(self.url), reverse("company_applications"))
        self.accept()
        r = self.client.get(self.url)
        self.assertContains(r, "EVALUATION OF INTERN")
        self.assertContains(r, "Demonstrated the ability to learn")
        self.assertContains(r, "Dressed appropriately")

    def test_company_submits_report_and_others_can_read_it(self):
        self.accept()
        self.client.force_login(self.company)
        r = self.client.post(self.url, report_data())
        report = InternEvaluationReport.objects.get()
        self.assertRedirects(r, reverse("placements:intern_report_detail", args=[report.pk]))
        self.assertEqual(report.intern_name, self.student.profile.full_name)   # not from the browser
        self.assertEqual(report.punctuality, 2)
        self.assertTrue(report.would_hire)
        self.assertEqual(report.student, self.student)

        detail = reverse("placements:intern_report_detail", args=[report.pk])
        for user, status in [(self.student, 200), (make_user(Roles.COORDINATOR), 200),
                             (make_company(company_name="Other"), 404), (make_student(), 404)]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(detail).status_code, status, user.username)

    def test_every_statement_needs_an_answer(self):
        self.accept()
        self.client.force_login(self.company)
        r = self.client.post(self.url, report_data(team_worker=""))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(InternEvaluationReport.objects.exists())

    def test_one_report_per_intern(self):
        self.accept()
        self.client.force_login(self.company)
        self.client.post(self.url, report_data())
        r = self.client.get(self.url)
        self.assertRedirects(r, reverse("placements:intern_report_detail",
                                        args=[InternEvaluationReport.objects.get().pk]))
        self.client.post(self.url, report_data())
        self.assertEqual(InternEvaluationReport.objects.count(), 1)

    def test_other_company_cannot_evaluate(self):
        self.accept()
        self.client.force_login(make_company(company_name="Other"))
        self.assertEqual(self.client.post(self.url, report_data()).status_code, 404)
        self.assertFalse(InternEvaluationReport.objects.exists())

    def test_evaluation_list_shows_who_is_waiting(self):
        self.accept()
        self.client.force_login(self.company)
        r = self.client.get(reverse("placements:evaluation_list"))
        self.assertContains(r, "Waiting for your evaluation")
        self.assertContains(r, self.url)
