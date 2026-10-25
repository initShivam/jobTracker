"""Provider-neutral contracts for permitted job sources."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol


class JobProviderError(Exception):
    """Base class for safe, non-secret provider errors."""


class JobProviderConfigurationError(JobProviderError):
    """The selected provider is not configured or permitted."""


class JobProviderTemporaryError(JobProviderError):
    """A provider request may succeed if retried later."""


class JobProviderPermanentError(JobProviderError):
    """A provider request should not be retried without configuration changes."""


@dataclass(frozen=True)
class JobRecord:
    """The normalized input contract every provider adapter must return."""

    source_name: str
    source_job_id: str
    title: str
    company_name: str
    description: str
    original_url: str
    location: str = ""
    country: str = ""
    work_mode: str = "unknown"
    employment_type: str = ""
    experience_level: str = ""
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str = ""
    posted_at: datetime | None = None
    expires_at: datetime | None = None
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class ProviderPage:
    jobs: tuple[JobRecord, ...]
    page: int = 1
    has_more: bool = False


class JobSourceAdapter(Protocol):
    source_name: str
    documentation_url: str
    attribution_url: str
    is_demo: bool

    def search(
        self,
        query: str,
        *,
        country: str,
        page: int = 1,
        page_size: int = 25,
    ) -> ProviderPage:
        """Fetch one bounded page without mutating application state."""
