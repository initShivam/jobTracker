import logging
from celery import shared_task
from django.conf import settings
from .models import EmailAccount
from .services.email_sync import EmailSyncService

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=300)
def sync_connected_email_accounts_task(self):
    """Background task to periodically sync active connected Gmail accounts."""
    active_accounts = EmailAccount.objects.filter(is_active=True, provider="gmail")
    logger.info("Starting background email sync for %s active accounts", active_accounts.count())

    results = []
    lookback_days = int(getattr(settings, "GMAIL_INITIAL_LOOKBACK_DAYS", 30))

    for account in active_accounts:
        try:
            res = EmailSyncService.sync_account(account, max_messages=30, lookback_days=lookback_days)
            results.append({"account_id": account.pk, "result": res})
        except Exception as exc:
            logger.error("Failed syncing account %s in background: %s", account.pk, exc)
            results.append({"account_id": account.pk, "error": str(exc)})

    return results


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def sync_single_email_account_task(self, email_account_id: int):
    """Background task to sync a single user's account asynchronously."""
    try:
        account = EmailAccount.objects.get(pk=email_account_id, is_active=True)
    except EmailAccount.DoesNotExist:
        logger.warning("Account %s not found or inactive", email_account_id)
        return {"status": "skipped", "message": "Account not found or inactive"}

    lookback_days = int(getattr(settings, "GMAIL_INITIAL_LOOKBACK_DAYS", 30))
    return EmailSyncService.sync_account(account, max_messages=50, lookback_days=lookback_days)
