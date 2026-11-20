"""Base protocols, dataclasses, and exceptions for Company Technology Intelligence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


class CompanyIntelligenceError(Exception):
    """Base exception for Company Intelligence."""


class SourceAdapterError(CompanyIntelligenceError):
    """Exception raised by a source adapter during extraction."""


@dataclass(frozen=True)
class EvidenceRecord:
    """An individual piece of evidence supporting technology usage."""

    source_url: str
    evidence_text: str
    source_type: str            # one of DATA_SOURCE_TYPE_CHOICES
    evidence_label: str         # one of EVIDENCE_LABEL_CHOICES
    raw_technology_name: str    # original name or mention extracted
    canonical_technology_name: str | None = None
    category: str | None = None
    team_context: str = ""      # e.g., "Payments platform team"
    source_published_at: datetime | None = None
    extraction_method: str = "" # e.g. "github_repo_languages", "regex_keyword"
    raw_payload: dict[str, Any] | None = None


@runtime_checkable
class CompanySourceAdapter(Protocol):
    """Protocol for all company intelligence data source adapters."""

    source_name: str
    source_type: str

    def is_available(self) -> bool:
        """Whether this adapter is configured and ready to execute."""
        ...

    def collect(self, company: Any) -> list[EvidenceRecord]:
        """Collect raw technology evidence for the given Company instance."""
        ...
