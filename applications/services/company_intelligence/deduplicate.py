"""Aggregation and deduplication of technology evidence across multiple sources."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .base import EvidenceRecord
from .confidence import calculate_technology_confidence
from .normalize import normalize_technology_name


@dataclass
class AggregatedTechnology:
    technology_name: str
    category: str
    confidence: Decimal
    evidence_label: str
    status: str
    team_context: str
    evidence_list: list[EvidenceRecord]


def aggregate_and_deduplicate(
    raw_evidence_records: list[EvidenceRecord],
) -> list[AggregatedTechnology]:
    """Group evidence by canonical technology, calculate confidence, and deduplicate."""
    by_tech: dict[str, list[EvidenceRecord]] = {}

    for record in raw_evidence_records:
        canonical_name = record.canonical_technology_name
        category = record.category
        if not canonical_name:
            canonical_name, category = normalize_technology_name(record.raw_technology_name)

        # Skip duplicates from the exact same source URL and exact same text
        existing = by_tech.setdefault(canonical_name, [])
        is_dup = any(
            prev.source_url == record.source_url and prev.evidence_text == record.evidence_text
            for prev in existing
        )
        if not is_dup:
            existing.append(record)

    aggregated: list[AggregatedTechnology] = []

    for tech_name, ev_list in by_tech.items():
        confidence, best_label, status = calculate_technology_confidence(ev_list)

        # Determine category from catalog / first record with category
        cat = "other"
        for ev in ev_list:
            if ev.category and ev.category != "other":
                cat = ev.category
                break
        if cat == "other":
            _, cat = normalize_technology_name(tech_name)

        # Most specific team context available
        team_ctx = ""
        for ev in ev_list:
            if ev.team_context and ev.team_context not in ("Company Web Property", "Engineering Blog"):
                team_ctx = ev.team_context
                break
        if not team_ctx and ev_list:
            team_ctx = ev_list[0].team_context

        aggregated.append(
            AggregatedTechnology(
                technology_name=tech_name,
                category=cat,
                confidence=confidence,
                evidence_label=best_label,
                status=status,
                team_context=team_ctx,
                evidence_list=ev_list,
            )
        )

    # Sort descending by confidence then alphabetical
    aggregated.sort(key=lambda item: (-item.confidence, item.technology_name))
    return aggregated
