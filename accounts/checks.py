from email.utils import parseaddr

from django.conf import settings
from django.core.checks import Warning, register
from django.core.validators import validate_email
from django.core.exceptions import ValidationError


@register()
def resend_email_configuration_check(app_configs, **kwargs):
    """Warn if the HTTPS email backend lacks its required runtime settings."""
    if getattr(settings, "EMAIL_BACKEND", "") != "accounts.email_backends.ResendEmailBackend":
        return []

    problems = []
    if not getattr(settings, "RESEND_API_KEY", ""):
        problems.append(Warning(
            "Resend email delivery is enabled without RESEND_API_KEY.",
            hint="Set RESEND_API_KEY in the Render web service environment.",
            id="accounts.W001",
        ))

    from_address = parseaddr(getattr(settings, "DEFAULT_FROM_EMAIL", ""))[1]
    try:
        if not from_address:
            raise ValidationError("Missing sender")
        validate_email(from_address)
    except ValidationError:
        problems.append(Warning(
            "DEFAULT_FROM_EMAIL is missing or invalid for Resend.",
            hint="Set it to a sender address on a domain verified in Resend.",
            id="accounts.W002",
        ))

    if not getattr(settings, "PUBLIC_BASE_URL", "") and not settings.DEBUG:
        problems.append(Warning(
            "PUBLIC_BASE_URL is not configured; email links may use the request host.",
            hint="Set PUBLIC_BASE_URL to the deployed HTTPS origin in Render.",
            id="accounts.W003",
        ))
    return problems
