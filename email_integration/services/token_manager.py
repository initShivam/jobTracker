import base64
import hashlib
import logging
from datetime import timedelta
import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class TokenError(Exception):
    """Base token management exception."""
    pass


class TokenRevokedError(TokenError):
    """Raised when refresh token is invalid, revoked, or expired."""
    pass


def get_encryption_key() -> bytes:
    """Return a 32-byte urlsafe base64-encoded key for Fernet.

    Derives from EMAIL_TOKEN_ENCRYPTION_KEY or SECRET_KEY deterministically.
    """
    configured_key = getattr(settings, "EMAIL_TOKEN_ENCRYPTION_KEY", None)
    if configured_key:
        if isinstance(configured_key, str):
            configured_key = configured_key.encode("utf-8")
        # Ensure it's valid 32-byte base64 Fernet key or derive from it
        try:
            Fernet(configured_key)
            return configured_key
        except Exception:
            derived_32 = hashlib.sha256(configured_key + b"::email_token_salt").digest()
            return base64.urlsafe_b64encode(derived_32)

    # Derive deterministically using SHA-256 from SECRET_KEY
    secret_key = getattr(settings, "SECRET_KEY", None)
    if not secret_key:
        raise TokenError("SECRET_KEY is not configured; cannot derive token encryption key.")
    secret = (secret_key + "::email_token_salt").encode("utf-8")
    derived_32 = hashlib.sha256(secret).digest()
    return base64.urlsafe_b64encode(derived_32)


def encrypt_token(plain_token: str) -> str:
    """Encrypt a sensitive token string at rest."""
    if not plain_token:
        return ""
    fernet = Fernet(get_encryption_key())
    return fernet.encrypt(plain_token.encode("utf-8")).decode("utf-8")


def decrypt_token(encrypted_token: str) -> str:
    """Decrypt an encrypted token string.

    Raises TokenError if decryption fails.
    """
    if not encrypted_token:
        return ""
    fernet = Fernet(get_encryption_key())
    try:
        return fernet.decrypt(encrypted_token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, Exception) as exc:
        logger.error("Failed to decrypt stored token: %s", exc)
        raise TokenError("Could not decrypt OAuth token.") from exc


class TokenManager:
    """Handles OAuth token lifecycle, encryption, refresh, and revocation."""

    @staticmethod
    def get_valid_access_token(email_account) -> str:
        """Return a valid access token for the given EmailAccount, refreshing if needed.

        Raises TokenRevokedError if the refresh token is revoked or invalid.
        Raises TokenError on network or provider error.
        """
        # If we have an in-memory/cached valid token, return it
        cached_token = getattr(email_account, "_transient_access_token", None)
        cached_expiry = getattr(email_account, "_transient_access_token_expiry", None)
        now = timezone.now()

        if cached_token and cached_expiry and cached_expiry > (now + timedelta(seconds=60)):
            return cached_token

        # Refresh using the stored encrypted refresh token
        try:
            refresh_token = decrypt_token(email_account.encrypted_refresh_token)
        except TokenError as exc:
            logger.warning(
                "Could not decrypt stored OAuth refresh token for account %s (%s). Deactivating connection: %s",
                email_account.pk,
                email_account.email_address,
                exc,
            )
            email_account.is_active = False
            email_account.last_sync_status = "failed"
            email_account.last_sync_error = "OAuth credentials could not be decrypted. Please reconnect your Gmail account."
            email_account.save(update_fields=["is_active", "last_sync_status", "last_sync_error"])
            raise TokenRevokedError(email_account.last_sync_error) from exc

        if not refresh_token:
            email_account.is_active = False
            email_account.last_sync_error = "No refresh token available. Please reconnect Gmail."
            email_account.save(update_fields=["is_active", "last_sync_error"])
            raise TokenRevokedError("No refresh token stored.")

        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        client_secret = getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")

        if not client_id or not client_secret:
            raise TokenError("Google OAuth client ID and secret are not configured.")

        data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }

        try:
            resp = requests.post(GOOGLE_TOKEN_URL, data=data, timeout=15)
        except requests.RequestException as exc:
            logger.warning("Network failure during token refresh for account %s: %s", email_account.pk, exc)
            raise TokenError(f"Network error refreshing token: {exc}") from exc

        if resp.status_code == 200:
            token_data = resp.json()
            new_access_token = token_data.get("access_token")
            expires_in = token_data.get("expires_in", 3600)
            email_account._transient_access_token = new_access_token
            email_account._transient_access_token_expiry = now + timedelta(seconds=expires_in)
            return new_access_token

        # Check for revoked or invalid refresh token
        error_payload = {}
        try:
            error_payload = resp.json()
        except Exception:
            pass

        error_code = error_payload.get("error", "")
        error_desc = error_payload.get("error_description", resp.text[:200])

        if error_code in ("invalid_grant", "unauthorized_client") or resp.status_code in (400, 401):
            logger.warning(
                "Refresh token revoked or invalid for account %s (%s): %s",
                email_account.pk,
                email_account.email_address,
                error_desc,
            )
            email_account.is_active = False
            email_account.last_sync_error = "Gmail access was revoked or expired. Please reconnect your account."
            email_account.save(update_fields=["is_active", "last_sync_error"])
            raise TokenRevokedError("Refresh token is invalid or revoked. Account has been deactivated.")

        logger.error("Token refresh returned status %s: %s", resp.status_code, error_desc)
        raise TokenError(f"Token refresh failed: {error_code or resp.status_code}")

    @staticmethod
    def revoke_account(email_account) -> bool:
        """Revoke token with Google and mark account inactive."""
        try:
            refresh_token = decrypt_token(email_account.encrypted_refresh_token)
            if refresh_token:
                requests.post(GOOGLE_REVOKE_URL, params={"token": refresh_token}, timeout=10)
        except (TokenError, Exception) as exc:
            logger.warning("Revoke call to Google encountered error for account %s: %s", email_account.pk, exc)

        email_account.is_active = False
        email_account.encrypted_refresh_token = ""
        email_account.last_sync_error = "Account disconnected by user."
        email_account.save(update_fields=["is_active", "encrypted_refresh_token", "last_sync_error"])
        return True
