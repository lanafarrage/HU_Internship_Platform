from django.test import TestCase
from django.urls import reverse

from accounts.factories import make_company, make_internship, make_student
from profiles.models import CompanyProfile


class CompanyProfileTests(TestCase):

    def setUp(self):
        self.rep = make_company(company_name="Acme")
        self.client.force_login(self.rep)

    def data(self, **extra):
        data = {"company_name": "Acme Software", "first_name": "Lea", "last_name": "Mansour",
                "email": "hr@acme-software.example", "location": "Hamra, Beirut",
                "working_hours": "Mon-Fri 9:00-17:00", "overview": "We build web apps."}
        data.update(extra)
        return data

    def test_rep_can_edit_profile_and_dashboard_shows_it(self):
        r = self.client.post(reverse("dashboards:company_profile"), self.data())
        self.assertRedirects(r, reverse("dashboards:company"))
        self.rep.refresh_from_db()
        self.assertEqual((self.rep.company_name, self.rep.email), ("Acme Software", "hr@acme-software.example"))
        profile = CompanyProfile.objects.get(user=self.rep)
        self.assertEqual(profile.working_hours, "Mon-Fri 9:00-17:00")
        r = self.client.get(reverse("dashboards:company"))
        for text in ("We build web apps.", "Hamra, Beirut", "Mon-Fri 9:00-17:00", "Edit profile"):
            self.assertContains(r, text)

    def test_free_or_taken_email_is_refused(self):
        other = make_company(company_name="Other")
        for email in ("lea@gmail.com", other.email):
            r = self.client.post(reverse("dashboards:company_profile"), self.data(email=email))
            self.assertEqual(r.status_code, 200)
        self.rep.refresh_from_db()
        self.assertNotIn(self.rep.email, ("lea@gmail.com", other.email))

    def test_students_cannot_open_it(self):
        self.client.force_login(make_student())
        self.assertEqual(self.client.get(reverse("dashboards:company_profile")).status_code, 403)

    def test_students_see_company_details_when_applying(self):
        self.client.post(reverse("dashboards:company_profile"), self.data())
        listing = make_internship(self.rep)
        self.client.force_login(make_student())
        r = self.client.get(reverse("apply_internship", args=[listing.public_id]))
        self.assertContains(r, "We build web apps.")
        self.assertContains(r, "Mon-Fri 9:00-17:00")
