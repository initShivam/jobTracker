import logging
from email.utils import parseaddr
from urllib.parse import urljoin, urlsplit
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .tokens import email_verification_token_generator
from .email_backends import ResendDeliveryError

logger = logging.getLogger(__name__)


def send_verification_email(request, user):
    """
    Send an email verification link to the given user.
    """
    token = email_verification_token_generator.make_token(user)
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    verification_path = reverse("verify_email", kwargs={"uidb64": uidb64, "token": token})
    public_base_url = getattr(settings, "PUBLIC_BASE_URL", "")
    if public_base_url:
        parsed_base = urlsplit(public_base_url)
        if parsed_base.scheme in {"https", "http"} and parsed_base.netloc:
            verification_url = urljoin(f"{public_base_url.rstrip('/')}/", verification_path.lstrip("/"))
        else:
            logger.error("PUBLIC_BASE_URL is invalid; using the current request host for verification links")
            verification_url = request.build_absolute_uri(verification_path) if request else verification_path
    else:
        verification_url = request.build_absolute_uri(verification_path) if request else verification_path

    subject = "Verify your email for Nexaris"
    context = {
        "user": user,
        "verification_url": verification_url,
    }

    html_message = render_to_string("accounts/email_verification_message.html", context)
    text_message = (
        f"Hi {user.first_name or user.username},\n\n"
        f"Thank you for registering on Nexaris! Please verify your email by clicking the link below:\n\n"
        f"{verification_url}\n\n"
        f"If you did not register for a Nexaris account, please ignore this email.\n\n"
        f"Best regards,\n"
        f"The Nexaris Team"
    )

    from_email = settings.DEFAULT_FROM_EMAIL

    try:
        validate_email(user.email)
    except ValidationError:
        logger.error("Verification email rejected before Resend: user_id=%s reason=invalid_recipient", user.pk)
        return False
    try:
        sender_address = parseaddr(from_email)[1]
        if not sender_address:
            raise ValidationError("Sender address is missing.")
        validate_email(sender_address)
    except ValidationError:
        logger.error("Verification email rejected before Resend: user_id=%s reason=invalid_sender", user.pk)
        return False

    try:
        sent_count = send_mail(
            subject=subject,
            message=text_message,
            from_email=from_email,
            recipient_list=[user.email],
            html_message=html_message,
            fail_silently=False,
        )
        if sent_count != 1:
            logger.error("Verification email backend accepted %s messages for user id %s", sent_count, user.pk)
            return False
        return True
    except ResendDeliveryError as exc:
        logger.error(
            "Verification email failed: user_id=%s provider=resend status=%s type=%s",
            user.pk,
            exc.code,
            exc.error_type,
        )
        return False
    except Exception as exc:
        logger.error(
            "Verification email failed: user_id=%s provider=resend exception=%s",
            user.pk,
            type(exc).__name__,
        )
        return False
