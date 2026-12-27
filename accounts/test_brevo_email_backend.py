import base64
import re
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import requests
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives, send_mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.email_backends import BREVO_API_URL, BrevoDeliveryError


def _mock_response(status_code=201, json_data=None, text=""):
    response = Mock()
    response.status_code = status_code
    response.text = text
    if json_data is None:
        response.json.side_effect = ValueError("No JSON")
    else:
        response.json.return_value = json_data
    return response


@override_settings(
    EMAIL_BACKEND="accounts.email_backends.BrevoEmailBackend",
    BREVO_API_KEY="xkeysib-test-secret-value",
    BREVO_TIMEOUT_SECONDS=12,
    DEFAULT_FROM_EMAIL="Nexaris <verify@example.com>",
    PUBLIC_BASE_URL="https://jobs.example.com",
    SECURE_SSL_REDIRECT=False,
)
class BrevoEmailBackendTests(TestCase):
    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(201, {"messageId": "<msg_123@relay.brevo.com>"}),
    )
    def test_sends_html_email_with_brevo_headers_and_payload(self, mock_post):
        sent = send_mail(
            "Subject",
            "Plain body",
            None,
            ["Jane Doe <person@example.com>"],
            html_message="<p>HTML body</p>",
            fail_silently=False,
        )

        self.assertEqual(sent, 1)
        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], BREVO_API_URL)
        self.assertEqual(kwargs["timeout"], 12.0)
        self.assertEqual(
            kwargs["headers"],
            {
                "api-key": "xkeysib-test-secret-value",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        payload = kwargs["json"]
        self.assertEqual(payload["sender"], {"email": "verify@example.com", "name": "Nexaris"})
        self.assertEqual(payload["to"], [{"email": "person@example.com", "name": "Jane Doe"}])
        self.assertEqual(payload["subject"], "Subject")
        self.assertEqual(payload["htmlContent"], "<p>HTML body</p>")
        self.assertNotIn("textContent", payload)

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(201, {"messageId": "<msg_plain@relay.brevo.com>"}),
    )
    def test_sends_plain_text_email_with_text_content(self, mock_post):
        sent = send_mail(
            "Plain subject",
            "Plain body only",
            "verify@example.com",
            ["person@example.com"],
            fail_silently=False,
        )

        self.assertEqual(sent, 1)
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["sender"], {"email": "verify@example.com"})
        self.assertEqual(payload["to"], [{"email": "person@example.com"}])
        self.assertEqual(payload["textContent"], "Plain body only")
        self.assertNotIn("htmlContent", payload)

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(201, {"messageId": "<msg_full@relay.brevo.com>"}),
    )
    def test_sends_cc_bcc_reply_to_headers_and_attachments(self, mock_post):
        message = EmailMultiAlternatives(
            subject="Full test",
            body="Body text",
            from_email="Nexaris <verify@example.com>",
            to=["to@example.com"],
            cc=["cc@example.com"],
            bcc=["bcc@example.com"],
            reply_to=["Support <support@example.com>"],
            headers={"X-Custom-Header": "value"},
        )
        message.attach("note.txt", "hello world", "text/plain")

        sent = message.send(fail_silently=False)

        self.assertEqual(sent, 1)
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["cc"], [{"email": "cc@example.com"}])
        self.assertEqual(payload["bcc"], [{"email": "bcc@example.com"}])
        self.assertEqual(payload["replyTo"], {"email": "support@example.com", "name": "Support"})
        self.assertEqual(payload["headers"], {"X-Custom-Header": "value"})
        self.assertEqual(
            payload["attachment"],
            [{
                "name": "note.txt",
                "content": base64.b64encode(b"hello world").decode("ascii"),
            }],
        )

    @override_settings(BREVO_API_KEY="")
    @patch("accounts.email_backends.requests.post")
    def test_missing_api_key_raises_or_fails_silently(self, mock_post):
        with self.assertRaises(ImproperlyConfigured):
            send_mail("Subject", "Body", None, ["person@example.com"], fail_silently=False)

        with self.assertLogs("accounts.email_backends", level="ERROR"):
            sent = send_mail("Subject", "Body", None, ["person@example.com"], fail_silently=True)

        self.assertEqual(sent, 0)
        mock_post.assert_not_called()

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(
            401,
            {"code": "unauthorized", "message": "Key xkeysib-test-secret-value not found"},
        ),
    )
    def test_invalid_api_key_is_reported_without_logging_secret(self, mock_post):
        with self.assertLogs("accounts.email_backends", level="ERROR") as logs:
            with self.assertRaises(BrevoDeliveryError) as raised:
                send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.code, 401)
        self.assertEqual(raised.exception.error_type, "unauthorized")
        output = "\n".join(logs.output)
        self.assertNotIn("xkeysib-test-secret-value", output)
        self.assertIn("unauthorized", output)

    @patch("accounts.email_backends.requests.post")
    def test_invalid_recipient_is_rejected_before_api_call(self, mock_post):
        with self.assertRaises(BrevoDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["bad address"])

        self.assertEqual(raised.exception.error_type, "invalid_address")
        mock_post.assert_not_called()

    @patch("accounts.email_backends.requests.post")
    def test_invalid_sender_is_rejected_before_api_call(self, mock_post):
        with self.assertRaises(BrevoDeliveryError) as raised:
            send_mail("Subject", "Body", "bad sender", ["person@example.com"])

        self.assertEqual(raised.exception.error_type, "invalid_address")
        mock_post.assert_not_called()

    @patch(
        "accounts.email_backends.requests.post",
        side_effect=requests.Timeout("timed out with xkeysib-test-secret-value"),
    )
    def test_api_timeout_is_reported_without_request_secrets(self, mock_post):
        with self.assertLogs("accounts.email_backends", level="ERROR") as logs:
            with self.assertRaises(BrevoDeliveryError) as raised:
                send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.error_type, "Timeout")
        self.assertNotIn("xkeysib-test-secret-value", "\n".join(logs.output))

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(
            429,
            {"code": "too_many_requests", "message": "Too many requests"},
        ),
    )
    def test_rate_limit_is_reported_with_api_status(self, mock_post):
        with self.assertRaises(BrevoDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.code, 429)
        self.assertEqual(raised.exception.error_type, "too_many_requests")

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(
            400,
            {"code": "invalid_parameter", "message": "Sender is not valid"},
        ),
    )
    def test_api_delivery_failure_is_not_counted_as_sent(self, mock_post):
        with self.assertRaises(BrevoDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.code, 400)
        self.assertEqual(raised.exception.error_type, "invalid_parameter")

    @patch("accounts.email_backends.requests.post", return_value=_mock_response(201, {}))
    def test_missing_message_id_raises_delivery_error(self, mock_post):
        with self.assertRaises(BrevoDeliveryError) as raised:
            send_mail("Subject", "Body", None, ["person@example.com"])

        self.assertEqual(raised.exception.error_type, "invalid_response")

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(201, {"messageId": "<verify_456@relay.brevo.com>"}),
    )
    def test_registration_verification_link_round_trip_and_resend(self, mock_post):
        client = Client()
        response = client.post(reverse("register"), {
            "first_name": "Test",
            "last_name": "User",
            "username": "brevouser",
            "email": "brevouser@example.com",
            "password1": "SecurePassword123!",
            "password2": "SecurePassword123!",
        })
        self.assertRedirects(response, reverse("email_verification_sent"))

        user = User.objects.get(username="brevouser")
        self.assertFalse(user.is_active)
        self.assertFalse(user.profile.email_verified)
        self.assertEqual(mock_post.call_count, 1)

        login_response = client.post(
            reverse("login"),
            {"username": "brevouser", "password": "SecurePassword123!"},
        )
        self.assertFalse(login_response.wsgi_request.user.is_authenticated)

        payload = mock_post.call_args.kwargs["json"]
        self.assertIn("https://jobs.example.com/accounts/verify-email/", payload["htmlContent"])
        self.assertIn("Verify Email Address", payload["htmlContent"])
        self.assertNotIn("textContent", payload)

        match = re.search(
            r'href="(https://jobs\.example\.com/accounts/verify-email/[^"]+)"',
            payload["htmlContent"],
        )
        self.assertIsNotNone(match)
        verification_path = urlsplit(match.group(1)).path

        client.post(reverse("resend_verification_email"), {"email": user.email})
        self.assertEqual(mock_post.call_count, 2)

        verified_response = client.get(verification_path)
        self.assertRedirects(verified_response, reverse("dashboard"))
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.profile.email_verified)

    @patch(
        "accounts.email_backends.requests.post",
        return_value=_mock_response(201, {"messageId": "<pwreset_1@relay.brevo.com>"}),
    )
    def test_password_reset_flow_uses_brevo_backend(self, mock_post):
        user = User.objects.create_user(
            username="passwordreset",
            email="passwordreset@example.com",
            password="SecurePassword123!",
        )
        client = Client()
        response = client.post(reverse("password_reset"), {"email": user.email})

        self.assertRedirects(response, reverse("password_reset_done"))
        mock_post.assert_called_once()
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["to"], [{"email": user.email}])
        self.assertIn("/accounts/reset/", payload["textContent"])
        self.assertNotIn("htmlContent", payload)
