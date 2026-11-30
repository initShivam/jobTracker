import smtplib
import socket
from email.utils import parseaddr

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import get_connection, send_mail
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.utils.module_loading import import_string

from accounts.emails import _safe_smtp_detail


class Command(BaseCommand):
    help = "Send a real SMTP diagnostic message to a recipient you control."

    def add_arguments(self, parser):
        parser.add_argument("--recipient", required=True, help="Email address that should receive the test message.")

    def handle(self, *args, **options):
        recipient = options["recipient"].strip()
        try:
            validate_email(recipient)
        except ValidationError:
            raise CommandError("Invalid recipient email address; no SMTP connection was opened.") from None

        backend_name = settings.EMAIL_BACKEND
        if not backend_name.endswith("smtp.EmailBackend"):
            raise CommandError(
                f"EMAIL_BACKEND is {backend_name!r}; configure django.core.mail.backends.smtp.EmailBackend for this SMTP diagnostic."
            )
        missing = [
            name for name in ("EMAIL_HOST", "EMAIL_PORT", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD", "DEFAULT_FROM_EMAIL")
            if not getattr(settings, name, None)
        ]
        if missing:
            raise CommandError("Missing required email settings: " + ", ".join(missing))

        from_email = settings.DEFAULT_FROM_EMAIL
        sender = parseaddr(from_email)[1]
        try:
            validate_email(sender)
        except ValidationError:
            raise CommandError("DEFAULT_FROM_EMAIL is not a valid sender address; no SMTP connection was opened.") from None

        if settings.EMAIL_HOST.casefold() == "smtp.gmail.com":
            if settings.EMAIL_PORT != 587 or not settings.EMAIL_USE_TLS:
                raise CommandError("Gmail SMTP must use EMAIL_PORT=587 and EMAIL_USE_TLS=True.")
            if (settings.EMAIL_HOST_USER or "").casefold() != sender.casefold():
                raise CommandError("For Gmail SMTP, DEFAULT_FROM_EMAIL must match EMAIL_HOST_USER.")

        try:
            backend_class = import_string(backend_name)
            connection = get_connection(fail_silently=False)
        except Exception as exc:
            raise CommandError(f"Could not load the configured SMTP backend ({type(exc).__name__}).") from None
        if not isinstance(connection, backend_class):
            raise CommandError("Configured email backend instance does not match EMAIL_BACKEND.")

        self.stdout.write(f"SMTP endpoint: {settings.EMAIL_HOST}:{settings.EMAIL_PORT}")
        self.stdout.write(f"Backend: {backend_name}")
        smtp = None
        responses = {}
        try:
            opened = connection.open()
            smtp = getattr(connection, "connection", None)
            if not opened or smtp is None:
                raise smtplib.SMTPConnectError(0, b"SMTP backend did not open a connection")
            self.stdout.write(self.style.SUCCESS("PASS: SMTP connection and authentication"))

            for method_name, result_name in (("mail", "sender"), ("rcpt", "recipient"), ("data", "message")):
                original = getattr(smtp, method_name)

                def capture(*method_args, _original=original, _result=result_name, **method_kwargs):
                    response = _original(*method_args, **method_kwargs)
                    responses[_result] = response
                    return response

                setattr(smtp, method_name, capture)

            sent_count = send_mail(
                subject="Job Tracker email delivery diagnostic",
                message=(
                    "This diagnostic message verifies SMTP sender acceptance, recipient acceptance, "
                    "message acceptance, and Django send_mail delivery. No account or verification token is included."
                ),
                from_email=from_email,
                recipient_list=[recipient],
                fail_silently=False,
                connection=connection,
            )

            self._report_smtp_response("sender", responses.get("sender"))
            self._report_smtp_response("recipient", responses.get("recipient"))
            self._report_smtp_response("message", responses.get("message"))
            self.stdout.write(f"Django send_mail() returned: {sent_count}")
            if sent_count != 1:
                raise CommandError("SMTP did not accept exactly one diagnostic message.")
            self.stdout.write(self.style.SUCCESS("PASS: SMTP accepted the message for delivery."))
            self.stdout.write("This confirms provider acceptance, not inbox placement; check the recipient inbox and spam folder.")
        except CommandError:
            raise
        except Exception as exc:
            for stage, response in responses.items():
                self._report_smtp_response(stage, response)
            self._report_failure(exc)
            raise CommandError("Email delivery diagnostic failed; see the stage and SMTP response above.") from None
        finally:
            try:
                connection.close()
            except Exception:
                pass

    def _report_smtp_response(self, stage, response):
        if not response:
            self.stdout.write(f"SMTP {stage} response: unavailable")
            return
        code, detail = response
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        safe = str(detail)
        for secret in (settings.EMAIL_HOST_PASSWORD, settings.EMAIL_HOST_USER):
            if secret:
                safe = safe.replace(secret, "[redacted]")
        self.stdout.write(f"SMTP {stage} response: {code} {' '.join(safe.split())[:300]}")

    def _report_failure(self, exc):
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            stage = "SMTP authentication"
        elif isinstance(exc, smtplib.SMTPRecipientsRefused):
            stage = "recipient acceptance"
        elif isinstance(exc, smtplib.SMTPSenderRefused):
            stage = "sender acceptance"
        elif isinstance(exc, smtplib.SMTPConnectError):
            stage = "SMTP connection"
        elif isinstance(exc, smtplib.SMTPServerDisconnected):
            stage = "SMTP connection/server disconnect"
        elif isinstance(exc, smtplib.SMTPDataError):
            stage = "message acceptance"
        elif isinstance(exc, (TimeoutError, socket.timeout)):
            stage = "SMTP connection timeout"
        elif isinstance(exc, OSError):
            stage = "SMTP network connection"
        else:
            stage = "email delivery"
        self.stderr.write(self.style.ERROR(f"FAIL: {stage} ({type(exc).__name__})"))
        code = getattr(exc, "smtp_code", None)
        if code is not None:
            self.stderr.write(f"SMTP code: {code}")
        detail = _safe_smtp_detail(exc)
        if detail:
            self.stderr.write(f"SMTP detail: {detail}")
