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
                    f"Parsed resume experience: {resume.total_experience_years:g} years."
                    if resume.total_experience_years is not None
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
    elif match["education_met"] is None:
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
                "assessment": "meets" if match["education_met"] else "does_not_meet",
                "evidence": "; ".join(resume.education),
            }
        )
    return analysis


def run_resume_analysis(
    resume_file: Any,
    job_description: str,
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Run the complete analysis without exposing raw resume text to callers."""

    resume_text = extract_resume_text(resume_file)
    client = client or get_groq_client()
    job = parse_job_description(job_description, client=client)
    resume = parse_resume(resume_text, client=client)
    match = calculate_match(job, resume)
    narrative = generate_narrative(job, resume, match, client=client)

    verdict = narrative.final_verdict.strip()
    if not verdict:
        verdict = (
            f"The estimated evidence match is {match['score']:.0f} out of 100. "
            "Review the score factors and gaps before applying."
        )

    return {
        "parsed_resume": resume.model_dump(mode="json"),
        "parsed_job": job.model_dump(mode="json"),
        "match_score": match["score"],
        "matching_skills": match["matching_skills"],
        "missing_skills": match["missing_skills"],
        "experience_analysis": _experience_analysis(job, resume, narrative, match),
        "education_analysis": _education_analysis(job, resume, narrative, match),
        "project_analysis": _project_analysis(resume, narrative),
        "score_factors": match["score_factors"],
        "improvement_suggestions": narrative.improvement_suggestions,
        "final_verdict": verdict,
    }
