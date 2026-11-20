"""Normalization helpers for company domains and technology names."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .tech_dictionary import TECH_CATALOG, lookup_technology


# Precompile regex patterns for all canonical tech names and aliases to extract from text
_KEYWORD_PATTERNS: list[tuple[re.Pattern, str, str]] = []

# Order by length descending so multi-word tech (e.g. "Spring Boot", "Ruby on Rails", "Google Cloud") match first
_all_terms: list[tuple[str, str, str]] = []
for entry in TECH_CATALOG:
    _all_terms.append((entry.name, entry.name, entry.category))
    for alias in entry.aliases:
        _all_terms.append((alias, entry.name, entry.category))

_all_terms.sort(key=lambda item: len(item[0]), reverse=True)

for term, canonical_name, category in _all_terms:
    # Handle C++, C#, .NET special characters in word boundary
    escaped = re.escape(term)
    if term in ("c++", "c#", ".net", "f#", "r", "c"):
        pattern = re.compile(rf"(?<![\w#+.]){escaped}(?![\w#+.])", re.IGNORECASE)
    else:
        pattern = re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    _KEYWORD_PATTERNS.append((pattern, canonical_name, category))


def normalize_domain(domain_or_url: str) -> str:
    """Extract a clean, lowercase domain name without www, scheme, or path."""
    if not domain_or_url:
        return ""
    val = domain_or_url.strip().lower()
    if not val.startswith(("http://", "https://")):
        val = f"https://{val}"
    try:
        parsed = urlparse(val)
        host = parsed.netloc or parsed.path
        host = host.split(":")[0]  # remove port
        if host.startswith("www."):
            host = host[4:]
        return host.strip()
    except Exception:
        return domain_or_url.strip().lower()


def normalize_technology_name(raw_name: str) -> tuple[str, str]:
    """Given a raw technology string, return (canonical_name, category).

    If found in catalog, returns canonical entry name and category.
    Otherwise, returns cleaned title-cased name and category 'other'.
    """
    clean_str = raw_name.strip()
    entry = lookup_technology(clean_str)
    if entry:
        return entry.name, entry.category
    # Clean fallback
    canonical = clean_str.title()
    return canonical, "other"


def extract_technologies_from_text(text: str) -> list[tuple[str, str, str]]:
    """Scan text and extract mentions of catalog technologies.

    Returns list of tuples: (canonical_name, category, excerpt)
    """
    if not text:
        return []

    clean_text = text.replace("\x00", "")
    found: dict[str, tuple[str, str, str]] = {}
    for pattern, canonical_name, category in _KEYWORD_PATTERNS:
        if canonical_name in found:
            continue
        match = pattern.search(clean_text)
        if match:
            start = max(0, match.start() - 50)
            end = min(len(clean_text), match.end() + 50)
            excerpt = clean_text[start:end].strip().replace("\n", " ").replace("\x00", "")
            found[canonical_name] = (canonical_name, category, excerpt)

    return list(found.values())
