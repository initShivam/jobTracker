from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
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
        http_client = Client(SERVER_NAME="testserver")
        response = http_client.get(reverse("profile"))
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response.url.startswith("https://"))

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
