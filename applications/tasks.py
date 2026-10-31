"""Celery tasks for global job synchronization and recommendation rebuilding."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from applications.models import JobProviderSync
from applications.services.job_discovery.deduplicate import expire_postings
from applications.services.job_discovery.profile_evidence import (
    CandidateEvidenceError,
    get_candidate_snapshot,
    refresh_candidate_snapshot,
)
from applications.services.job_discovery.sync import (
    acquire_job_discovery_lock,
    rebuild_recommendations,
    release_job_discovery_lock,
    sync_global_postings,
)


logger = logging.getLogger(__name__)


def _retry_delay(retries: int) -> int:
    return min(60 * (2 ** max(retries, 0)), 900)


def _eligible_users():
    return (
        User.objects.filter(is_active=True)
        .filter(
            Q(profile__resume__gt="")
            | Q(resume_snapshot__status="ready")
        )
        .order_by("pk")
        .distinct()
    )


def _rebuild_user(user_id: int) -> tuple[str, int]:
    try:
        user = User.objects.get(pk=user_id, is_active=True)
    except User.DoesNotExist:
        return "missing", 0

    try:
        if get_candidate_snapshot(user) is None:
            refresh_candidate_snapshot(user)
        return "updated", rebuild_recommendations(user)
    except CandidateEvidenceError as exc:
        logger.warning(
            "recommendation rebuild skipped because resume evidence is unavailable",
            extra={"user_id": user_id, "reason": str(exc)},
        )
        return "skipped", 0
    except Exception:
        logger.exception(
            "recommendation rebuild failed",
            extra={"user_id": user_id},
        )
        return "failed", 0


@shared_task(
    bind=True,
    name="applications.tasks.rebuild_user_recommendations",
    acks_late=True,
    max_retries=3,
    soft_time_limit=getattr(settings, "CELERY_TASK_SOFT_TIME_LIMIT", 1500),
    time_limit=getattr(settings, "CELERY_TASK_TIME_LIMIT", 1800),
)
def rebuild_user_recommendations(self, user_id: int):
    """Refresh one user's recommendations after matching preferences change."""

    if not getattr(settings, "JOB_RECOMMENDATIONS_ENABLED", True):
        return {"status": "disabled", "user_id": user_id, "recommendations": 0}

    lock_key = f"job-discovery:recommendation-lock:{user_id}"
    lock_timeout = max(
        int(getattr(settings, "CELERY_TASK_TIME_LIMIT", 1800)) + 300,
        600,
    )
    lock_token = str(timezone.now().timestamp())
    if not cache.add(lock_key, lock_token, timeout=lock_timeout):
        return {"status": "skipped", "reason": "already_running", "user_id": user_id}

    try:
        try:
            user = User.objects.get(pk=user_id, is_active=True)
        except User.DoesNotExist:
            return {"status": "missing", "user_id": user_id, "recommendations": 0}

        try:
            if get_candidate_snapshot(user) is None:
                refresh_candidate_snapshot(user)
        except CandidateEvidenceError as exc:
            logger.info(
                "user recommendation refresh skipped because resume evidence is unavailable",
                extra={"user_id": user_id, "reason": str(exc)},
            )
            return {"status": "skipped", "reason": "resume_unavailable", "user_id": user_id}

        count = rebuild_recommendations(user)
        return {"status": "completed", "user_id": user_id, "recommendations": count}
    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:
        logger.exception(
            "user recommendation refresh failed",
            extra={"user_id": user_id},
        )
        raise self.retry(exc=exc, countdown=_retry_delay(self.request.retries))
    finally:
        if cache.get(lock_key) == lock_token:
            cache.delete(lock_key)


@shared_task(
    bind=True,
    name="applications.tasks.scheduled_job_sync",
    acks_late=True,
    soft_time_limit=getattr(settings, "CELERY_TASK_SOFT_TIME_LIMIT", 1500),
    time_limit=getattr(settings, "CELERY_TASK_TIME_LIMIT", 1800),
)
def scheduled_job_sync(self):
    """Synchronize each configured provider once and queue recommendations."""

    if not getattr(settings, "JOB_DISCOVERY_ENABLED", False):
        logger.info("scheduled job synchronization is disabled")
        return {"status": "disabled"}

    lock_token = acquire_job_discovery_lock()
    if lock_token is None:
        logger.info("scheduled job synchronization skipped because another run is active")
        return {"status": "skipped", "reason": "already_running"}

    try:
        result = sync_global_postings()
        payload = result.as_dict()
        payload["status"] = "completed"
        if result.failed_providers or result.configuration_errors:
            has_partial_provider = any(
                outcome.status == "partial" for outcome in result.outcomes
            )
            payload["status"] = (
                "partial"
                if result.successful_providers or has_partial_provider
                else "failed"
            )
        if (
            getattr(settings, "JOB_RECOMMENDATIONS_ENABLED", True)
            and (result.created or result.updated)
        ):
            try:
                rebuild_all_recommendations.delay(result.cycle_id)
                payload["recommendations_queued"] = True
            except Exception:
                logger.exception(
                    "recommendation rebuild could not be queued",
                    extra={"cycle_id": result.cycle_id},
                )
                payload["recommendations_queued"] = False
        return payload
    except SoftTimeLimitExceeded:
        logger.exception("scheduled job synchronization exceeded its soft time limit")
        raise
    except Exception as exc:
        logger.exception("scheduled job synchronization failed")
        raise self.retry(exc=exc, countdown=_retry_delay(self.request.retries))
    finally:
        release_job_discovery_lock(lock_token)


