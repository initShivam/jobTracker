from unittest.mock import patch
from urllib.parse import urlsplit

from django.core import mail
from django.core.mail import send_mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.contrib.auth.models import User

from accounts.email_backends import ResendDeliveryError
from resend.exceptions import ResendError


@override_settings(
    EMAIL_BACKEND="accounts.email_backends.ResendEmailBackend",
    RESEND_API_KEY="re_test_secret_value",
    DEFAULT_FROM_EMAIL="Nexaris <verify@example.com>",
    PUBLIC_BASE_URL="https://jobs.example.com",
    SECURE_SSL_REDIRECT=False,
)
class ResendEmailBackendTests(TestCase):
    @patch("accounts.email_backends.resend.Emails.send", return_value={"id": "email_123"})
    def test_sends_html_and_text_with_resend(self, resend_send):
        sent = send_mail(
            "Subject",
            "Plain body",
            None,
            ["person@example.com"],
            html_message="<p>HTML body</p>",
            fail_silently=False,
        )

        self.assertEqual(sent, 1)
        params = resend_send.call_args.args[0]
        self.assertEqual(params["from"], "Nexaris <verify@example.com>")
        self.assertEqual(params["to"], ["person@example.com"])
        self.assertEqual(params["text"], "Plain body")
        self.assertEqual(params["html"], "<p>HTML body</p>")

    @patch("accounts.email_backends.resend.Emails.send")
    def test_invalid_api_key_is_reported_without_logging_secret(self, resend_send):
        resend_send.side_effect = ResendError(
            code=401,
            error_type="invalid_api_key",
            message="The API key re_test_secret_value is invalid",
            suggested_action="Create a valid key",
        )

        with self.assertLogs("accounts.email_backends", level="ERROR") as logs:
            with self.assertRaises(ResendDeliveryError) as raised:
                send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.code, 401)
        self.assertNotIn("re_test_secret_value", "\n".join(logs.output))
        self.assertIn("invalid_api_key", "\n".join(logs.output))

    @patch("accounts.email_backends.resend.Emails.send")
    def test_invalid_recipient_is_rejected_before_api_call(self, resend_send):
        with self.assertRaises(ResendDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["bad address"])
        self.assertEqual(raised.exception.error_type, "invalid_address")
        resend_send.assert_not_called()

    @patch("accounts.email_backends.resend.Emails.send")
    def test_api_timeout_is_reported_without_request_secrets(self, resend_send):
        # The Resend SDK wraps requests timeouts as HttpClientError ResendError.
        resend_send.side_effect = ResendError(
            code=500,
            error_type="HttpClientError",
            message="Request failed: HTTPSConnectionPool timed out",
            suggested_action="Retry the request",
        )

        with self.assertLogs("accounts.email_backends", level="ERROR") as logs:
            with self.assertRaises(ResendDeliveryError) as raised:
                send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.error_type, "HttpClientError")
        self.assertNotIn("re_test_secret_value", "\n".join(logs.output))

    @patch("accounts.email_backends.resend.Emails.send")
    def test_rate_limit_is_reported_with_api_status(self, resend_send):
        resend_send.side_effect = ResendError(
            code=429,
            error_type="rate_limit_exceeded",
            message="Too many requests",
            suggested_action="Retry later",
        )

        with self.assertRaises(ResendDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["person@example.com"])
        self.assertEqual(raised.exception.code, 429)
        self.assertEqual(raised.exception.error_type, "rate_limit_exceeded")

    @patch("accounts.email_backends.resend.Emails.send")
    def test_api_delivery_failure_is_not_counted_as_sent(self, resend_send):
        resend_send.side_effect = ResendError(
            code=422,
            error_type="validation_error",
            message="Domain is not verified",
            suggested_action="Verify a sender domain",
        )

        with self.assertRaises(ResendDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["person@example.com"])
        self.assertEqual(raised.exception.code, 422)

    @patch("accounts.email_backends.resend.Emails.send", return_value={"id": "email_verify_456"})
    def test_registration_verification_link_round_trip_and_resend(self, resend_send):
        client = Client()
        response = client.post(reverse("register"), {
            "first_name": "Test",
            "last_name": "User",
            "username": "resenduser",
            "email": "resenduser@example.com",
            "password1": "SecurePassword123!",
            "password2": "SecurePassword123!",
        })
        self.assertRedirects(response, reverse("email_verification_sent"))

        user = User.objects.get(username="resenduser")
        self.assertTrue(user.is_active)
        self.assertFalse(user.profile.email_verified)
        self.assertEqual(resend_send.call_count, 1)
        params = resend_send.call_args.args[0]
        self.assertIn("https://jobs.example.com/accounts/verify-email/", params["text"])
        self.assertIn("Verify Email Address", params["html"])

        verification_url = next(
            line for line in params["text"].splitlines()
            if "https://jobs.example.com/accounts/verify-email/" in line
        )
        verification_path = urlsplit(verification_url).path
        client.post(reverse("resend_verification_email"), {"email": user.email})
        self.assertEqual(resend_send.call_count, 2)

        verified_response = client.get(verification_path)
        self.assertRedirects(verified_response, reverse("dashboard"))
        user.refresh_from_db()
        self.assertTrue(user.profile.email_verified)


    @patch("accounts.email_backends.resend.Emails.send", return_value={"id": "pwreset_1"})
    def test_password_reset_send_mail_uses_resend_backend(self, resend_send):
        user = User.objects.create_user(
            username="passwordreset",
            email="passwordreset@example.com",
            password="SecurePassword123!",
        )
        sent = send_mail(
            "Password reset",
            "Reset your password",
            None,
            [user.email],
            fail_silently=False,
        )
        self.assertEqual(sent, 1)
        self.assertEqual(resend_send.call_args.args[0]["to"], [user.email])
