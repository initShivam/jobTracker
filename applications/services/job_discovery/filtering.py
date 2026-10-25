"""Optional deterministic filtering before normalized job persistence.

This is the Django equivalent of the reference project's inexpensive
title/location/freshness gate. It is deliberately opt-in: the existing
preference matcher remains authoritative for recommendation eligibility, while
deployments can add a conservative fetch-time gate when provider volume or
quota makes that useful.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Iterable

from .base import JobRecord


REMOTE_HINTS = ("remote", "anywhere", "work from home", "wfh", "distributed")


@dataclass(frozen=True)
class PrefilterConfig:
    include_title_patterns: tuple[str, ...] = ()
    exclude_title_patterns: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    allow_remote: bool = True
    max_age_days: int | None = None

    @property
    def enabled(self) -> bool:
        return bool(
            self.include_title_patterns
            or self.exclude_title_patterns
            or self.locations
            or self.max_age_days is not None
        )


@dataclass(frozen=True)
class PrefilterStats:
    scanned: int
    kept: int
    dropped_title: int = 0
    dropped_location: int = 0
    dropped_age: int = 0


def _compile(patterns: Iterable[str]) -> tuple[re.Pattern[str], ...]:
    compiled = []
    for pattern in patterns:
        pattern = str(pattern).strip()
        if pattern:
            compiled.append(re.compile(pattern, re.IGNORECASE))
    return tuple(compiled)


def prefilter_records(
    records: Iterable[JobRecord],
    config: PrefilterConfig | None = None,
) -> tuple[tuple[JobRecord, ...], PrefilterStats]:
    """Apply title, location/remote, and freshness gates without network calls."""

    records = tuple(records)
    config = config or PrefilterConfig()
    include = _compile(config.include_title_patterns)
    exclude = _compile(config.exclude_title_patterns)
    locations = tuple(
        str(location).casefold().strip()
        for location in config.locations
        if str(location).strip()
    )
    cutoff = None
    if config.max_age_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(config.max_age_days, 0))

    kept: list[JobRecord] = []
    dropped_title = dropped_location = dropped_age = 0
    for record in records:
        if include and not any(pattern.search(record.title) for pattern in include):
            dropped_title += 1
            continue
        if exclude and any(pattern.search(record.title) for pattern in exclude):
            dropped_title += 1
            continue

        if locations:
            haystack = " ".join(
                (record.location, record.title, record.country)
            ).casefold()
            is_remote = config.allow_remote and any(
                hint in haystack for hint in REMOTE_HINTS
            )
            if not is_remote and not any(location in haystack for location in locations):
                dropped_location += 1
                continue

        if cutoff and record.posted_at:
            posted_at = record.posted_at
            if posted_at.tzinfo is None:
                posted_at = posted_at.replace(tzinfo=timezone.utc)
            if posted_at < cutoff:
                dropped_age += 1
                continue

        kept.append(record)

    return tuple(kept), PrefilterStats(
        scanned=len(records),
        kept=len(kept),
        dropped_title=dropped_title,
        dropped_location=dropped_location,
        dropped_age=dropped_age,
    )
