"""Deterministic job recommendation scoring built on Resume Analyzer evidence."""

from __future__ import annotations

from typing import Any

from django.conf import settings

from applications.services.resume_ai import JobRequirements, ResumeData
from applications.services.resume_matching import calculate_match


def job_score_weights() -> dict[str, float]:
    configured = {
        "required_skills": float(getattr(settings, "JOB_MATCHING_REQUIRED_SKILLS_WEIGHT", 0.50)),
        "preferred_skills": float(getattr(settings, "JOB_MATCHING_PREFERRED_SKILLS_WEIGHT", 0.15)),
        "experience": float(getattr(settings, "JOB_MATCHING_EXPERIENCE_WEIGHT", 0.15)),
        "projects": float(getattr(settings, "JOB_MATCHING_PROJECTS_WEIGHT", 0.10)),
        "education": float(getattr(settings, "JOB_MATCHING_EDUCATION_WEIGHT", 0.10)),
    }
    configured = {key: max(value, 0.0) for key, value in configured.items()}
    total = sum(configured.values())
    if total <= 0:
        return {
            "required_skills": 0.50,
            "preferred_skills": 0.15,
            "experience": 0.15,
            "projects": 0.10,
            "education": 0.10,
        }
    return {key: value / total for key, value in configured.items()}


def _factor_by_key(match: dict[str, Any], key: str) -> dict[str, Any] | None:
    return next(
        (factor for factor in match["score_factors"] if factor.get("key") == key),
        None,
    )


def _project_score(
    requirements: JobRequirements,
    resume_payload: dict[str, Any],
) -> tuple[float | None, str]:
    if "projects" not in resume_payload:
        return None, "Project evidence was not provided by the resume extraction."
    projects = resume_payload.get("projects") or []
    if not requirements.required_skills and not requirements.preferred_skills:
        return None, "The job did not provide skills that can be checked against projects."
    project_skills = []
    for project in projects:
        if isinstance(project, dict):
            project_skills.extend(project.get("skills_used") or [])
    if not project_skills:
        return 0.0, "No explicit project skills matched the extracted job requirements."
    project_requirements = JobRequirements(
        required_skills=(requirements.required_skills or []) + (requirements.preferred_skills or [])
    )
    project_resume = ResumeData(skills=project_skills)
    project_match = calculate_match(project_requirements, project_resume)
    if project_match["score"] is None:
        return 0.0, "No explicit project skills matched the extracted job requirements."
    return float(project_match["score"]), (
        f"Project skill evidence covered {len(project_match['matching_required_skills'])} "
        f"of {len(project_requirements.required_skills)} comparable skills."
    )


def match_job_to_resume(
    requirements_payload: dict[str, Any],
    resume_payload: dict[str, Any],
) -> dict[str, Any]:
    """Return a repeatable score, breakdown, and evidence explanation.

    Unknown components are excluded from the denominator and listed as
    unverified. Explicit failures remain evaluated zeroes and can be used by
    ranking to keep hard-disqualified jobs below otherwise suitable results.
    """

    requirements = JobRequirements.model_validate(requirements_payload or {})
    resume = ResumeData.model_validate(resume_payload or {})
    base_match = calculate_match(requirements, resume)
    weights = job_score_weights()
    components: list[tuple[str, float | None, str, str]] = []
    for key, label in (
        ("required_skills", "Required skills"),
        ("preferred_skills", "Preferred skills"),
        ("experience", "Experience"),
        ("education", "Education"),
    ):
        factor = _factor_by_key(base_match, key)
        if factor is not None:
            components.append((key, factor.get("score"), factor.get("status", "unknown"), label))
    project_score, project_explanation = _project_score(requirements, resume_payload or {})
    project_applicable = bool(
        requirements.required_skills
        or requirements.preferred_skills
    )
    if project_applicable:
        components.append(("projects", project_score, "evaluated" if project_score is not None else "insufficient_information", "Projects"))

    weighted_total = 0.0
    evaluated_weight = 0.0
    potential_weight = 0.0
    breakdown: dict[str, dict[str, Any]] = {}
    unverified: list[str] = []
    for key, component_score, status, label in components:
        weight = weights[key]
        potential_weight += weight
        if component_score is None:
            unverified.append(label)
        else:
            contribution = float(component_score) * weight
            weighted_total += contribution
            evaluated_weight += weight
        breakdown[key] = {
            "score": round(float(component_score), 2) if component_score is not None else None,
            "weight": round(weight, 4),
            "weight_percent": round(weight * 100, 2),
            "contribution": round(float(component_score) * weight, 2) if component_score is not None else None,
            "status": status,
        }
    score = round(weighted_total / evaluated_weight, 2) if evaluated_weight else None
    confidence = round(evaluated_weight / potential_weight * 100, 2) if potential_weight else None
    hard_failures: list[str] = []
    required_factor = _factor_by_key(base_match, "required_skills")
    if required_factor and required_factor.get("status") == "evaluated" and required_factor.get("score") == 0:
        hard_failures.append("No required skills were evidenced.")
    if base_match.get("experience_met") is False:
        hard_failures.append("The minimum experience requirement was not met.")
    if base_match.get("education_met") is False:
        hard_failures.append("The stated education requirement was not met.")

    matched_skills = list(base_match.get("matching_skills") or [])
    missing_skills = list(base_match.get("missing_skills") or [])
    if matched_skills:
        explanation = "Evidence supports: " + ", ".join(matched_skills) + "."
    else:
        explanation = "No direct skill matches were evidenced in the structured resume data."
    if missing_skills:
        explanation += " Not evidenced: " + ", ".join(missing_skills) + "."
    if unverified:
        explanation += " Unverified: " + ", ".join(unverified) + "."
    if project_explanation and "projects" in breakdown:
        explanation += " " + project_explanation
    if hard_failures:
        explanation += " Hard requirement warning: " + " ".join(hard_failures)

    return {
        "score": score,
        "score_version": str(getattr(settings, "JOB_MATCHING_SCORE_VERSION", "v1")),
        "score_confidence": confidence,
        "score_status": (
            "insufficient_information"
            if score is None
            else "partial_evidence"
            if confidence is not None and confidence < 100
            else "evaluated"
        ),
        "score_breakdown": {
            "components": breakdown,
            "evaluated_weight": round(evaluated_weight, 4),
            "potential_weight": round(potential_weight, 4),
            "score_confidence": confidence,
        },
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "unverified_requirements": unverified,
        "hard_requirement_failures": hard_failures,
        "explanation": explanation,
        "experience_met": base_match.get("experience_met"),
        "education_met": base_match.get("education_met"),
    }
