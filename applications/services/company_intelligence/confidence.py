"""Confidence score calculation for Company Technology Intelligence findings."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from .base import EvidenceRecord


BASE_CONFIDENCE_BY_LABEL = {
    "officially_stated": 0.80,
    "repository_derived": 0.75,
    "job_derived": 0.55,
    "website_detected": 0.45,
    "community_reported": 0.40,
}

LABEL_PRIORITY = {
    "officially_stated": 5,
    "repository_derived": 4,
    "job_derived": 3,
    "website_detected": 2,
    "community_reported": 1,
}


def calculate_technology_confidence(
    evidence_list: list[EvidenceRecord],
    *,
    now: datetime | None = None,
) -> tuple[Decimal, str, str]:
    """Calculate aggregated confidence score, primary evidence label, and status.

    Returns:
        (confidence_score, primary_evidence_label, status)
    """
    if not evidence_list:
        return Decimal("0.000"), "job_derived", "unverified"

    now = now or datetime.now(timezone.utc)

    # 1. Determine best evidence label and initial base score
    best_label = "community_reported"
    best_label_rank = 0
    distinct_source_types = set()
    job_derived_count = 0

    has_recent_evidence = False
    has_only_old_evidence = True

    for ev in evidence_list:
        distinct_source_types.add(ev.source_type)
        rank = LABEL_PRIORITY.get(ev.evidence_label, 1)
        if rank > best_label_rank:
            best_label_rank = rank
            best_label = ev.evidence_label

        if ev.evidence_label == "job_derived":
            job_derived_count += 1

        if ev.source_published_at:
            pub_date = ev.source_published_at
            if pub_date.tzinfo is None:
                pub_date = pub_date.replace(tzinfo=timezone.utc)
            age_days = (now - pub_date).days
            if age_days < 365:
                has_recent_evidence = True
            if age_days <= 365 * 2:
                has_only_old_evidence = False
        else:
            has_only_old_evidence = False

    base_score = BASE_CONFIDENCE_BY_LABEL.get(best_label, 0.50)

    # If job-derived, boost with additional vacancies (+0.05 per extra vacancy up to 0.80)
    if best_label == "job_derived" and job_derived_count > 1:
        base_score = min(0.80, base_score + (job_derived_count - 1) * 0.05)

    # 2. Corroboration boost (+0.05 for each distinct corroborating source type)
    if len(distinct_source_types) > 1:
        corroboration_boost = (len(distinct_source_types) - 1) * 0.05
    else:
        corroboration_boost = 0.0

    # 3. Recency modifier
    recency_modifier = 0.0
    if has_recent_evidence:
        recency_modifier = 0.05
    elif has_only_old_evidence:
        recency_modifier = -0.10

    raw_score = base_score + corroboration_boost + recency_modifier
    final_score = max(0.10, min(0.98, raw_score))
    decimal_score = Decimal(str(round(final_score, 3)))

    # Determine status
    if final_score < 0.45 and len(evidence_list) == 1:
        status = "unverified"
    elif has_only_old_evidence and final_score < 0.60:
        status = "stale"
    else:
        status = "active"

    return decimal_score, best_label, status
