"""Deterministic, evidence-based resume/job matching."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings


def normalize_skill(value: str) -> str:
    """Normalize common spelling and punctuation differences before comparison."""

    normalized = value.casefold().strip()
    aliases = {
        "javascript": "js",
        "java script": "js",
        "typescript": "ts",
        "react.js": "react",
        "reactjs": "react",
        "node.js": "node",
        "nodejs": "node",
        "c++": "cpp",
        "c#": "csharp",
    }
    normalized = aliases.get(normalized, normalized)
    normalized = re.sub(r"[^a-z0-9+#]+", " ", normalized)
    return normalized.strip()


def _matches(candidate: str, requirement: str) -> bool:
    candidate_normalized = normalize_skill(candidate)
    requirement_normalized = normalize_skill(requirement)
    if not candidate_normalized or not requirement_normalized:
        return False
    if candidate_normalized == requirement_normalized:
        return True
    # Treat versions such as "python 3" as evidence for "python", but do not
    # let "java" accidentally match "javascript".
    return (
        candidate_normalized.startswith(requirement_normalized + " ")
        or requirement_normalized.startswith(candidate_normalized + " ")
    )


def _matching_skills(job_skills: list[str], resume_skills: list[str]) -> list[str]:
    return [
        skill
        for skill in job_skills
        if any(_matches(resume_skill, skill) for resume_skill in resume_skills)
    ]


def _missing_skills(job_skills: list[str], resume_skills: list[str]) -> list[str]:
    return [
        skill
        for skill in job_skills
        if not any(_matches(resume_skill, skill) for resume_skill in resume_skills)
    ]


def _education_match(job_requirements: list[str], resume_education: list[str]) -> bool | None:
    if not job_requirements or not resume_education:
        return None
    normalized_education = [normalize_skill(value) for value in resume_education]
    return all(
        any(
            requirement_normalized in education
            or education in requirement_normalized
            for education in normalized_education
        )
        for requirement_normalized in map(normalize_skill, job_requirements)
    )


def calculate_match(job: Any, resume: Any) -> dict[str, Any]:
    """Return a transparent score; unknown requirements are excluded, not failed."""

    resume_skills = list(dict.fromkeys(resume.skills))
    required = list(dict.fromkeys(job.required_skills))
    preferred = list(dict.fromkeys(job.preferred_skills))
    matching_required = _matching_skills(required, resume_skills)
    matching_preferred = _matching_skills(preferred, resume_skills)
    missing_required = _missing_skills(required, resume_skills)
    missing_preferred = _missing_skills(preferred, resume_skills)

    factors: list[dict[str, Any]] = []
    weighted_total = 0.0
    available_weight = 0.0

    required_weight = float(
        getattr(settings, "RESUME_ANALYSIS_REQUIRED_SKILLS_WEIGHT", 0.55)
    )
    preferred_weight = float(
        getattr(settings, "RESUME_ANALYSIS_PREFERRED_SKILLS_WEIGHT", 0.15)
    )
    experience_weight = float(
        getattr(settings, "RESUME_ANALYSIS_EXPERIENCE_WEIGHT", 0.15)
    )
    education_weight = float(
        getattr(settings, "RESUME_ANALYSIS_EDUCATION_WEIGHT", 0.15)
    )

    if required:
        value = len(matching_required) / len(required)
        factors.append({"name": "Required skills", "score": round(value * 100, 2), "weight": required_weight})
        weighted_total += value * required_weight
        available_weight += required_weight
    if preferred:
        value = len(matching_preferred) / len(preferred)
        factors.append({"name": "Preferred skills", "score": round(value * 100, 2), "weight": preferred_weight})
        weighted_total += value * preferred_weight
        available_weight += preferred_weight

    experience_met: bool | None = None
    if job.minimum_experience is not None and resume.total_experience_years is not None:
        experience_met = resume.total_experience_years >= job.minimum_experience
        value = 1.0 if experience_met else 0.0
        factors.append({"name": "Experience", "score": value * 100, "weight": experience_weight})
        weighted_total += value * experience_weight
        available_weight += experience_weight

    education_met = _education_match(job.education_requirement, resume.education)
    if education_met is not None:
        value = 1.0 if education_met else 0.0
        factors.append({"name": "Education", "score": value * 100, "weight": education_weight})
        weighted_total += value * education_weight
        available_weight += education_weight

    score = round((weighted_total / available_weight * 100) if available_weight else 0.0, 2)
    score = max(0.0, min(100.0, score))

    return {
        "score": score,
        "matching_skills": matching_required + matching_preferred,
        "missing_skills": missing_required + missing_preferred,
        "experience_met": experience_met,
        "education_met": education_met,
        "score_factors": factors,
        "missing_required_skills": missing_required,
        "missing_preferred_skills": missing_preferred,
    }
