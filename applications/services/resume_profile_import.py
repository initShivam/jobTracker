"""Validate factual profile suggestions extracted from an existing resume."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email

from .resume_ai import parse_resume
from .resume_extractor import extract_resume_text


_url_validator = URLValidator(schemes=["http", "https"])


def _valid_url(value: str | None) -> str:
    value = " ".join((value or "").split()).strip().rstrip(".,;)")
    if not value:
        return ""
    if not urlsplit(value).scheme:
        if not re.match(r"^(?:www\.)?[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/|$)", value):
            return ""
        value = "https://" + value
    try:
        _url_validator(value)
    except ValidationError:
        return ""
    return value


def _valid_phone(value: str | None) -> str:
    value = (value or "").strip()
    if not value or not re.fullmatch(r"\+?[\d\s().-]+", value):
        return ""
    digits = re.sub(r"\D", "", value)
    if not 7 <= len(digits) <= 15:
        return ""
    normalized = ("+" if value.lstrip().startswith("+") else "") + digits
    return normalized if len(normalized) <= 15 else digits


def extract_profile_suggestions(resume_file: Any) -> dict[str, Any]:
    """Reuse the established PDF/DOCX extractor and structured resume parser."""
    text = extract_resume_text(resume_file)
    parsed = parse_resume(text)
    data = parsed.model_dump(mode="python")
    name_parts = (data.get("name") or "").strip().split()
    first_name = name_parts[0][:150] if name_parts else ""
    last_name = " ".join(name_parts[1:])[:150] if len(name_parts) > 1 else ""

    email = (data.get("email") or "").strip()
    try:
        validate_email(email)
    except ValidationError:
        email = ""

    portfolio_url = _valid_url(data.get("portfolio_url"))
    personal_website = _valid_url(data.get("personal_website"))
    portfolio = portfolio_url or personal_website
    other_links = []
    known = set()
    for item in (
        data.get("linkedin_url"),
        data.get("github_url"),
        data.get("portfolio_url"),
        data.get("personal_website"),
    ):
        normalized = _valid_url(item)
        if normalized:
            known.add(normalized.casefold())
    if personal_website and personal_website.casefold() not in {portfolio_url.casefold() if portfolio_url else ""}:
        other_links.append(personal_website)
        known.add(personal_website.casefold())
    for item in data.get("other_links") or []:
        normalized = _valid_url(item)
        if normalized and normalized.casefold() not in known and normalized not in other_links:
            other_links.append(normalized)
        if len(other_links) >= 10:
            break

    return {
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "phone_number": _valid_phone(data.get("phone")),
        "address": " ".join((data.get("location") or "").split())[:500],
        "headline": " ".join((data.get("headline") or "").split())[:200],
        "linkedin": _valid_url(data.get("linkedin_url")),
        "github": _valid_url(data.get("github_url")),
        "portfolio": portfolio,
        "other_links": other_links,
    }
