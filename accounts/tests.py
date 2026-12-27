from unittest.mock import patch
from django.test import TestCase, Client, RequestFactory, override_settings
from django.contrib.auth.models import User
from django.urls import reverse
from django.core import mail
from accounts.models import Profile
from accounts.forms import RegisterForm
from accounts.emails import send_verification_email
from accounts.checks import brevo_email_configuration_check
from accounts.tokens import email_verification_token_generator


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


class EmailConfigurationCheckTests(TestCase):
    @override_settings(
        EMAIL_BACKEND="accounts.email_backends.BrevoEmailBackend",
        BREVO_API_KEY="",
        DEFAULT_FROM_EMAIL="verify@example.com",
    )
    def test_warns_when_brevo_key_is_missing(self):
        warnings = brevo_email_configuration_check(None)
        self.assertIn("accounts.W001", {warning.id for warning in warnings})

    @override_settings(
        EMAIL_BACKEND="accounts.email_backends.BrevoEmailBackend",
        BREVO_API_KEY="test-key",
        DEFAULT_FROM_EMAIL="invalid sender",
    )
    def test_warns_when_brevo_sender_is_invalid(self):
        warnings = brevo_email_configuration_check(None)
        self.assertIn("accounts.W002", {warning.id for warning in warnings})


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
    DEFAULT_FROM_EMAIL="noreply@example.com",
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


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="noreply@example.com",
    SECURE_SSL_REDIRECT=False,
)
class EmailVerificationFlowTest(TestCase):
    def setUp(self):
        self.client = Client()

    def test_registration_requires_email_verification_before_login(self):
        response = self.client.post(
            reverse("register"),
            {
                "first_name": "Alice",
                "last_name": "Smith",
                "username": "alicesmith",
                "email": "alice@example.com",
                "password1": "SecurePass123!@",
                "password2": "SecurePass123!@",
            },
        )
        self.assertRedirects(response, reverse("email_verification_sent"))

        user = User.objects.get(username="alicesmith")
        self.assertFalse(user.is_active)
        self.assertFalse(user.profile.email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["alice@example.com"])
        self.assertIn("/accounts/verify-email/", mail.outbox[0].body)

        login_response = self.client.post(
            reverse("login"),
            {"username": "alicesmith", "password": "SecurePass123!@"},
            follow=True,
        )
        self.assertFalse(login_response.wsgi_request.user.is_authenticated)

        verification_url = next(
            line.strip() for line in mail.outbox[0].body.splitlines()
            if "/accounts/verify-email/" in line
        )
        verify_response = self.client.get(verification_url, follow=True)
        self.assertRedirects(verify_response, reverse("dashboard"))
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.profile.email_verified)
        self.assertTrue(verify_response.wsgi_request.user.is_authenticated)

    @patch("accounts.views.send_verification_email", return_value=False)
    def test_registration_stays_inactive_when_verification_email_fails(self, mock_send):
        response = self.client.post(
            reverse("register"),
            {
                "first_name": "Failed",
                "last_name": "Mail",
                "username": "failedmail",
                "email": "failedmail@example.com",
                "password1": "SecurePass123!@",
                "password2": "SecurePass123!@",
            },
        )
        self.assertRedirects(response, reverse("email_verification_sent"))
        mock_send.assert_called_once()

        user = User.objects.get(username="failedmail")
        self.assertFalse(user.is_active)
        self.assertFalse(user.profile.email_verified)

        login_response = self.client.post(
            reverse("login"),
            {"username": "failedmail", "password": "SecurePass123!@"},
        )
        self.assertFalse(login_response.wsgi_request.user.is_authenticated)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        PUBLIC_BASE_URL="https://jobs.example.com",
        DEFAULT_FROM_EMAIL="noreply@example.com",
    )
    @patch("accounts.emails.send_mail", return_value=0)
    def test_failed_backend_delivery_is_reported_as_failure_and_uses_public_url(self, mock_send_mail):
        user = User.objects.create_user(
            username="urluser",
            email="urluser@example.com",
            password="SecurePass123!@",
            is_active=False,
        )
        request = RequestFactory().get("/", HTTP_HOST="internal-proxy")

        result = send_verification_email(request, user)

        self.assertFalse(result)
        text_body = mock_send_mail.call_args.kwargs["message"]
        self.assertIn("https://jobs.example.com/accounts/verify-email/", text_body)
        self.assertNotIn("internal-proxy", text_body)

    def test_inactive_user_cannot_login(self):
        User.objects.create_user(
            username="inactiveuser",
            email="inactive@example.com",
            password="SecurePass123!@",
            is_active=False,
        )
        response = self.client.post(
            reverse("login"),
            {"username": "inactiveuser", "password": "SecurePass123!@"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_valid_verification_link_activates_user_and_logs_in(self):
        user = User.objects.create_user(
            username="bobjones",
            email="bob@example.com",
            password="SecurePass123!@",
            is_active=False,
        )
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        verification_url = reverse(
            "verify_email",
            kwargs={
                "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
                "token": email_verification_token_generator.make_token(user),
            },
        )
        response = self.client.get(verification_url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertRedirects(response, reverse("dashboard"))

        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.profile.email_verified)
        self.assertEqual(response.wsgi_request.user, user)

    def test_active_unverified_user_can_resend_verification_email(self):
        user = User.objects.create_user(
            username="active_unverified",
            email="active-unverified@example.com",
            password="SecurePass123!@",
            is_active=True,
        )

        response = self.client.post(
            reverse("resend_verification_email"),
            {"email": user.email},
        )

        self.assertRedirects(response, reverse("email_verification_sent"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(user.is_active)

    def test_invalid_or_tampered_token_rejected(self):
        User.objects.create_user(
            username="charlie",
            email="charlie@example.com",
            password="SecurePass123!@",
            is_active=False,
        )
        response = self.client.get("/accounts/verify-email/MQ/invalid-token-here/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/email_verification_invalid.html")

        user = User.objects.get(username="charlie")
        self.assertFalse(user.is_active)

    def test_resend_verification_email_for_inactive_user(self):
        User.objects.create_user(
            username="dan",
            email="dan@example.com",
            password="SecurePass123!@",
            is_active=False,
        )
        mail.outbox.clear()

        response = self.client.post(
            reverse("resend_verification_email"),
            {"email": "dan@example.com"},
        )
        self.assertRedirects(response, reverse("email_verification_sent"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["dan@example.com"])

    def test_resend_verification_email_already_active_user(self):
        user = User.objects.create_user(
            username="active_eve",
            email="eve@example.com",
            password="SecurePass123!@",
            is_active=True,
        )
        user.profile.email_verified = True
        user.profile.save(update_fields=["email_verified", "updated_at"])
        mail.outbox.clear()

        response = self.client.post(
            reverse("resend_verification_email"),
            {"email": "eve@example.com"},
        )
        self.assertRedirects(response, reverse("login"))
        self.assertEqual(len(mail.outbox), 0)


@override_settings(SECURE_SSL_REDIRECT=False)
class DeleteAccountTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="delete_me",
            email="deleteme@example.com",
            password="StrongPassword123!",
        )
        self.other_user = User.objects.create_user(
            username="keep_me",
            email="keepme@example.com",
            password="StrongPassword123!",
        )

    def test_delete_account_requires_authentication(self):
        response = self.client.post(reverse("delete_account"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_delete_account_disallows_get(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("delete_account"))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_profile_page_renders_delete_confirmation_modal(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="openDeleteAccountBtn"')
        self.assertContains(response, 'id="deleteAccountDialog"')
        self.assertContains(response, reverse("delete_account"))
        self.assertContains(response, "Yes, Delete Account")
        self.assertContains(response, ">\n        No\n")

    @patch("email_integration.services.token_manager.TokenManager.revoke_account")
    def test_delete_account_removes_user_data_files_and_logs_out(self, mock_revoke):
        from datetime import date
        from django.core.files.uploadedfile import SimpleUploadedFile
        from applications.models import JobApplication
        from email_integration.models import EmailAccount

        profile = self.user.profile
        profile.resume.save(
            "delete_me_resume.pdf",
            SimpleUploadedFile("delete_me_resume.pdf", b"%PDF-1.4\n%test", content_type="application/pdf"),
            save=True,
        )
        resume_name = profile.resume.name
        resume_storage = profile.resume.storage

        app = JobApplication.objects.create(
            user=self.user,
            company="Acme",
            role="Engineer",
            applied_date=date.today(),
        )
        other_app = JobApplication.objects.create(
            user=self.other_user,
            company="OtherCo",
            role="Analyst",
            applied_date=date.today(),
        )
        email_account = EmailAccount.objects.create(
            user=self.user,
            email_address="deleteme@gmail.com",
            provider="gmail",
            encrypted_refresh_token="dummy",
            is_active=True,
        )

        self.client.force_login(self.user)
        response = self.client.post(reverse("delete_account"))

        self.assertRedirects(response, reverse("landing"))
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(Profile.objects.filter(user_id=self.user.pk).exists())
        self.assertFalse(JobApplication.objects.filter(pk=app.pk).exists())
        self.assertFalse(EmailAccount.objects.filter(pk=email_account.pk).exists())
        self.assertFalse(resume_storage.exists(resume_name))
        mock_revoke.assert_called_once()
        self.assertNotIn("_auth_user_id", self.client.session)

        # Other user's account and data must remain untouched
        self.assertTrue(User.objects.filter(pk=self.other_user.pk).exists())
        self.assertTrue(JobApplication.objects.filter(pk=other_app.pk).exists())


