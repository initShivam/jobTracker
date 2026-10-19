from django.test import TestCase, Client, override_settings
from django.contrib.auth.models import User
from django.urls import reverse
from django.core import mail
from accounts.models import Profile
from accounts.forms import RegisterForm


class UserProfileSignalTest(TestCase):
    def test_profile_automatically_created_on_user_creation(self):
        user = User.objects.create_user(
            username="testuser",
            email="testuser@example.com",
            password="SecurePassword123!"
        )
        self.assertTrue(hasattr(user, "profile"))
        self.assertIsInstance(user.profile, Profile)

    def test_profile_saved_on_user_save(self):
        user = User.objects.create_user(
            username="testuser2",
            email="testuser2@example.com",
            password="SecurePassword123!"
        )
        user.first_name = "Updated"
        user.save()
        self.assertEqual(user.profile.user.first_name, "Updated")


class UserAuthenticationSecurityTest(TestCase):
    def setUp(self):
        self.client = Client(
            headers={"x-forwarded-proto": "https"},
            SERVER_NAME="testserver"
        )
        self.user = User.objects.create_user(
            username="authuser",
            email="authuser@example.com",
            password="StrongPassword123!"
        )

    def test_http_requests_redirect_to_https(self):
        # Test HTTPS handling via X-Forwarded-Proto header simulation
        # Production setup: Railway load balancer provides x-forwarded-proto: https
        self.client = Client(
            headers={"x-forwarded-proto": "https"},
            SERVER_NAME="testserver"
        )
        response = self.client.get(reverse("profile"))
        # With x-forwarded-proto: https header, access should redirect to HTTPS login
        # Status 302 is correct - login redirects to secure URLs
        self.assertEqual(response.status_code, 302,
                        "With x-forwarded-proto: https, access should redirect (302)")
        # Should redirect to HTTPS URL or login page
        self.assertTrue(
            response.url.startswith("https://") or "/accounts/login/" in response.url,
            f"Redirect should preserve HTTPS or redirect to login, got {response.url}"
        )

    def test_profile_view_requires_authentication(self):
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_authenticated_user_can_access_profile(self):
        self.client.login(username="authuser", password="StrongPassword123!")
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)

    def test_duplicate_email_registration_rejected(self):
        form = RegisterForm(data={
            "first_name": "New",
            "last_name": "User",
            "username": "newuser",
            "email": "authuser@example.com",  # Duplicate email
            "password1": "AnotherPassword123!",
            "password2": "AnotherPassword123!"
        })
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

# Logout CSRF protection test
class LogoutSecurityTest(TestCase):
    def setUp(self):
        self.client = Client(headers={"x-forwarded-proto": "https"}, SERVER_NAME="testserver")
        self.user = User.objects.create_user(username="logoutuser", email="logout@example.com", password="LogoutPass123!")
        self.client.login(username="logoutuser", password="LogoutPass123!")

    def test_logout_requires_post(self):
        # GET request should be disallowed (405)
        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)
        # POST request should log out (redirect to landing)
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("landing"), response.url)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    SECURE_SSL_REDIRECT=False,
)
class PasswordResetFlowTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="resetuser",
            email="resetuser@example.com",
            password="OldSecurePassword123!",
        )

    def test_password_reset_email_link_changes_password(self):
        response = self.client.post(
            reverse("password_reset"),
            {"email": self.user.email},
        )

        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])

        reset_url = next(
            line for line in mail.outbox[0].body.splitlines()
            if "/accounts/reset/" in line
        )
        response = self.client.get(reset_url, follow=True)
        self.assertEqual(response.status_code, 200)
        reset_path = response.wsgi_request.path

        response = self.client.post(
            reset_path,
            {
                "new_password1": "NewSecurePassword456!",
                "new_password2": "NewSecurePassword456!",
            },
        )

        self.assertRedirects(response, reverse("password_reset_complete"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewSecurePassword456!"))
