from unittest.mock import MagicMock, patch
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from email_integration.models import EmailAccount
from email_integration.services.token_manager import (
    TokenError,
    TokenManager,
    TokenRevokedError,
    decrypt_token,
    encrypt_token,
)


@override_settings(
    GOOGLE_OAUTH_CLIENT_ID="mock-client-id.apps.googleusercontent.com",
    GOOGLE_OAUTH_CLIENT_SECRET="mock-client-secret",
    GOOGLE_OAUTH_REDIRECT_URI="https://jobtracker-xxeh.onrender.com/integrations/gmail/callback/",
)
class GmailOAuthTests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(username="usera", password="passwordA123!")
        self.user_b = User.objects.create_user(username="userb", password="passwordB123!")

    def test_callback_url_reverses_and_resolves_correctly(self):
        resolved_url = reverse("email_integration:callback")
        self.assertEqual(resolved_url, "/integrations/gmail/callback/")

    def test_callback_endpoint_exists_not_404(self):
        self.client.login(username="usera", password="passwordA123!")
        # GET directly to the exact path Google redirects to
        response = self.client.get("/integrations/gmail/callback/")
        # Should NOT return 404
        self.assertNotEqual(response.status_code, 404)
        # Without state, it should redirect to dashboard with an error message
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("email_integration:dashboard"))

    def test_callback_unauthenticated_redirects_to_login(self):
        self.client.logout()
        response = self.client.get("/integrations/gmail/callback/?code=123&state=abc")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_callback_handles_user_denied_access(self):
        self.client.login(username="usera", password="passwordA123!")
        response = self.client.get("/integrations/gmail/callback/?error=access_denied")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("email_integration:dashboard"))

    def test_callback_handles_missing_code_with_valid_state(self):
        self.client.login(username="usera", password="passwordA123!")
        session = self.client.session
        session["gmail_oauth_state"] = "valid-state-123"
        session.save()

        response = self.client.get("/integrations/gmail/callback/?state=valid-state-123")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("email_integration:dashboard"))

    def test_token_encryption_and_decryption(self):
        plain = "1//mock-refresh-token-xyz-secret-987"
        encrypted = encrypt_token(plain)
        self.assertNotEqual(plain, encrypted)
        decrypted = decrypt_token(encrypted)
        self.assertEqual(plain, decrypted)

    def test_connect_redirects_to_google_with_state(self):
        self.client.login(username="usera", password="passwordA123!")
        response = self.client.get(reverse("email_integration:connect"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts.google.com", response.url)
        self.assertIn("mock-client-id", response.url)
        # Verify state is stored in session
        self.assertIn("gmail_oauth_state", self.client.session)

    def test_callback_fails_with_invalid_state(self):
        self.client.login(username="usera", password="passwordA123!")
        session = self.client.session
        session["gmail_oauth_state"] = "valid-state-123"
        session.save()

        # Forged or mismatched state
        response = self.client.get(reverse("email_integration:callback") + "?code=mock-code&state=forged-state")
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EmailAccount.objects.filter(user=self.user_a).exists())

    @patch("email_integration.views.requests.post")
    @patch("email_integration.views.requests.get")
    def test_callback_success_creates_email_account(self, mock_get, mock_post):
        self.client.login(username="usera", password="passwordA123!")
        session = self.client.session
        session["gmail_oauth_state"] = "valid-state-123"
        session.save()

        # Mock token exchange
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "mock-access-token-1",
                "refresh_token": "mock-refresh-token-1",
                "expires_in": 3600,
                "scope": "https://www.googleapis.com/auth/gmail.readonly email openid",
            },
        )
        # Mock userinfo
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"email": "usera.jobsearch@gmail.com", "email_verified": True},
        )

        response = self.client.get(reverse("email_integration:callback") + "?code=valid-code&state=valid-state-123")
        self.assertEqual(response.status_code, 302)

        account = EmailAccount.objects.get(user=self.user_a)
        self.assertEqual(account.email_address, "usera.jobsearch@gmail.com")
        self.assertTrue(account.is_active)
        # Verify token was encrypted at rest
        self.assertNotEqual(account.encrypted_refresh_token, "mock-refresh-token-1")
        self.assertEqual(decrypt_token(account.encrypted_refresh_token), "mock-refresh-token-1")

    @patch("email_integration.views.requests.post")
    @patch("email_integration.views.requests.get")
    def test_callback_does_not_guess_mailbox_when_google_identity_lookup_fails(self, mock_get, mock_post):
        self.client.login(username="usera", password="passwordA123!")
        session = self.client.session
        session["gmail_oauth_state"] = "valid-state-123"
        session.save()
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "mock-access-token-1",
                "refresh_token": "mock-refresh-token-1",
                "scope": "https://www.googleapis.com/auth/gmail.readonly email openid",
            },
        )
        mock_get.return_value = MagicMock(status_code=503, json=lambda: {})

        response = self.client.get(
            reverse("email_integration:callback") + "?code=valid-code&state=valid-state-123"
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(EmailAccount.objects.filter(user=self.user_a).exists())

    @patch("email_integration.views.requests.post")
    @patch("email_integration.views.requests.get")
    def test_callback_requires_refresh_token_for_new_connection(self, mock_get, mock_post):
        self.client.login(username="usera", password="passwordA123!")
        session = self.client.session
        session["gmail_oauth_state"] = "valid-state-123"
        session.save()
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "mock-access-token-1",
                "scope": "https://www.googleapis.com/auth/gmail.readonly email openid",
            },
        )
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"email": "usera.jobsearch@gmail.com", "email_verified": True},
        )

        response = self.client.get(
            reverse("email_integration:callback") + "?code=valid-code&state=valid-state-123"
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(EmailAccount.objects.filter(user=self.user_a).exists())

    @patch("email_integration.services.token_manager.requests.post")
    def test_disconnect_revokes_token_and_marks_inactive(self, mock_post):
        mock_post.return_value = MagicMock(status_code=200)

        account = EmailAccount.objects.create(
            user=self.user_a,
            email_address="usera@gmail.com",
            encrypted_refresh_token=encrypt_token("active-rt"),
            is_active=True,
        )

        self.client.login(username="usera", password="passwordA123!")
        response = self.client.post(reverse("email_integration:disconnect"))
        self.assertEqual(response.status_code, 302)

        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertEqual(account.encrypted_refresh_token, "")

    @patch("email_integration.services.token_manager.requests.post")
    def test_token_refresh_revoked_deactivates_account(self, mock_post):
        account = EmailAccount.objects.create(
            user=self.user_a,
            email_address="usera@gmail.com",
            encrypted_refresh_token=encrypt_token("invalid-rt"),
            is_active=True,
        )

        # Provider returns invalid_grant
        mock_post.return_value = MagicMock(
            status_code=400,
            text='{"error": "invalid_grant", "error_description": "Token has been expired or revoked."}',
            json=lambda: {"error": "invalid_grant", "error_description": "Token has been expired or revoked."},
        )

        with self.assertRaises(TokenRevokedError):
            TokenManager.get_valid_access_token(account)

        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertIn("revoked", account.last_sync_error.lower())

    def test_token_decryption_failure_deactivates_account(self):
        account = EmailAccount.objects.create(
            user=self.user_a,
            email_address="usera@gmail.com",
            encrypted_refresh_token="gAAAAABinvalid-or-corrupted-ciphertext-padding",
            is_active=True,
        )

        with self.assertRaises(TokenRevokedError):
            TokenManager.get_valid_access_token(account)

        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertEqual(account.last_sync_status, "failed")
        self.assertIn("could not be decrypted", account.last_sync_error.lower())

    def test_disconnect_succeeds_even_when_token_is_undecryptable(self):
        account = EmailAccount.objects.create(
            user=self.user_a,
            email_address="usera@gmail.com",
            encrypted_refresh_token="gAAAAABundecryptable-token-data",
            is_active=False,
        )

        self.client.login(username="usera", password="passwordA123!")
        response = self.client.post(reverse("email_integration:disconnect"))
        self.assertEqual(response.status_code, 302)

        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertEqual(account.encrypted_refresh_token, "")
