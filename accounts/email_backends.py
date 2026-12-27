"""Django email backend backed by the Brevo Transactional Email HTTPS API."""

import base64
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail.backends.base import BaseEmailBackend
from django.core.validators import validate_email

logger = logging.getLogger(__name__)

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
DEFAULT_BREVO_TIMEOUT_SECONDS = 15


class BrevoDeliveryError(Exception):
    """Safe error raised when Brevo rejects or cannot accept an email."""

    def __init__(self, message, *, code=None, error_type=None):
        super().__init__(message)
        self.code = code
        self.error_type = error_type


class BrevoEmailBackend(BaseEmailBackend):
    """Send Django EmailMessage objects through Brevo using HTTPS (port 443)."""

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self.api_key = (getattr(settings, "BREVO_API_KEY", "") or "").strip()
        self.timeout = float(
            getattr(settings, "BREVO_TIMEOUT_SECONDS", DEFAULT_BREVO_TIMEOUT_SECONDS)
        )

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not self.api_key:
            error = ImproperlyConfigured("BREVO_API_KEY is not configured.")
            if self.fail_silently:
                logger.error("Brevo email delivery unavailable: BREVO_API_KEY is not configured")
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
        sender_raw = message.from_email or getattr(settings, "DEFAULT_FROM_EMAIL", "")
        sender = self._parse_address(sender_raw)
        if sender is None:
            raise BrevoDeliveryError(
                "Email sender or recipient address is invalid.", error_type="invalid_address"
            )

        recipients = self._serialize_recipients(list(message.to or []))
        cc = self._serialize_recipients(list(message.cc or []))
        bcc = self._serialize_recipients(list(message.bcc or []))
        if not recipients:
            raise BrevoDeliveryError("Email has no recipient.", error_type="invalid_recipient")

        payload = {
            "sender": sender,
            "to": recipients,
            "subject": message.subject or "",
        }
        if cc:
            payload["cc"] = cc
        if bcc:
            payload["bcc"] = bcc
        if getattr(message, "reply_to", None):
            reply_to = self._parse_address(message.reply_to[0])
            if reply_to is None:
                raise BrevoDeliveryError(
                    "Email sender or recipient address is invalid.",
                    error_type="invalid_address",
                )
            payload["replyTo"] = reply_to

        html_body = None
        if getattr(message, "content_subtype", "plain") == "html":
            html_body = message.body
        for alternative, mimetype in getattr(message, "alternatives", []):
            if mimetype == "text/html":
                html_body = alternative

        # Brevo accepts one body type per request: htmlContent or textContent.
        if html_body:
            payload["htmlContent"] = html_body
        else:
            payload["textContent"] = message.body or ""

        if message.extra_headers:
            payload["headers"] = {
                str(name): str(value) for name, value in message.extra_headers.items()
            }

        attachments = self._serialize_attachments(message)
        if attachments:
            payload["attachment"] = attachments

        headers = {
            "api-key": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        try:
            response = requests.post(
                BREVO_API_URL,
                json=payload,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            # Never log exception repr or request objects because headers hold the API key.
            logger.error("Brevo HTTPS request failed: exception=%s", type(exc).__name__)
            raise BrevoDeliveryError(
                "Brevo HTTPS request failed.", error_type=type(exc).__name__
            ) from exc

        if not (200 <= response.status_code < 300):
            error_code, detail = self._extract_error_details(response)
            safe_detail = detail.replace(self.api_key, "[redacted]")
            logger.error(
                "Brevo rejected email: status=%s code=%s detail=%s",
                response.status_code,
                error_code,
                " ".join(safe_detail.split())[:400],
            )
            raise BrevoDeliveryError(
                "Brevo API rejected the email.",
                code=response.status_code,
                error_type=error_code or "api_error",
            )

        try:
            body = response.json()
        except ValueError as exc:
            logger.error("Brevo API returned non-JSON success response")
            raise BrevoDeliveryError(
                "Brevo returned an invalid response.",
                code=response.status_code,
                error_type="invalid_response",
            ) from exc

        message_id = body.get("messageId") if isinstance(body, dict) else None
        if not message_id:
            logger.error("Brevo API returned success without a messageId")
            raise BrevoDeliveryError(
                "Brevo returned no messageId.",
                code=response.status_code,
                error_type="invalid_response",
            )
        logger.info("Brevo accepted email: message_id=%s", message_id)

    @staticmethod
    def _parse_address(raw_address):
        name, email_address = parseaddr(raw_address or "")
        if not email_address:
            return None
        try:
            validate_email(email_address)
        except ValidationError:
            return None
        entry = {"email": email_address}
        cleaned_name = name.strip()
        if cleaned_name:
            entry["name"] = cleaned_name
        return entry

    @classmethod
    def _serialize_recipients(cls, addresses):
        result = []
        for raw_address in addresses:
            parsed = cls._parse_address(raw_address)
            if parsed is None:
                raise BrevoDeliveryError(
                    "Email sender or recipient address is invalid.",
                    error_type="invalid_address",
                )
            result.append(parsed)
        return result

    @staticmethod
    def _extract_error_details(response):
        try:
            data = response.json()
        except ValueError:
            return "", getattr(response, "text", "") or ""
        if isinstance(data, dict):
            return str(data.get("code") or ""), str(data.get("message") or "")
        return "", str(data)

    @staticmethod
    def _serialize_attachments(message):
        result = []
        for attachment in getattr(message, "attachments", []):
            if isinstance(attachment, tuple):
                filename, content, _mimetype = (list(attachment) + [None, None, None])[:3]
                if isinstance(content, str):
                    content = content.encode("utf-8")
                result.append({
                    "name": filename or "attachment",
                    "content": base64.b64encode(content or b"").decode("ascii"),
                })
            else:
                filename = attachment.get_filename()
                content = attachment.get_payload(decode=True) or b""
                result.append({
                    "name": filename or "attachment",
                    "content": base64.b64encode(content).decode("ascii"),
                })
        return result
