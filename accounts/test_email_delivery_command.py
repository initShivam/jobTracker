import io
import smtplib
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.core.mail.backends.smtp import EmailBackend
from django.test import SimpleTestCase, override_settings


class FakeSMTP:
    def mail(self, sender):
        return 250, b"2.1.0 sender accepted"

    def rcpt(self, recipient):
        return 250, b"2.1.5 recipient accepted"

    def data(self, message):
        return 250, b"2.0.0 queued as diagnostic-id"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
    EMAIL_HOST="smtp.example.com",
    EMAIL_PORT=587,
    EMAIL_USE_TLS=True,
    EMAIL_HOST_USER="sender@example.com",
    EMAIL_HOST_PASSWORD="test-secret-must-not-appear",
    DEFAULT_FROM_EMAIL="sender@example.com",
)
class EmailDeliveryCommandTests(SimpleTestCase):
    @patch("accounts.management.commands.test_email_delivery.send_mail")
    @patch("accounts.management.commands.test_email_delivery.get_connection")
    def test_reports_auth_sender_recipient_data_and_django_acceptance(self, get_conn, send):
        backend = EmailBackend()
        backend.connection = FakeSMTP()
        backend.open = lambda: True
        backend.close = lambda: None
        get_conn.return_value = backend

        def successful_send(**kwargs):
            smtp = kwargs["connection"].connection
            smtp.mail("sender@example.com")
            smtp.rcpt("recipient@example.com")
            smtp.data(b"diagnostic message")
            return 1

        send.side_effect = successful_send
        output = io.StringIO()

        call_command("test_email_delivery", recipient="recipient@example.com", stdout=output)

        self.assertIn("PASS: SMTP connection and authentication", output.getvalue())
        self.assertIn("SMTP sender response: 250", output.getvalue())
        self.assertIn("SMTP recipient response: 250", output.getvalue())
        self.assertIn("SMTP message response: 250", output.getvalue())
        self.assertIn("Django send_mail() returned: 1", output.getvalue())
        self.assertNotIn("test-secret-must-not-appear", output.getvalue())

    @patch("accounts.management.commands.test_email_delivery.get_connection")
    def test_rejects_invalid_recipient_before_opening_smtp(self, get_conn):
        with self.assertRaises(CommandError):
            call_command("test_email_delivery", recipient="not-an-email")
        get_conn.assert_not_called()

    @patch("accounts.management.commands.test_email_delivery.get_connection")
    def test_reports_render_style_smtp_timeout_without_credentials(self, get_conn):
        backend = EmailBackend()
        backend.open = lambda: (_ for _ in ()).throw(TimeoutError("connection timed out"))
        get_conn.return_value = backend
        stderr = io.StringIO()

        with self.assertRaises(CommandError):
            call_command("test_email_delivery", recipient="recipient@example.com", stderr=stderr)

        self.assertIn("SMTP connection timeout", stderr.getvalue())
        self.assertNotIn("test-secret-must-not-appear", stderr.getvalue())

    @patch("accounts.management.commands.test_email_delivery.send_mail", return_value=0)
    @patch("accounts.management.commands.test_email_delivery.get_connection")
    def test_zero_send_count_is_failure(self, get_conn, send):
        backend = EmailBackend()
        backend.connection = FakeSMTP()
        backend.open = lambda: True
        backend.close = lambda: None
        get_conn.return_value = backend
        output = io.StringIO()

        with self.assertRaises(CommandError):
            call_command("test_email_delivery", recipient="recipient@example.com", stdout=output)

        self.assertIn("Django send_mail() returned: 0", output.getvalue())
