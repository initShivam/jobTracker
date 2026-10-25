"""Job requirement extraction with a deterministic, provider-independent fallback."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from django.conf import settings
from django.db import transaction

from applications.models import JobPosting, JobSkillRequirement
from applications.services.resume_ai import (
    AIConfigurationError,
    AIServiceError,
    JobRequirements,
    parse_job_description,
)
from applications.services.resume_matching import (
    KNOWN_SKILL_TERMS,
    SKILL_TERM_LABELS,
    normalize_skill,
)


def _contains_term(text: str, term: str) -> bool:
    return bool(
        re.search(
            r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])",
            text,
            flags=re.IGNORECASE,
        )
    )


def heuristic_requirements(description: str, title: str = "") -> dict[str, Any]:
    """Extract conservative requirements without inventing missing facts."""

    text = f"{title}\n{description}"
    lowered = text.casefold()
    occurrences: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for term in sorted(KNOWN_SKILL_TERMS, key=len, reverse=True):
        if not _contains_term(lowered, term):
            continue
        canonical = normalize_skill(term)
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        position = lowered.find(term)
        surrounding = lowered[max(0, position - 100) : position + len(term) + 100]
        segment_start = max(
            lowered.rfind(".", 0, position),
            lowered.rfind(";", 0, position),
            lowered.rfind("\n", 0, position),
        ) + 1
        segment_end_candidates = [
            index for index in (
                lowered.find(".", position),
                lowered.find(";", position),
                lowered.find("\n", position),
            ) if index >= 0
        ]
        segment_end = min(segment_end_candidates, default=len(lowered))
        segment = lowered[segment_start:segment_end]
        preferred_markers = list(
            re.finditer(
                r"\b(preferred|nice to have|bonus|desirable|plus|optional)\b",
                segment,
            )
        )
        required_markers = list(
            re.finditer(
                r"\b(required|must|essential|need to|minimum|qualifications)\b",
                segment,
            )
        )
        if preferred_markers:
            requirement_type = "preferred"
        elif required_markers:
            requirement_type = "required"
        else:
            preferred_markers = list(
                re.finditer(
                    r"\b(preferred|nice to have|bonus|desirable|plus|optional)\b",
                    surrounding,
                )
            )
            required_markers = list(
                re.finditer(
                    r"\b(required|must|essential|need to|minimum|qualifications)\b",
                    surrounding,
                )
            )
            nearest_preferred = min(
                (abs(marker.start() - min(100, position)) for marker in preferred_markers),
                default=None,
            )
            nearest_required = min(
                (abs(marker.start() - min(100, position)) for marker in required_markers),
                default=None,
            )
            if nearest_preferred is not None and (
                nearest_required is None or nearest_preferred < nearest_required
            ):
                requirement_type = "preferred"
            elif nearest_required is not None:
                requirement_type = "required"
            else:
                requirement_type = "mentioned"
        occurrences.append((position, SKILL_TERM_LABELS.get(term, term.title()), requirement_type))
    occurrences.sort(key=lambda item: item[0])
    required_skills = [label for _, label, kind in occurrences if kind == "required"]
    preferred_skills = [label for _, label, kind in occurrences if kind == "preferred"]
    mentioned_skills = [label for _, label, kind in occurrences if kind == "mentioned"]

    experience_matches = re.findall(
        r"(?<!\d)(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b",
        lowered,
    )
    minimum_experience = min((float(value) for value in experience_matches), default=None)
    education_lines = [
        " ".join(line.split())
        for line in text.splitlines()
        if re.search(r"\b(bachelor|master|phd|doctorate|degree|diploma)\b", line, re.I)
    ]
    education_requirement = education_lines[:3]
    responsibilities = [
        " ".join(sentence.split())
        for sentence in re.split(r"[.!?\n]", description)
        if len(sentence.split()) >= 5
    ][:10]
    return {
        "role": title or None,
        "required_skills": list(dict.fromkeys(required_skills)),
        "preferred_skills": list(dict.fromkeys(preferred_skills)),
        "mentioned_skills": list(dict.fromkeys(mentioned_skills)),
        "minimum_experience": minimum_experience,
        "education_requirement": education_requirement,
        "responsibilities": responsibilities,
        "extraction_method": "deterministic_heuristic",
    }


def _requirements_from_model(model: JobRequirements) -> dict[str, Any]:
    return {
        **model.model_dump(mode="json"),
        "extraction_method": "groq_structured",
    }


def extract_requirements(
    description: str,
    *,
    title: str = "",
    client: Any = None,
) -> dict[str, Any]:
    """Prefer structured AI extraction only when explicitly enabled.

    The deterministic fallback keeps manual refresh useful when no AI key is
    configured and makes provider synchronization independent of a page view.
    """

    if getattr(settings, "JOB_MATCHING_USE_AI_REQUIREMENTS", False):
        try:
            model = parse_job_description(description, client=client)
            return _requirements_from_model(model)
        except (AIConfigurationError, AIServiceError):
            # A provider outage must not discard otherwise usable listings.
            pass
    return heuristic_requirements(description, title)


@transaction.atomic
def save_requirements(posting: JobPosting, requirements: dict[str, Any]) -> None:
    posting.requirements = requirements
    posting.requirements_status = "ready"
    posting.requirements_extracted_at = datetime.now(timezone.utc)
    posting.save(
        update_fields=[
            "requirements",
            "requirements_status",
            "requirements_extracted_at",
            "updated_at",
        ]
    )
    posting.skill_requirements.all().delete()
    rows = []
    for requirement_type, field_name in (
        ("required", "required_skills"),
        ("preferred", "preferred_skills"),
        ("mentioned", "mentioned_skills"),
    ):
        for label in requirements.get(field_name, []) or []:
            if not isinstance(label, str) or not label.strip():
                continue
            rows.append(
                JobSkillRequirement(
                    posting=posting,
                    normalized_skill=normalize_skill(label),
                    original_label=label.strip(),
                    requirement_type=requirement_type,
                )
            )
    JobSkillRequirement.objects.bulk_create(rows, ignore_conflicts=True)


def ensure_requirements(posting: JobPosting, *, client: Any = None) -> dict[str, Any]:
    if posting.requirements_status == "ready" and posting.requirements:
        return posting.requirements
    requirements = extract_requirements(
        posting.description,
        title=posting.title,
        client=client,
    )
    save_requirements(posting, requirements)
    return requirements
