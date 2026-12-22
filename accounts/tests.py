from django.conf import settings
from django.core.cache import cache
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from .models import ROLE_CHOICES, User

PASSWORD = "StrongPassword123!"  # used for all test users


def signup_data(**extra):
    data = {
        "username": "2510052",
        "first_name": "Sara",
        "last_name": "Ali",
        "email": f"2510052@{settings.UNIVERSITY_EMAIL_DOMAIN}",
        "password1": PASSWORD,
        "password2": PASSWORD,
    }
    data.update(extra)
    return data


class RegistrationTests(TestCase):

    def setUp(self):
        cache.clear()

    def test_choice_page_links_to_both_signups(self):
        r = self.client.get(reverse("accounts:register"))
        self.assertContains(r, reverse("accounts:register_student"))
        self.assertContains(r, reverse("accounts:register_company"))

    def test_student_can_register(self):
        email = f"2510052@{settings.UNIVERSITY_EMAIL_DOMAIN.upper()}"
        r = self.client.post(reverse("accounts:register_student"), signup_data(email=email))
        self.assertRedirects(r, reverse("accounts:login"))
        user = User.objects.get(username="2510052")
        self.assertEqual(user.role, "student")
        self.assertEqual(user.email, email.lower())
        self.assertTrue(user.is_active)
        self.assertNotEqual(user.password, PASSWORD)
        self.assertEqual(len(mail.outbox), 0)
        self.assertRedirects(self.client.post(reverse("accounts:login"), {
            "username": user.username, "password": PASSWORD,
        }), reverse("dashboards:student"))

    def test_student_needs_university_email(self):
        for domain in ("gmail.com", "haigazian.edu.lb", f"{settings.UNIVERSITY_EMAIL_DOMAIN}.example.test",
                       f"alias.{settings.UNIVERSITY_EMAIL_DOMAIN}"):
            with self.subTest(domain=domain):
                self.client.post(reverse("accounts:register_student"), signup_data(email=f"sara@{domain}"))
                self.assertFalse(User.objects.filter(username="2510052").exists())

    def test_role_cannot_be_forged(self):
        self.client.post(reverse("accounts:register_student"),
                         signup_data(role="coordinator"))
        self.assertEqual(User.objects.get(username="2510052").role, "student")

    def test_company_can_register(self):
        r = self.client.post(reverse("accounts:register_company"), signup_data(
            username="acme_hr", email="omar@acme.com", company_name="Acme Corp"))
        self.assertRedirects(r, reverse("accounts:login"))
        user = User.objects.get(username="acme_hr")
        self.assertEqual(user.role, "company_rep")
        self.assertEqual(user.company_name, "Acme Corp")
        self.assertTrue(user.is_active)
        self.assertEqual(len(mail.outbox), 0)
        self.assertRedirects(self.client.post(reverse("accounts:login"), {
            "username": user.username, "password": PASSWORD,
        }), reverse("dashboards:company"))

    def test_company_rejects_personal_addresses_and_student_emails(self):
        for domain in ("GMAIL.COM", "outlook.com", "mail.yahoo.com", "icloud.com",
                       "proton.me", settings.UNIVERSITY_EMAIL_DOMAIN, "localhost", "[127.0.0.1]"):
            with self.subTest(domain=domain):
                self.client.post(reverse("accounts:register_company"), signup_data(
                    username="acme_hr", email=f"omar@{domain}", company_name="Acme Corp"))
                self.assertFalse(User.objects.filter(username="acme_hr").exists())


class LoginTests(TestCase):

    def setUp(self):
        # runs before every test in this class
        User.objects.create_user("2510052", "sara@haigazian.edu.lb", PASSWORD)

    def test_valid_login_redirects_to_role_dashboard(self):
        r = self.client.post(reverse("accounts:login"),
                             {"username": "2510052", "password": PASSWORD})
        self.assertRedirects(r, reverse("dashboards:student"))

    def test_invalid_login_shows_message(self):
        r = self.client.post(reverse("accounts:login"),
                             {"username": "2510052", "password": "wrong"})
        self.assertContains(r, "Invalid credentials")

    def test_home_requires_login(self):
        r = self.client.get(reverse("accounts:home"))
        self.assertRedirects(
            r, f"{reverse('accounts:login')}?next={reverse('accounts:home')}")


class SignupNameTests(TestCase):

    def test_student_signup_saves_first_and_last_name(self):
        # The form used to post firstName/lastName, so names were never saved
        self.client.post(reverse("accounts:register_student"), signup_data())
        user = User.objects.get(username="2510052")
        self.assertEqual((user.first_name, user.last_name), ("Sara", "Ali"))

    def test_signup_page_uses_django_field_names(self):
        r = self.client.get(reverse("accounts:register_student"))
        self.assertContains(r, 'name="first_name"')
        self.assertContains(r, 'name="last_name"')

    def test_name_is_required(self):
        self.client.post(reverse("accounts:register_student"), signup_data(first_name="", last_name=""))
        self.assertFalse(User.objects.filter(username="2510052").exists())

    def test_short_password_is_refused(self):
        self.client.post(reverse("accounts:register_student"),
                         signup_data(password1="Ab3$xyz", password2="Ab3$xyz"))
        self.assertFalse(User.objects.filter(username="2510052").exists())


