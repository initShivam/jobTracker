from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """
    Generate tokens for email verification.
    Hash includes pk, is_active, email, and timestamp.
    When user.is_active becomes True, any previous token automatically invalidates.
    """
    def _make_hash_value(self, user, timestamp):
        email_field = user.get_email_field_name()
        email = getattr(user, email_field, "") or ""
        email_verified = False
        if user.pk is not None:
            from .models import Profile

            email_verified = bool(
                Profile.objects.filter(user_id=user.pk)
                .values_list("email_verified", flat=True)
                .first()
            )
        return f"{user.pk}{user.is_active}{email_verified}{timestamp}{email}"


email_verification_token_generator = EmailVerificationTokenGenerator()
