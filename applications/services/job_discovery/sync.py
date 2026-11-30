"""Manual, bounded provider synchronization and recommendation rebuilding."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
import time
import uuid

from django.core.cache import cache
from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from applications.models import (
    JobProviderSync,
    JobPreference,
    JobPosting,
    JobRecommendation,
)

from .adapters.adzuna import AdzunaAdapter
from .adapters.ashby import AshbyAdapter
from .adapters.fixture import FixtureAdapter
from .adapters.greenhouse import GreenhouseAdapter
from .adapters.jooble import JoobleAdapter
from .adapters.lever import LeverAdapter
from .base import (
    JobProviderConfigurationError,
    JobProviderError,
    JobProviderTemporaryError,
    JobSourceAdapter,
)
from .deduplicate import upsert_job_record
from .deduplicate import expire_postings
from .eligibility import LIVE_PROVIDER_SOURCE_NAMES, eligible_job_postings
from .filtering import PrefilterConfig, prefilter_records
from .matching import match_job_to_resume
from .profile_evidence import get_candidate_resume_data
from .ranking import preference_matches_posting
from .requirements import ensure_requirements


logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    provider: str
    providers: list[str] = field(default_factory=list)
    is_demo: bool = False
    fetched: int = 0
    created: int = 0
    updated: int = 0
    rejected: int = 0
    recommendations: int = 0
    errors: list[str] = field(default_factory=list)
    completed: bool = True


@dataclass(frozen=True)
class GlobalSyncPreferences:
    """Deployment-owned search scope used for one global provider cycle."""

    target_roles: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    remote_scope: str = "anywhere"


@dataclass
class ProviderSyncOutcome:
    provider: str
    status: str
    fetched: int = 0
    created: int = 0
    updated: int = 0
    expired: int = 0
    rejected: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class GlobalSyncResult:
    cycle_id: str
    outcomes: list[ProviderSyncOutcome] = field(default_factory=list)
    configuration_errors: list[str] = field(default_factory=list)

    @property
    def successful_providers(self) -> list[str]:
        return [
            outcome.provider
            for outcome in self.outcomes
            if outcome.status == "succeeded"
        ]

    @property
    def failed_providers(self) -> list[str]:
        return [
            outcome.provider
            for outcome in self.outcomes
            if outcome.status in {"failed", "partial"}
        ]

    @property
    def fetched(self) -> int:
        return sum(outcome.fetched for outcome in self.outcomes)

    @property
    def created(self) -> int:
        return sum(outcome.created for outcome in self.outcomes)

    @property
    def updated(self) -> int:
        return sum(outcome.updated for outcome in self.outcomes)

    @property
    def expired(self) -> int:
        return sum(outcome.expired for outcome in self.outcomes)

    def as_dict(self) -> dict[str, object]:
        return {
            "cycle_id": self.cycle_id,
            "providers": [
                {
                    "provider": outcome.provider,
                    "status": outcome.status,
                    "fetched": outcome.fetched,
                    "created": outcome.created,
                    "updated": outcome.updated,
                    "expired": outcome.expired,
                    "rejected": outcome.rejected,
                    "errors": outcome.errors[:5],
                }
                for outcome in self.outcomes
            ],
            "configuration_errors": self.configuration_errors[:5],
            "fetched": self.fetched,
            "created": self.created,
            "updated": self.updated,
            "expired": self.expired,
            "successful_providers": self.successful_providers,
            "failed_providers": self.failed_providers,
        }


def get_job_preference(user: User) -> JobPreference:
    preference, _ = JobPreference.objects.get_or_create(user=user)
    return preference


def _provider_names(name: str | None = None) -> list[str]:
    configured = name
    if configured is None:
        configured = getattr(settings, "JOB_DISCOVERY_PROVIDERS", "") or getattr(
            settings, "JOB_DISCOVERY_PROVIDER", "disabled"
        )
    return [item for item in str(configured or "").casefold().split(",") if item.strip()]


def _build_adapter(provider: str) -> JobSourceAdapter:
    if provider in {"", "disabled", "none"}:
        raise JobProviderConfigurationError(
            "No job provider is enabled. Configure JOB_DISCOVERY_PROVIDERS or JOB_DISCOVERY_PROVIDER."
        )
    if provider == "adzuna":
        return AdzunaAdapter()
    if provider == "greenhouse":
        return GreenhouseAdapter()
    if provider == "ashby":
        return AshbyAdapter()
    if provider == "jooble":
        return JoobleAdapter()
    if provider == "lever":
        return LeverAdapter()
    if provider in {"fixture", "demo"}:
        if not getattr(settings, "DEBUG", False):
            raise JobProviderConfigurationError(
                "Demo job data is available only in development."
            )
        return FixtureAdapter()
    raise JobProviderConfigurationError("The configured job provider is not supported.")


def get_configured_adapters(name: str | None = None) -> tuple[list[JobSourceAdapter], list[str]]:
    """Return all configured adapters without hiding usable providers.

    A missing credential for one explicitly selected provider is reported as a
    configuration error while other valid providers remain usable.
    """

    adapters: list[JobSourceAdapter] = []
    errors: list[str] = []
    seen: set[str] = set()
    for provider in _provider_names(name):
        provider = provider.strip()
        if provider in seen:
            continue
        seen.add(provider)
        try:
            adapters.append(_build_adapter(provider))
        except JobProviderError as exc:
            errors.append(str(exc))
    return adapters, errors


def get_adapters(name: str | None = None) -> list[JobSourceAdapter]:
    adapters, errors = get_configured_adapters(name)
    if not adapters:
        raise JobProviderConfigurationError(
            "; ".join(errors) if errors else "No job provider is enabled. Configure a permitted provider."
        )
    return adapters


def get_adapter(name: str | None = None) -> JobSourceAdapter:
    """Compatibility helper for callers that intentionally select one source."""

    return get_adapters(name)[0]


def _provider_countries(
    preferences: JobPreference | GlobalSyncPreferences,
) -> list[str]:
    aliases = {
        "india": "in",
        "united states": "us",
        "usa": "us",
        "united kingdom": "gb",
        "uk": "gb",
        "canada": "ca",
        "australia": "au",
    }
    countries = [
        aliases.get(str(item).casefold().strip(), str(item).casefold().strip())
        for item in (preferences.countries or [])
        if str(item).strip()
    ]
    if countries:
        return countries[:10]
    if preferences.remote_scope == "india":
        return ["in"]
    if preferences.remote_scope == "worldwide_remote":
        return ["gb", "us", "ca", "au", "in"]
    return ["in"]


def _prefilter_config() -> PrefilterConfig:
    return PrefilterConfig(
        include_title_patterns=tuple(
            getattr(settings, "JOB_DISCOVERY_INCLUDE_TITLE_PATTERNS", ())
        ),
        exclude_title_patterns=tuple(
            getattr(settings, "JOB_DISCOVERY_EXCLUDE_TITLE_PATTERNS", ())
        ),
        locations=tuple(getattr(settings, "JOB_DISCOVERY_FILTER_LOCATIONS", ())),
        allow_remote=bool(getattr(settings, "JOB_DISCOVERY_ALLOW_REMOTE", True)),
        max_age_days=getattr(settings, "JOB_DISCOVERY_MAX_AGE_DAYS", None),
    )


def _configured_list(name: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    value = getattr(settings, name, default)
    if isinstance(value, str):
        return tuple(item.strip() for item in value.split("||") if item.strip())
    return tuple(str(item).strip() for item in value if str(item).strip())


def get_global_sync_preferences() -> GlobalSyncPreferences:
    """Return deployment-owned search scope without creating a user row."""

    countries = _configured_list("JOB_DISCOVERY_SYNC_COUNTRIES", ("in",))
    return GlobalSyncPreferences(
        target_roles=_configured_list("JOB_DISCOVERY_SYNC_ROLES"),
        countries=countries,
    )


def acquire_job_discovery_lock() -> str | None:
    """Acquire the shared Redis/cache lock used by manual and scheduled syncs."""

    token = str(uuid.uuid4())
    timeout = max(
        int(getattr(settings, "JOB_DISCOVERY_LOCK_TIMEOUT_SECONDS", 3600)),
        1,
    )
    try:
        return token if cache.add("job-discovery:sync-lock", token, timeout=timeout) else None
    except Exception as exc:
        logger.warning("Cache lock acquisition failed (e.g. Redis unreachable): %s", exc)
        if getattr(settings, "DEBUG", False):
            return token
        raise JobProviderTemporaryError(
            "Caching service (Redis) is currently unreachable. Please check the Redis service or enable local cache."
        )


def release_job_discovery_lock(token: str | None) -> None:
    try:
        if token and cache.get("job-discovery:sync-lock") == token:
            cache.delete("job-discovery:sync-lock")
    except Exception as exc:
        logger.warning("Cache lock release failed: %s", exc)


def sync_global_postings(
    *,
    cycle_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    page_size: int | None = None,
) -> GlobalSyncResult:
    """Synchronize each configured provider once for the whole application.

    External requests happen outside database transactions. Each provider run
    gets its own audit row, and stale expiration is attempted only after that
    provider completed without errors.
    """

    cycle_uuid = cycle_id or uuid.uuid4()
    logger.info(
        "job provider global synchronization started",
        extra={"cycle_id": str(cycle_uuid)},
    )
    adapters, configuration_errors = get_configured_adapters()
    result = GlobalSyncResult(
        cycle_id=str(cycle_uuid),
        configuration_errors=list(configuration_errors),
    )
    if not adapters:
        return result

    preferences = get_global_sync_preferences()
    max_pages = max_pages or int(getattr(settings, "JOB_DISCOVERY_SYNC_MAX_PAGES", 1))
    page_size = page_size or int(getattr(settings, "JOB_DISCOVERY_SYNC_PAGE_SIZE", 25))
    stale_after_hours = max(
        float(getattr(settings, "JOB_DISCOVERY_STALE_AFTER_HOURS", 72)),
        0,
    )

    for adapter in adapters:
        started_at = timezone.now()
        audit = JobProviderSync.objects.create(
            cycle_id=cycle_uuid,
            provider_name=adapter.source_name,
            status="running",
            started_at=started_at,
        )
        current = None
        expired = 0
        status = "failed"
        errors: list[str] = []
        try:
            current = sync_postings(
                preferences,
                adapter=adapter,
                max_pages=max_pages,
                page_size=page_size,
            )
            errors = list(current.errors)
            if current.completed:
                status = "succeeded"
                expired = expire_postings(
                    stale_before=timezone.now() - timedelta(hours=stale_after_hours),
                    source_name=adapter.source_name,
                )
            else:
                status = (
                    "partial"
                    if current.fetched or current.created or current.updated
                    else "failed"
                )
        except Exception as exc:
            errors = ["The provider synchronization failed unexpectedly."]
            logger.exception(
                "job provider synchronization failed",
                extra={"provider": adapter.source_name, "cycle_id": str(cycle_uuid)},
            )

        completed_at = timezone.now()
        audit.status = status
        audit.completed_at = completed_at
        audit.fetched = current.fetched if current else 0
        audit.created = current.created if current else 0
        audit.updated = current.updated if current else 0
        audit.expired = expired
        audit.rejected = current.rejected if current else 0
        audit.errors = errors[:20]
        audit.save(
            update_fields=[
                "status",
                "completed_at",
                "fetched",
                "created",
                "updated",
                "expired",
                "rejected",
                "errors",
            ]
        )
        result.outcomes.append(
            ProviderSyncOutcome(
                provider=adapter.source_name,
                status=status,
                fetched=audit.fetched,
                created=audit.created,
                updated=audit.updated,
                expired=expired,
                rejected=audit.rejected,
                errors=errors,
            )
        )
        logger.info(
            "job provider synchronization completed",
            extra={
                "provider": adapter.source_name,
                "cycle_id": str(cycle_uuid),
                "status": status,
                "fetched": audit.fetched,
                "created": audit.created,
                "updated": audit.updated,
                "expired": expired,
                "rejected": audit.rejected,
            },
        )
    logger.info(
        "job provider global synchronization finished",
        extra={
            "cycle_id": str(cycle_uuid),
            "fetched": result.fetched,
            "created": result.created,
            "updated": result.updated,
            "expired": result.expired,
            "successful_providers": len(result.successful_providers),
            "failed_providers": len(result.failed_providers),
        },
    )
    return result


def sync_postings(
    preferences: JobPreference | GlobalSyncPreferences,
    *,
    adapter: JobSourceAdapter | None = None,
    max_pages: int = 1,
    page_size: int = 25,
) -> SyncResult:
    adapter = adapter or get_adapter()
    result = SyncResult(provider=adapter.source_name, is_demo=adapter.is_demo)
    prefilter_config = _prefilter_config()
    roles = [str(item).strip() for item in (preferences.target_roles or []) if str(item).strip()]
    roles = roles[:10] or [""]
    max_retries = max(
        min(int(getattr(settings, "JOB_PROVIDER_MAX_RETRIES", 1)), 3),
        0,
    )
    retry_backoff = max(
        min(float(getattr(settings, "JOB_PROVIDER_RETRY_BACKOFF_SECONDS", 1)), 30),
        0,
    )
    for country in _provider_countries(preferences):
        skip_country = False
        for role in roles:
            for page in range(1, max(1, min(max_pages, 5)) + 1):
                try:
                    for attempt in range(max_retries + 1):
                        try:
                            provider_page = adapter.search(
                                role,
                                country=country,
                                page=page,
                                page_size=min(max(page_size, 1), 50),
                            )
                            break
                        except JobProviderTemporaryError:
                            if attempt >= max_retries:
                                raise
                            delay = min(retry_backoff * (2**attempt), 30)
                            logger.warning(
                                "temporary job provider error; retrying",
                                extra={
                                    "provider": adapter.source_name,
                                    "country": country,
                                    "page": page,
                                    "retry": attempt + 1,
                                    "retry_delay_seconds": delay,
                                },
                            )
                            if delay:
                                time.sleep(delay)
                except JobProviderConfigurationError as exc:
                    result.errors.append(f"{country}: {exc}")
                    result.completed = False
                    # Configuration can vary by market (for example Jooble
                    # needs one key per country). Skip this market while
                    # continuing with other configured countries.
                    skip_country = True
                    break
                except JobProviderError as exc:
                    result.errors.append(str(exc))
                    result.completed = False
                    # Do not keep sending requests after authentication,
                    # permission, timeout, or rate-limit failures. Other
                    # configured providers are still synchronized by the
                    # multi-provider caller.
                    return result
                except Exception:
                    logger.exception(
                        "job provider search failed unexpectedly",
                        extra={"provider": adapter.source_name, "country": country},
                    )
                    result.errors.append(
                        "The provider search failed unexpectedly."
                    )
                    result.completed = False
                    return result
                result.fetched += len(provider_page.jobs)
                records, _ = prefilter_records(provider_page.jobs, prefilter_config)
                for record in records:
                    try:
                        _, created = upsert_job_record(record)
                    except ValueError as exc:
                        result.errors.append(str(exc))
                        result.rejected += 1
                        # A provider response that contains unusable listings
                        # is incomplete for freshness purposes. Keep syncing
                        # bounded pages, but do not expire stored jobs from
                        # this cycle.
                        result.completed = False
                        continue
                    result.created += int(created)
                    result.updated += int(not created)
                if not provider_page.has_more:
                    break
            if skip_country:
                break
    return result


def sync_configured_postings(
    preferences: JobPreference | GlobalSyncPreferences,
    *,
    adapters: list[JobSourceAdapter] | None = None,
    max_pages: int = 1,
    page_size: int = 25,
) -> SyncResult:
    configured_errors: list[str] = []
    if adapters is None:
        adapters, configured_errors = get_configured_adapters()
    if not adapters:
        raise JobProviderConfigurationError(
            "; ".join(configured_errors) if configured_errors else "No job provider is enabled."
        )
    result = SyncResult(
        provider=", ".join(adapter.source_name for adapter in adapters),
        providers=[adapter.source_name for adapter in adapters],
        is_demo=any(adapter.is_demo for adapter in adapters),
        errors=list(configured_errors),
        completed=not configured_errors,
    )
    for adapter in adapters:
        current = sync_postings(
            preferences,
            adapter=adapter,
            max_pages=max_pages,
            page_size=page_size,
        )
        result.fetched += current.fetched
        result.created += current.created
        result.updated += current.updated
        result.rejected += current.rejected
        result.errors.extend(current.errors)
        result.completed = result.completed and current.completed
    return result


@transaction.atomic
def rebuild_recommendations(
    user: User,
    *,
    postings=None,
) -> int:
    preferences = get_job_preference(user)
    # Old demo recommendations may remain after switching from fixtures to a
    # live provider. Remove only recommendations whose posting is explicitly
    # attributed to the fixture adapter and has no live provider attribution.
    demo_recommendations = JobRecommendation.objects.filter(
        user=user,
        posting__source_name="Demo fixtures",
    ).exclude(posting__sources__source_name__in=LIVE_PROVIDER_SOURCE_NAMES)
    demo_recommendations.delete()
    resume = get_candidate_resume_data(user)
    supplied_postings = postings is not None
    if supplied_postings:
        supplied_ids = [posting.pk for posting in postings]
        postings = list(eligible_job_postings().filter(pk__in=supplied_ids))
    else:
        postings = list(eligible_job_postings())
    count = 0
    allowed_ids = set()
    for posting in postings:
        if not preference_matches_posting(posting, preferences):
            continue
        try:
            requirements = ensure_requirements(posting)
            match = match_job_to_resume(requirements, resume.model_dump(mode="json"))
        except Exception as exc:
            posting.requirements_status = "unavailable"
            posting.save(update_fields=["requirements_status", "updated_at"])
            # Do not leave a stale score visible after the posting's
            # requirements could not be evaluated during this rebuild.
            JobRecommendation.objects.filter(user=user, posting=posting).delete()
            continue
        JobRecommendation.objects.update_or_create(
            user=user,
            posting=posting,
            defaults={
                "score": match["score"],
                "score_version": match["score_version"],
                "score_breakdown": match["score_breakdown"] | {
                    "score_confidence": match["score_confidence"],
                    "score_status": match["score_status"],
                },
                "hard_disqualified": bool(match["hard_requirement_failures"]),
                "matched_skills": match["matched_skills"],
                "missing_skills": match["missing_skills"],
                "unverified_requirements": match["unverified_requirements"],
                "explanation": match["explanation"],
            },
        )
        allowed_ids.add(posting.pk)
        count += 1
    if not supplied_postings:
        stale = JobRecommendation.objects.filter(
            user=user,
            posting__is_active=True,
            posting__in=eligible_job_postings(),
        )
        if allowed_ids:
            stale = stale.exclude(posting_id__in=allowed_ids)
        stale.delete()
    return count


def refresh_for_user(
    user: User,
    *,
    adapter: JobSourceAdapter | None = None,
    max_pages: int = 1,
) -> SyncResult:
    lock_token = acquire_job_discovery_lock()
    if lock_token is None:
        raise JobProviderTemporaryError(
            "A job synchronization is already running. Please try again shortly."
        )
    try:
        cooldown = max(
            int(getattr(settings, "JOB_DISCOVERY_MANUAL_COOLDOWN_SECONDS", 0)),
            0,
        )
        try:
            if cooldown and not cache.add(
                f"job-discovery:manual-cooldown:{user.pk}",
                True,
                timeout=cooldown,
            ):
                raise JobProviderTemporaryError(
                    "Job refresh is cooling down. Please try again shortly."
                )
        except JobProviderTemporaryError:
            raise
        except Exception as exc:
            logger.warning("Cache cooldown check failed (e.g. Redis unreachable): %s", exc)
        preferences = get_job_preference(user)
        if adapter is not None:
            result = sync_postings(preferences, adapter=adapter, max_pages=max_pages)
        else:
            try:
                result = sync_configured_postings(preferences, max_pages=max_pages)
            except JobProviderConfigurationError as exc:
                result = SyncResult(
                    provider="local",
                    errors=[str(exc)],
                    completed=False,
                )
        result.recommendations = rebuild_recommendations(user)
        return result
    finally:
        release_job_discovery_lock(lock_token)