@shared_task(
    bind=True,
    name="applications.tasks.rebuild_all_recommendations",
    acks_late=True,
    soft_time_limit=getattr(settings, "CELERY_TASK_SOFT_TIME_LIMIT", 1500),
    time_limit=getattr(settings, "CELERY_TASK_TIME_LIMIT", 1800),
)
def rebuild_all_recommendations(self, cycle_id: str | None = None):
    """Rebuild recommendations in bounded user batches in one idempotent task."""

    if not getattr(settings, "JOB_RECOMMENDATIONS_ENABLED", True):
        return {"status": "disabled", "cycle_id": cycle_id}

    lock_key = "job-discovery:recommendation-lock"
    lock_timeout = max(
        int(getattr(settings, "CELERY_TASK_TIME_LIMIT", 1800)) + 300,
        600,
    )
    lock_token = str(timezone.now().timestamp())
    if not cache.add(lock_key, lock_token, timeout=lock_timeout):
        logger.info("recommendation rebuild skipped because another run is active")
        return {"status": "skipped", "reason": "already_running", "cycle_id": cycle_id}

    counts = {"updated": 0, "skipped": 0, "failed": 0, "missing": 0, "recommendations": 0}
    batch_size = max(int(getattr(settings, "JOB_RECOMMENDATION_BATCH_SIZE", 100)), 1)
    try:
        user_ids = _eligible_users().values_list("pk", flat=True).iterator(
            chunk_size=batch_size
        )
        batch: list[int] = []
        for user_id in user_ids:
            batch.append(user_id)
            if len(batch) >= batch_size:
                _process_batch(batch, counts)
                batch = []
        if batch:
            _process_batch(batch, counts)
        logger.info(
            "recommendation rebuild completed",
            extra={"cycle_id": cycle_id, **counts},
        )
        return {"status": "completed", "cycle_id": cycle_id, **counts}
    except SoftTimeLimitExceeded:
        logger.exception("recommendation rebuild exceeded its soft time limit")
        raise
    except Exception as exc:
        logger.exception("recommendation rebuild task failed")
        raise self.retry(exc=exc, countdown=_retry_delay(self.request.retries))
    finally:
        if cache.get(lock_key) == lock_token:
            cache.delete(lock_key)


def _process_batch(user_ids: list[int], counts: dict[str, int]) -> None:
    for user_id in user_ids:
        status, recommendations = _rebuild_user(user_id)
        counts[status] += 1
        counts["recommendations"] += recommendations


@shared_task(
    bind=True,
    name="applications.tasks.expire_stale_job_postings",
    acks_late=True,
    max_retries=3,
)
def expire_stale_job_postings(self):
    """Run provider-scoped expiration using only successful sync history."""

    try:
        stale_after = max(
            float(getattr(settings, "JOB_DISCOVERY_STALE_AFTER_HOURS", 72)),
            0,
        )
        expired = 0
        provider_names = JobProviderSync.objects.values_list(
            "provider_name", flat=True
        ).distinct()
        for provider_name in provider_names:
            sync = (
                JobProviderSync.objects.filter(provider_name=provider_name)
                .order_by("-started_at")
                .first()
            )
            # A recent provider failure must block expiration based on an older
            # successful run. The next successful run will decide freshness.
            if not sync or sync.status != "succeeded" or not sync.completed_at:
                continue
            expired += expire_postings(
                stale_before=sync.completed_at - timedelta(hours=stale_after),
                source_name=provider_name,
                now=timezone.now(),
            )
        return {"status": "completed", "expired": expired}
    except Exception as exc:
        logger.exception("stale job expiration task failed")
        raise self.retry(exc=exc, countdown=_retry_delay(self.request.retries))
