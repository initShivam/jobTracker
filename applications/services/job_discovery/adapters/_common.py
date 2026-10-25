"""Small parsing helpers shared by the documented provider adapters."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import unescape
import re
from typing import Any


def board_entries(value: str | list[str] | tuple[str, ...]) -> list[tuple[str, str]]:
    """Parse explicit ``board_or_site:Employer name`` configuration entries."""

    entries = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    boards = []
    for entry in entries:
        token, separator, company = str(entry).strip().partition(":")
        token = token.strip()
        company = company.strip()
        if token and separator and company:
            boards.append((token, company))
    return boards


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, (int, float)):
        # Lever documents createdAt as epoch milliseconds.
        try:
            return datetime.fromtimestamp(float(value) / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None


def html_to_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<\s*br\s*/?>", "\n", value, flags=re.IGNORECASE)
    text = re.sub(r"</\s*(p|div|li|h[1-6])\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(unescape(text))
    return " ".join(text.split()).strip()


def location_text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("display_name") or value.get("location")
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def query_matches(query: str, *values: Any) -> bool:
    terms = [term for term in str(query or "").casefold().split() if term]
    if not terms:
        return True
    haystack = " ".join(str(value or "").casefold() for value in values)
    return all(term in haystack for term in terms)


def country_label(country: str) -> str:
    return {
        "in": "india",
        "us": "united states",
        "gb": "united kingdom",
        "ca": "canada",
        "au": "australia",
    }.get(str(country or "").casefold().strip(), str(country or "").casefold().strip())


def country_code_from_location(location: str, country: str) -> str:
    """Return a country code only when the location explicitly names it."""

    location_text_value = str(location or "").casefold()
    country_code = str(country or "").casefold().strip()
    if not location_text_value or not country_code:
        return ""
    label = country_label(country_code)
    if label and label in location_text_value:
        return country_code
    if re.search(rf"(?<![a-z]){re.escape(country_code)}(?![a-z])", location_text_value):
        return country_code
    return ""


def location_matches_country(location: str, country: str) -> bool:
    country_text = country_label(country)
    if not country_text:
        return True
    location_text_value = str(location or "").casefold()
    if not location_text_value:
        return True
    if "remote" in location_text_value or "worldwide" in location_text_value:
        return True
    if len(str(country or "").strip()) == 2:
        return country_text in location_text_value or str(country).casefold() in location_text_value
    return country_text in location_text_value


def salary_bounds(value: Any) -> tuple[Decimal | None, Decimal | None]:
    if isinstance(value, dict):
        return decimal(value.get("min") or value.get("from")), decimal(value.get("max") or value.get("to"))
    numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", str(value or ""))
    parsed = [decimal(number) for number in numbers]
    parsed = [number for number in parsed if number is not None]
    if not parsed:
        return None, None
    return parsed[0], parsed[1] if len(parsed) > 1 else None
