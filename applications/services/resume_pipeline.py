"""Orchestrate extraction, Groq parsing, deterministic scoring, and explanations."""

from __future__ import annotations

from typing import Any

from .resume_ai import (
    AnalysisNarrative,
    JobRequirements,
    ResumeData,
    ResumeAnalysisError,
    generate_narrative,
    parse_job_description,
    parse_resume,
    get_groq_client,
)
from .resume_extractor import extract_resume_text
from .resume_matching import calculate_match, normalize_skill


def _project_analysis(resume: ResumeData, narrative: AnalysisNarrative) -> list[dict[str, Any]]:
    narrative_by_name = {
        normalize_skill(item.name or ""): item
        for item in narrative.project_insights
        if item.name
    }
    projects = []
    for project in resume.projects:
        key = normalize_skill(project.name or "")
        insight = narrative_by_name.get(key)
        projects.append(
            {
                "name": project.name,
                "description": project.description,
                "skills_used": project.skills_used,
                "relevance": (
                    insight.relevance
                    if insight and insight.relevance
                    else "Relevance to this role was not determined from the available evidence."
                ),
                "evidence": insight.evidence if insight else "",
            }
        )
    return projects


def _experience_analysis(
    job: JobRequirements,
    resume: ResumeData,
    narrative: AnalysisNarrative,
    match: dict[str, Any],
) -> dict[str, Any]:
    analysis = narrative.experience_analysis.model_dump(mode="json")
    if job.minimum_experience is None:
        analysis.update(
            {
                "requirement": None,
                "assessment": "unknown",
                "evidence": analysis.get("evidence") or "No minimum experience requirement was specified.",
            }
        )
    elif match["experience_met"] is None:
        analysis.update(
            {
                "requirement": f"At least {job.minimum_experience:g} years",
                "assessment": "unknown",
                "evidence": "The resume does not provide enough reliable experience evidence.",
            }
        )
    else:
        analysis.update(
            {
                "requirement": f"At least {job.minimum_experience:g} years",
                "assessment": "meets" if match["experience_met"] else "does_not_meet",
                "evidence": (
                    f"Parsed resume experience: {match['experience_years']:g} years."
                    if match["experience_years"] is not None
                    else ""
                ),
            }
        )
    return analysis


def _education_analysis(
    job: JobRequirements,
    resume: ResumeData,
    narrative: AnalysisNarrative,
    match: dict[str, Any],
) -> dict[str, Any]:
    analysis = narrative.education_analysis.model_dump(mode="json")
    if not job.education_requirement:
        analysis.update(
            {
                "requirement": None,
                "assessment": "unknown",
                "evidence": analysis.get("evidence") or "No education requirement was specified.",
            }
        )
    elif match["education_assessment"] == "unknown":
        analysis.update(
            {
                "requirement": "; ".join(job.education_requirement),
                "assessment": "unknown",
                "evidence": "The resume does not provide enough reliable education evidence.",
            }
        )
    else:
        analysis.update(
            {
                "requirement": "; ".join(job.education_requirement),
                "assessment": match["education_assessment"],
                "evidence": match["education_evidence"],
            }
        )
    return analysis


def _deterministic_verdict(job: JobRequirements, match: dict[str, Any]) -> str:
    """Create a verdict that cannot contradict the numeric score or evidence."""

    score = match["score"]
    if score is None:
        return (
            "Insufficient information to calculate a reliable numeric match score. "
            "The structured resume evidence did not cover the stated requirements. "
            "Review the extracted data or retry the analysis with a readable, complete resume."
        )

    if score >= 80:
        level = "strong evidence of alignment"
    elif score >= 60:
        level = "substantial but incomplete evidence of alignment"
    elif score >= 40:
        level = "partial evidence of alignment"
    else:
        level = "limited evidence of alignment"

    details = [f"The evidence-based match score is {score:.2f} out of 100, indicating {level}."]
    required_factor = next(
        (
            factor
            for factor in match["score_factors"]
            if factor["key"] == "required_skills"
        ),
        None,
    )
    if match["missing_required_skills"]:
        details.append(
            "Required skills not evidenced: "
            + ", ".join(match["missing_required_skills"])
            + "."
        )
    elif required_factor and required_factor["status"] == "evaluated" and job.required_skills:
        details.append("All stated required skills were evidenced in the structured resume data.")

    unknown = [
        factor["name"]
        for factor in match["score_factors"]
        if factor["status"] == "insufficient_information"
    ]
    if unknown:
        details.append(
            "Not reliably evaluated: "
            + ", ".join(unknown)
            + "; missing evidence is not proof that the candidate lacks those qualifications."
        )
    if match["score_confidence"] is not None and match["score_confidence"] < 100:
        details.append(
            f"Evidence coverage for applicable components was {match['score_confidence']:.2f}%."
        )
    return " ".join(details)


def _improvement_suggestions(
    narrative: AnalysisNarrative, match: dict[str, Any]
) -> list[str]:
    suggestions = list(narrative.improvement_suggestions)
    if match["missing_required_skills"]:
        suggestions.append(
            "If you have experience with the missing required skills, name that evidence "
            "explicitly in the skills, experience, or project sections."
        )
    for factor in match["score_factors"]:
        if factor["status"] == "insufficient_information":
            suggestions.append(
                f"Add clear, verifiable {factor['name'].lower()} evidence if it applies to you."
            )
    # Keep the result concise while preserving order.
    return list(dict.fromkeys(item.strip() for item in suggestions if item and item.strip()))


def run_resume_analysis(
    resume_file: Any,
    job_description: str,
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Run the complete analysis without exposing raw resume text to callers."""

    resume_text = extract_resume_text(resume_file)
    if client is None:
        try:
            client = get_groq_client()
        except Exception:
            client = None
    job = parse_job_description(job_description, client=client)
    resume = parse_resume(resume_text, client=client)
    match = calculate_match(job, resume)
    narrative = generate_narrative(job, resume, match, client=client)

    verdict = _deterministic_verdict(job, match)

    return {
        "parsed_resume": resume.model_dump(mode="json"),
        "parsed_job": job.model_dump(mode="json"),
        "match_score": match["score"],
        "score_confidence": match["score_confidence"],
        "score_status": match["score_status"],
        "matching_skills": match["matching_skills"],
        "missing_skills": match["missing_skills"],
        "experience_analysis": _experience_analysis(job, resume, narrative, match),
        "education_analysis": _education_analysis(job, resume, narrative, match),
        "project_analysis": _project_analysis(resume, narrative),
        "score_factors": match["score_factors"],
        "improvement_suggestions": _improvement_suggestions(narrative, match),
        "final_verdict": verdict,
    }
