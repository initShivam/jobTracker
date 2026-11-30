import logging
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .tokens import email_verification_token_generator

logger = logging.getLogger(__name__)


def send_verification_email(request, user):
    """
    Send an email verification link to the given user.
    """
    token = email_verification_token_generator.make_token(user)
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    verification_path = reverse("verify_email", kwargs={"uidb64": uidb64, "token": token})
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

    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "webmaster@localhost")

    try:
        send_mail(
            subject=subject,
            message=text_message,
            from_email=from_email,
            recipient_list=[user.email],
            html_message=html_message,
            fail_silently=False,
        )
        return True
    except Exception as exc:
        logger.exception("Failed to send verification email to %s: %s", user.email, exc)
        return False
