"""Django email backend backed by the Resend HTTPS API."""

import base64
import logging
from email.utils import parseaddr

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend
from django.core.validators import validate_email
from django.core.exceptions import ValidationError

import resend
from resend.exceptions import ResendError

logger = logging.getLogger(__name__)


class ResendDeliveryError(Exception):
    """Safe error raised when Resend rejects or cannot accept an email."""

    def __init__(self, message, *, code=None, error_type=None):
        super().__init__(message)
        self.code = code
        self.error_type = error_type


class ResendEmailBackend(BaseEmailBackend):
    """Send Django EmailMessage objects through Resend using HTTPS (port 443)."""

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self.api_key = getattr(settings, "RESEND_API_KEY", "")

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not self.api_key:
            error = ImproperlyConfigured("RESEND_API_KEY is not configured.")
            if self.fail_silently:
                logger.error("Resend email delivery unavailable: RESEND_API_KEY is not configured")
                return 0
            raise error

        sent = 0
        for message in email_messages:
            try:
                self._send(message)
            except Exception:
                if self.fail_silently:
                    continue
                raise
            sent += 1
        return sent

    def _send(self, message):
        sender = message.from_email or settings.DEFAULT_FROM_EMAIL
        sender_address = parseaddr(sender)[1]
        recipients = list(message.to or [])
        cc = list(message.cc or [])
        bcc = list(message.bcc or [])
        if not recipients:
            raise ResendDeliveryError("Email has no recipient.", error_type="invalid_recipient")

        try:
            validate_email(sender_address)
            for recipient in recipients + cc + bcc:
                validate_email(recipient)
        except ValidationError as exc:
            raise ResendDeliveryError(
                "Email sender or recipient address is invalid.", error_type="invalid_address"
            ) from exc

        payload = {
            "from": sender,
            "to": recipients,
            "subject": message.subject or "",
        }
        if cc:
            payload["cc"] = cc
        if bcc:
            payload["bcc"] = bcc
        if getattr(message, "reply_to", None):
            payload["reply_to"] = message.reply_to

        html_body = None
        if getattr(message, "content_subtype", "plain") == "html":
            html_body = message.body
        else:
            payload["text"] = message.body or ""
        for alternative, mimetype in getattr(message, "alternatives", []):
            if mimetype == "text/html":
                html_body = alternative
        if html_body is not None:
            payload["html"] = html_body

        if message.extra_headers:
            payload["headers"] = {
                str(name): str(value) for name, value in message.extra_headers.items()
            }

        attachments = self._serialize_attachments(message)
        if attachments:
            payload["attachments"] = attachments

        # This project uses one process-wide Resend account/key.
        try:
            resend.api_key = self.api_key
            response = resend.Emails.send(payload)
        except ResendError as exc:
            code = getattr(exc, "code", None)
            error_type = getattr(exc, "error_type", None)
            safe_detail = str(getattr(exc, "message", exc))
            safe_detail = safe_detail.replace(self.api_key, "[redacted]")
            logger.error(
                "Resend rejected email: status=%s type=%s detail=%s",
                code,
                error_type,
                " ".join(safe_detail.split())[:400],
            )
            raise ResendDeliveryError(
                "Resend API rejected the email.", code=code, error_type=error_type
            ) from exc
        except Exception as exc:
            # SDK transport errors can include request objects; only log the
            # exception type, never its repr or request headers.
            logger.error("Resend HTTPS request failed: exception=%s", type(exc).__name__)
            raise ResendDeliveryError(
                "Resend HTTPS request failed.", error_type=type(exc).__name__
            ) from exc

        email_id = response.get("id") if isinstance(response, dict) else getattr(response, "id", None)
        if not email_id:
            logger.error("Resend API returned success without an email id")
            raise ResendDeliveryError("Resend returned no email id.", error_type="invalid_response")
        logger.info("Resend accepted email: id=%s", email_id)

    @staticmethod
    def _serialize_attachments(message):
        result = []
        for attachment in getattr(message, "attachments", []):
            if isinstance(attachment, tuple):
                filename, content, mimetype = (list(attachment) + [None, None, None])[:3]
                if isinstance(content, str):
                    content = content.encode("utf-8")
                item = {
                    "filename": filename or "attachment",
                    "content": base64.b64encode(content or b"").decode("ascii"),
                }
                if mimetype:
                    item["content_type"] = mimetype
                result.append(item)
            else:
                filename = attachment.get_filename()
                content = attachment.get_payload(decode=True) or b""
                result.append({
                    "filename": filename or "attachment",
                    "content": base64.b64encode(content).decode("ascii"),
                    "content_type": attachment.get_content_type(),
                })
        return result
