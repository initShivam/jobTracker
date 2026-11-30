from django.conf import settings
from django.core.checks import Warning, register


@register()
def email_delivery_configuration_check(app_configs, **kwargs):
    """Warn when verification email delivery cannot authenticate or use its sender."""
    if not str(getattr(settings, "EMAIL_BACKEND", "")).endswith("smtp.EmailBackend"):
        return []

    problems = []
    if not getattr(settings, "EMAIL_HOST_USER", "") or not getattr(settings, "EMAIL_HOST_PASSWORD", ""):
        problems.append(
            Warning(
                "SMTP email delivery is enabled without both EMAIL_HOST_USER and EMAIL_HOST_PASSWORD.",
                hint="Set the SMTP account and provider-issued app password in the deployment environment.",
                id="accounts.W001",
            )
        )

    smtp_user = (getattr(settings, "EMAIL_HOST_USER", "") or "").strip().casefold()
    sender = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip().casefold()
    if smtp_user and sender and smtp_user != sender:
        problems.append(
            Warning(
                "DEFAULT_FROM_EMAIL differs from EMAIL_HOST_USER; the SMTP provider may reject the sender.",
                hint="For Gmail SMTP, use the authenticated Gmail address as DEFAULT_FROM_EMAIL.",
                id="accounts.W002",
            )
        )
    return problems
