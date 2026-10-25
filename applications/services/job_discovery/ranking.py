"""Preference filtering and stable recommendation ordering."""

from __future__ import annotations

from typing import Any


def _text(value: object) -> str:
    return str(value or "").casefold().strip()


def _contains_any(value: str, terms: list[str]) -> bool:
    return any(term and term in value for term in (_text(item) for item in terms))


def preference_matches_posting(posting: Any, preferences: Any) -> bool:
    title = _text(posting.title)
    location = _text(posting.location)
    country = _text(posting.country)
    description = _text(posting.description)
    company = _text(posting.company_name)
    haystack = " ".join((title, location, description, company))

    target_roles = [item for item in (preferences.target_roles or []) if isinstance(item, str)]
    if target_roles and not _contains_any(title, target_roles):
        return False
    excluded_terms = [item for item in (preferences.excluded_terms or []) if isinstance(item, str)]
    if _contains_any(haystack, excluded_terms):
        return False

    remote_scope = _text(preferences.remote_scope)
    india = country in {"in", "india"} or "india" in location
    if remote_scope == "india" and not india:
        return False
    if remote_scope == "worldwide_remote" and _text(posting.work_mode) != "remote":
        return False
    if (
        remote_scope == "anywhere"
        and not preferences.countries
        and not india
        and _text(posting.work_mode) != "remote"
    ):
        return False

    work_mode = _text(preferences.work_mode)
    if work_mode != "any" and _text(posting.work_mode) != work_mode:
        return False

    countries = [item for item in (preferences.countries or []) if isinstance(item, str)]
    if countries and not _contains_any(country + " " + location, countries):
        return False
    locations = [item for item in (preferences.locations or []) if isinstance(item, str)]
    if locations and not _contains_any(location, locations):
        return False

    employment_types = [item for item in (preferences.employment_types or []) if isinstance(item, str)]
    if employment_types and not _contains_any(_text(posting.employment_type), employment_types):
        return False

    level = _text(preferences.experience_level)
    if level != "any":
        posting_level = _text(posting.experience_level)
        if posting_level and level not in posting_level and not (
            level == "entry" and any(token in posting_level for token in ("junior", "fresher", "graduate"))
        ):
            return False

    if preferences.salary_min is not None and posting.salary_max is not None:
        if posting.salary_max < preferences.salary_min:
            return False
    return True


def recommendation_order_key(recommendation: Any) -> tuple[int, float, object]:
    score = float(recommendation.score) if recommendation.score is not None else -1.0
    return (
        1 if recommendation.hard_disqualified else 0,
        -score,
        recommendation.calculated_at,
    )
