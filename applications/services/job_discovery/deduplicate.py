"""Layered, conservative job posting deduplication."""

from __future__ import annotations

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from applications.models import JobPosting, JobPostingSource

from .base import JobRecord
from .normalize import normalize_record


POSTING_FIELDS = (
    "title",
    "company_name",
    "description",
    "location",
    "country",
    "work_mode",
    "employment_type",
    "experience_level",
    "salary_min",
    "salary_max",
    "salary_currency",
    "original_url",
    "canonical_url",
    "source_name",
    "source_job_id",
    "description_fingerprint",
    "posted_at",
    "expires_at",
    "is_active",
    "last_seen_at",
    "updated_at",
)


@transaction.atomic
def upsert_job_record(record: JobRecord) -> tuple[JobPosting, bool]:
    """Upsert by provider ID, canonical URL, then exact content fingerprint.

    The final fingerprint layer includes company, title, location, and the full
    normalized description, so similar-but-different roles are not collapsed.
    """

    values = normalize_record(record)
    values.pop("raw", None)
    source_name = values["source_name"]
    source_job_id = values["source_job_id"]
    posting = None
    if source_job_id:
        posting = JobPosting.objects.filter(
            source_name=source_name,
            source_job_id=source_job_id,
        ).first()
        if posting is None:
            posting = JobPostingSource.objects.filter(
                source_name=source_name,
                source_job_id=source_job_id,
            ).select_related("posting").values_list("posting", flat=True).first()
            if posting:
                posting = JobPosting.objects.get(pk=posting)
    if posting is None:
        posting = JobPosting.objects.filter(canonical_url=values["canonical_url"]).first()
    if posting is None:
        posting = JobPosting.objects.filter(
            description_fingerprint=values["description_fingerprint"],
            company_name=values["company_name"],
            title=values["title"],
            location=values["location"],
        ).first()

    if posting is None:
        posting = JobPosting.objects.create(**values)
        created = True
    else:
        description_changed = posting.description_fingerprint != values["description_fingerprint"]
        same_provider = posting.source_name == source_name
        changed_fields: list[str] = []
        for field in POSTING_FIELDS:
            if field in {"source_name", "source_job_id"} and not same_provider:
                continue
            if field in values:
                value = values[field]
                if getattr(posting, field) != value:
                    setattr(posting, field, value)
                    changed_fields.append(field)
        if not posting.is_active:
            posting.is_active = True
            changed_fields.append("is_active")
        if description_changed:
            posting.requirements = {}
            posting.requirements_status = "pending"
            posting.requirements_extracted_at = None
            changed_fields.extend(
                ["requirements", "requirements_status", "requirements_extracted_at"]
            )
        posting.last_seen_at = timezone.now()
        if changed_fields:
            posting.save(
                update_fields=list(
                    dict.fromkeys(changed_fields + ["last_seen_at", "updated_at"])
                )
            )
        else:
            # Seeing an unchanged listing should refresh freshness without
            # rewriting updated_at or every unchanged job column.
            JobPosting.objects.filter(pk=posting.pk).update(
                last_seen_at=posting.last_seen_at,
            )
        created = False

    source_defaults = {
        "source_job_id": source_job_id,
        "source_url": values["canonical_url"],
    }
    source = JobPostingSource.objects.filter(
        posting=posting,
        source_url=values["canonical_url"],
    ).first()
    if source is None and source_job_id:
        source = JobPostingSource.objects.filter(
            source_name=source_name,
            source_job_id=source_job_id,
        ).first()
    if source is None:
        JobPostingSource.objects.create(
            posting=posting,
            source_name=source_name,
            **source_defaults,
        )
    else:
        source.source_name = source_name
        source.source_job_id = source_job_id
        source.source_url = values["canonical_url"]
        source.last_seen_at = timezone.now()
        source.save(
            update_fields=[
                "source_name",
                "source_job_id",
                "source_url",
                "last_seen_at",
            ]
        )
    return posting, created


def expire_postings(*, stale_before, source_name: str | None = None, now=None) -> int:
    """Expire postings proven stale after a successful provider sync.

    The legacy no-source call keeps its original explicit-expiration behavior.
    Provider-scoped calls are safe for multi-provider records: a listing is
    expired only when the synchronized provider has not seen it since the
    cutoff and no source attribution for that posting was seen recently.
    """

    if source_name is None:
        return JobPosting.objects.filter(
            is_active=True,
            last_seen_at__lt=stale_before,
            expires_at__isnull=False,
            expires_at__lt=stale_before,
        ).update(is_active=False)

    now = now or timezone.now()
    fresh_source = JobPostingSource.objects.filter(
        posting=OuterRef("pk"),
        last_seen_at__gte=stale_before,
    )
    stale_provider_source = JobPostingSource.objects.filter(
        posting=OuterRef("pk"),
        source_name=source_name,
        last_seen_at__lt=stale_before,
    )
    return (
        JobPosting.objects.filter(is_active=True)
        .annotate(
            has_stale_provider_source=Exists(stale_provider_source),
            has_fresh_source=Exists(fresh_source),
        )
        .filter(
            Q(has_stale_provider_source=True)
            | Q(source_name=source_name, expires_at__lte=now)
        )
        .filter(has_fresh_source=False)
        .update(is_active=False)
    )