class DisplayNameTests(TestCase):

    def test_welcome_shows_name_not_id(self):
        user = User.objects.create_user("12345", "12345@x.test", PASSWORD, first_name="Lana", last_name="Farrage")
        self.client.force_login(user)
        r = self.client.get(reverse("dashboards:student"))
        self.assertContains(r, "Welcome back, Lana Farrage!")
        self.assertNotContains(r, "Welcome back, 12345")

    def test_fallbacks(self):
        from profiles.models import StudentProfile
        student = User.objects.create_user("12345", "12345@x.test", PASSWORD)
        StudentProfile.objects.create(user=student, full_name="Lana Farrage")
        self.assertEqual(User.objects.get(pk=student.pk).display_name, "Lana Farrage")
        rep = User.objects.create_user("acme_hr", "hr@acme.test", PASSWORD, role="company_rep", company_name="Acme")
        self.assertEqual(rep.display_name, "Acme")

    def test_company_welcome_shows_name(self):
        rep = User.objects.create_user("acme_hr", "hr@acme.test", PASSWORD, role="company_rep",
                                       company_name="Acme", first_name="Lea", last_name="Mansour")
        self.client.force_login(rep)
        self.assertContains(self.client.get(reverse("dashboards:company")), "Welcome back, Lea Mansour!")


class LoginSecurityTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("2510052", "sara@x.test", PASSWORD, first_name="Sara")

    def tearDown(self):
        cache.clear()

    def login(self, password, username="2510052"):
        return self.client.post(reverse("accounts:login"), {"username": username, "password": password})

    def test_locks_after_repeated_failures_even_with_right_password(self):
        for _ in range(settings.LOGIN_MAX_FAILED_ATTEMPTS):
            self.login("wrong")
        r = self.login(PASSWORD)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Too many failed login attempts")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_success_resets_the_counter(self):
        for _ in range(settings.LOGIN_MAX_FAILED_ATTEMPTS - 1):
            self.login("wrong")
        self.assertEqual(self.login(PASSWORD).status_code, 302)
        self.client.post(reverse("accounts:logout"))
        for _ in range(settings.LOGIN_MAX_FAILED_ATTEMPTS - 1):
            self.login("wrong")
        self.assertEqual(self.login(PASSWORD).status_code, 302)

    def test_login_gives_new_session_id_and_greets_by_name(self):
        self.client.get(reverse("accounts:login"))
        before = self.client.cookies.get(settings.SESSION_COOKIE_NAME)
        r = self.login(PASSWORD)
        self.assertNotEqual(before and before.value, self.client.cookies[settings.SESSION_COOKIE_NAME].value)
        r = self.client.get(r.url)
        self.assertContains(r, "Logged in as Sara.")
        self.assertContains(r, "Welcome back, Sara!")

    def test_next_for_another_role_is_ignored(self):
        r = self.client.post(f"{reverse('accounts:login')}?next={reverse('dashboards:company')}",
                             {"username": "2510052", "password": PASSWORD, "next": reverse("dashboards:company")})
        self.assertRedirects(r, reverse("dashboards:student"))

    def test_next_for_own_role_is_kept(self):
        r = self.client.post(reverse("accounts:login"),
                             {"username": "2510052", "password": PASSWORD, "next": reverse("my_applications")})
        self.assertRedirects(r, reverse("my_applications"))

    def test_external_next_is_ignored(self):
        r = self.client.post(reverse("accounts:login"),
                             {"username": "2510052", "password": PASSWORD, "next": "https://evil.example/"})
        self.assertRedirects(r, reverse("dashboards:student"))

    def test_logged_in_user_is_sent_from_login_page_to_dashboard(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse("accounts:login")), reverse("dashboards:student"))


class LogoutAndSessionTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user("2510052", "sara@x.test", PASSWORD)
        self.client.force_login(self.user)

    def test_logout_requires_post(self):
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_ends_session_and_private_pages_need_login_again(self):
        r = self.client.post(reverse("accounts:logout"), follow=True)
        self.assertContains(r, "You have been logged out securely.")
        r = self.client.get(reverse("dashboards:student"))
        self.assertRedirects(r, f"{reverse('accounts:login')}?next={reverse('dashboards:student')}")

    def test_private_pages_are_not_cached(self):
        # So the browser's Back button can't show them after logout
        r = self.client.get(reverse("dashboards:student"))
        self.assertIn("no-store", r["Cache-Control"])

    def test_all_roles_stay_signed_in_after_inactivity(self):
        for role, _ in ROLE_CHOICES:
            with self.subTest(role=role):
                self.user.role = role
                self.user.save(update_fields=["role"])
                session = self.client.session
                session["_last_activity"] = 1  # legacy timestamp from before this change
                session.save()

                response = self.client.get(reverse("accounts:home"))
                self.assertTrue(response.wsgi_request.user.is_authenticated)
                cookie = response.cookies[settings.SESSION_COOKIE_NAME]
                self.assertGreater(int(cookie["max-age"]), 8 * 60 * 60)
                self.assertTrue(cookie["httponly"])



class WelcomePageTests(TestCase):

    def test_get_started_and_sign_up_buttons_link_to_login_and_signup(self):
        r = self.client.get(reverse("welcome"))
        self.assertContains(r, f'class="primary-btn" href="{reverse("accounts:login")}"')
        self.assertContains(r, f'class="secondary-btn" href="{reverse("accounts:register")}"')

    def test_back_links_are_real_urls(self):
        for name in ("accounts:login", "accounts:register"):
            r = self.client.get(reverse(name))
            self.assertNotContains(r, "history.back()")
            self.assertContains(r, f'href="{reverse("welcome")}"')

    def test_section_roots_redirect(self):
        self.assertRedirects(self.client.get("/accounts/"), reverse("accounts:login"))
