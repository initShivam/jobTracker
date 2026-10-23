"""Deterministic, explainable resume/job matching.

The LLM extracts evidence, but it does not decide the score.  This module
keeps the scoring rules deliberately boring: requirements are canonicalized,
evidence is collected from the whole structured resume, and each applicable
component contributes according to a configured weight.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from django.conf import settings


# These are deliberately explicit aliases rather than fuzzy matching.  A
# taxonomy can grow over time, but unrelated technologies must not match just
# because one name is a substring of another (for example, Java/JavaScript).
SKILL_ALIASES = {
    "js": "javascript",
    "java script": "javascript",
    "javascript": "javascript",
    "postgres": "postgresql",
    "postgre sql": "postgresql",
    "postgresql": "postgresql",
    "ml": "machine learning",
    "machine learning": "machine learning",
    "ai": "artificial intelligence",
    "artificial intelligence": "artificial intelligence",
    "nlp": "natural language processing",
    "natural language processing": "natural language processing",
    "llm": "large language model",
    "llms": "large language model",
    "large language model": "large language model",
    "large language models": "large language model",
    "rag": "retrieval augmented generation",
    "retrieval augmented generation": "retrieval augmented generation",
    "drf": "django rest framework",
    "django rest framework": "django rest framework",
    "react js": "react",
    "reactjs": "react",
    "react": "react",
    "node js": "node",
    "nodejs": "node",
    "node": "node",
    "c plus plus": "cpp",
    "c++": "cpp",
    "cpp": "cpp",
    "c sharp": "csharp",
    "c#": "csharp",
    "csharp": "csharp",
}

# Composite LLM extractions such as "NumPy, Pandas, Scikit-learn, TensorFlow
# or PyTorch" are not one skill.  This small vocabulary lets the deterministic
# matcher score the named atomic technologies without treating arbitrary words
# in a job description as requirements.
KNOWN_SKILL_TERMS = (
    "software development life cycle",
    "object oriented programming",
    "retrieval augmented generation",
    "django rest framework",
    "ai",
    "artificial intelligence",
    "machine learning",
    "large language models",
    "large language model",
    "prompt engineering",
    "software development",
    "data visualization",
    "data analysis",
    "analytical thinking",
    "third party services",
    "automated testing",
    "vector databases",
    "vector database",
    "openai apis",
    "google cloud",
    "scikit learn",
    "tensorflow",
    "pytorch",
    "numpy",
    "pandas",
    "postgresql",
    "mysql",
    "mongodb",
    "javascript",
    "python",
    "django",
    "docker",
    "github",
    "langchain",
    "llamaindex",
    "rest apis",
    "rest api",
    "data structures",
    "algorithms",
    "version control",
    "communication",
    "teamwork",
    "debugging",
    "excel",
    "power bi",
    "sql",
    "java",
    "c++",
    "aws",
    "azure",
    "agile",
    "scrum",
    "git",
)

SKILL_TERM_LABELS = {
    "python": "Python",
    "java": "Java",
    "javascript": "JavaScript",
    "sql": "SQL",
    "c++": "C++",
    "postgresql": "PostgreSQL",
    "numpy": "NumPy",
    "pandas": "Pandas",
    "tensorflow": "TensorFlow",
    "pytorch": "PyTorch",
    "mongodb": "MongoDB",
    "mysql": "MySQL",
    "django rest framework": "Django REST Framework",
    "power bi": "Power BI",
    "github": "GitHub",
    "git": "Git",
    "aws": "AWS",
    "openai apis": "OpenAI APIs",
    "large language models": "Large Language Models",
    "rest api": "REST APIs",
    "rest apis": "REST APIs",
    "scikit learn": "Scikit-learn",
}


def normalize_skill(value: str) -> str:
    """Return a canonical skill name without applying fuzzy substring rules."""

    if not isinstance(value, str):
        return ""
    normalized = value.casefold().strip()
    # Treat punctuation used as separators consistently.  Keep + and # so C++
    # and C# can still be canonicalized explicitly below.
    normalized = normalized.replace("&", " and ")
    normalized = re.sub(r"[./_\-]+", " ", normalized)
    normalized = re.sub(r"[^a-z0-9+#]+", " ", normalized)
    normalized = " ".join(normalized.split())
    return SKILL_ALIASES.get(normalized, normalized)


def _is_version_suffix(value: str) -> bool:
    """Allow ``Python 3`` to satisfy ``Python`` but not ``Python Web``."""

    tokens = value.split()
    return bool(tokens) and all(re.fullmatch(r"v?\d+|x", token) for token in tokens)


def _matches(candidate: str, requirement: str) -> bool:
    candidate_normalized = normalize_skill(candidate)
    requirement_normalized = normalize_skill(requirement)
    if not candidate_normalized or not requirement_normalized:
        return False
    if candidate_normalized == requirement_normalized:
        return True

    # A versioned candidate is evidence for the unversioned requirement.  Do
    # not use general ``in`` or two-way prefix matching: Java must not satisfy
    # JavaScript, and AWS must not satisfy AWS Lambda.
    prefix = requirement_normalized + " "
    return candidate_normalized.startswith(prefix) and _is_version_suffix(
        candidate_normalized[len(prefix) :]
    )


def _unique_skill_entries(skills: list[str]) -> list[tuple[str, str]]:
    """Keep the first display label for each canonical skill."""

    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for skill in skills or []:
        if not isinstance(skill, str):
            continue
        display = skill.strip()
        canonical = normalize_skill(display)
        if canonical and canonical not in seen:
            entries.append((display, canonical))
            seen.add(canonical)
    return entries


def _requirement_search_text(value: str) -> str:
    text = value.casefold().replace("&", " and ")
    text = re.sub(r"[./_\-]+", " ", text)
    text = re.sub(r"[^a-z0-9+#]+", " ", text)
    return " ".join(text.split())


def _expand_skill_requirements(skills: list[str]) -> list[tuple[str, tuple[str, ...]]]:
    """Expand explicit technology lists while retaining unstructured items.

    The tuple's second item contains one or more canonical alternatives.  The
    current extractor commonly returns a single list item for a comma-separated
    sentence; scoring that sentence as one indivisible skill is the source of
    severe under-counting in the existing analysis history.
    """

    entries: list[tuple[str, tuple[str, ...]]] = []
    seen: set[tuple[str, ...]] = set()
    for raw in skills or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        search_text = _requirement_search_text(raw)
        found: list[tuple[str, str, str]] = []
        for term in KNOWN_SKILL_TERMS:
            if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", search_text):
                canonical = normalize_skill(term)
                if canonical and canonical not in {item[2] for item in found}:
                    label = SKILL_TERM_LABELS.get(term, term.title())
                    found.append((term, label, canonical))
        # Prefer a phrase such as Django REST Framework over the nested
        # generic Django term, while retaining the original job-text order.
        found = [
            item
            for item in found
            if not any(
                item[2] != other[2]
                and re.search(r"(?<![a-z0-9])" + re.escape(item[2]) + r"(?![a-z0-9])", other[2])
                for other in found
            )
        ]
        found.sort(key=lambda item: search_text.find(item[0]))
        if not found:
            found = [(raw.strip(), normalize_skill(raw))]
        for item in found:
            if len(item) == 3:
                _, label, canonical = item
            else:
                label, canonical = item
            key = (canonical,)
            if canonical and key not in seen:
                entries.append((label, key))
                seen.add(key)
    return entries


def _resume_skill_values(resume: Any) -> list[str]:
    """Collect explicit skills from top-level, experience, and project data."""

    values = list(getattr(resume, "skills", None) or [])
    for experience in getattr(resume, "experiences", None) or []:
        values.extend(getattr(experience, "skills_used", None) or [])
    for project in getattr(resume, "projects", None) or []:
        values.extend(getattr(project, "skills_used", None) or [])
    return values


def _resume_skill_evidence_available(resume: Any, values: list[str]) -> bool:
    """Distinguish an explicitly empty extraction from a missing field.

    Pydantic exposes ``model_fields_set``.  If an upstream response omitted the
    skills field entirely and supplied no project/experience skill evidence,
    the score must say that it is unevaluable rather than silently scoring it
    as a failed skill match.
    """

    if any(isinstance(value, str) and value.strip() for value in values):
        return True
    fields_set = getattr(resume, "model_fields_set", set())
    if "skills" in fields_set:
        return True
    for collection_name in ("experiences", "projects"):
        if collection_name not in fields_set:
            continue
        for item in getattr(resume, collection_name, None) or []:
            if getattr(item, "skills_used", None):
                return True
    return False


def _requirement_matches(
    candidate: str, requirement: tuple[str, tuple[str, ...]]
) -> bool:
    return any(_matches(candidate, alternative) for alternative in requirement[1])


def _matched_and_missing(
    job_skills: list[tuple[str, tuple[str, ...]]],
    resume_skills: list[tuple[str, str]],
) -> tuple[list[str], list[str]]:
    matching: list[str] = []
    missing: list[str] = []
    for display, _ in job_skills:
        requirement = (display, _)
        if any(_requirement_matches(candidate, requirement) for candidate, _ in resume_skills):
            matching.append(display)
        else:
            missing.append(display)
    return matching, missing


def _normalise_education(value: str) -> str:
    if not isinstance(value, str):
        return ""
    text = value.casefold().replace("&", " and ")
    replacements = (
        (r"\bb\s*\.??\s*tech\b", " bachelor technology "),
        (r"\bb\s*\.??\s*e\b", " bachelor engineering "),
        (r"\bb\s*\.??\s*sc\b", " bachelor science "),
        (r"\bb\s*\.??\s*s\b", " bachelor science "),
        (r"\bm\s*\.??\s*tech\b", " master technology "),
        (r"\bm\s*\.??\s*e\b", " master engineering "),
        (r"\bm\s*\.??\s*sc\b", " master science "),
        (r"\bm\s*\.??\s*s\b", " master science "),
        (r"\bbachelors?\b", " bachelor "),
        (r"\bmasters?\b", " master "),
        (r"\bcomputer\s+science\b|\bcs\b", " computer science "),
        (r"\binformation\s+technology\b", " information technology "),
        (r"\bsoftware\s+engineering\b", " software engineering "),
    )
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _education_level(value: str) -> int | None:
    normalized = _normalise_education(value)
    if any(token in normalized.split() for token in ("doctorate", "doctoral", "phd")):
        return 3
    if "master" in normalized.split():
        return 2
    if "bachelor" in normalized.split():
        return 1
    return None


def _education_field(value: str) -> str | None:
    normalized = _normalise_education(value)
    known_fields = (
        "computer science",
        "information technology",
        "software engineering",
        "computer engineering",
        "electrical engineering",
        "mathematics",
        "physics",
        "business administration",
    )
    for field in known_fields:
        if field in normalized:
            return field
    return None


def _education_alternatives(requirement: str) -> list[str]:
    normalized = _normalise_education(requirement)
    # ``equivalent`` and ``related field`` are qualifiers, not degrees that a
    # candidate can satisfy by merely containing the word equivalent.
    normalized = re.sub(r"\bor\s+(equivalent|a related field)\b", "", normalized)
    alternatives = [part.strip() for part in re.split(r"\s+or\s+", normalized)]
    return [part for part in alternatives if part and part != "equivalent"] or [normalized]


def _education_requirement_matches(requirement: str, candidate: str) -> bool:
    candidate_normalized = _normalise_education(candidate)
    if not candidate_normalized:
        return False
    candidate_tokens = set(candidate_normalized.split())
    candidate_level = _education_level(candidate)
    candidate_field = _education_field(candidate)

    for alternative in _education_alternatives(requirement):
        requirement_tokens = set(alternative.split())
        if not requirement_tokens:
            continue
        requirement_level = _education_level(alternative)
        requirement_field = _education_field(alternative)

        if requirement_field and candidate_field != requirement_field:
            continue
        if requirement_level is not None:
            # A higher degree in the same field is an acceptable equivalent;
            # an unrecognizable degree is not enough to claim a match.
            if candidate_level is None or candidate_level < requirement_level:
                continue
            if requirement_field:
                return True
            return True
        if requirement_tokens <= candidate_tokens or candidate_tokens <= requirement_tokens:
            return True
        if requirement_field and candidate_field == requirement_field:
            return True
    return False


def _education_evaluation(
    job_requirements: list[str], resume_education: list[str]
) -> dict[str, Any]:
    requirements = [value for value in job_requirements or [] if isinstance(value, str) and value.strip()]
    education = [value for value in resume_education or [] if isinstance(value, str) and value.strip()]
    if not requirements:
        return {
            "met": None,
            "assessment": "not_applicable",
            "score": None,
            "evidence": "No education requirement was specified.",
        }
    if not education:
        return {
            "met": None,
            "assessment": "unknown",
            "score": None,
            "evidence": "The resume does not provide enough reliable education evidence.",
        }

    # LLMs often return the alternatives in "Computer Science, Information
    # Technology, or a related field" as separate list items.  Those are one
    # education option, not four simultaneous degrees.  Keep genuinely
    # separate requirements (for example a degree plus a certification) as
    # separate groups.
    alternative_markers = (
        "computer science",
        "information technology",
        "artificial intelligence",
        "data science",
        "statistics",
        "related field",
        "equivalent",
    )
    if len(requirements) > 1 and all(
        any(marker in _normalise_education(requirement) for marker in alternative_markers)
        for requirement in requirements
    ):
        requirement_groups = [requirements]
    else:
        requirement_groups = [[requirement] for requirement in requirements]

    matched = [
        group
        for group in requirement_groups
        if any(
            _education_requirement_matches(requirement, item)
            for requirement in group
            for item in education
        )
    ]
    if len(matched) < len(requirement_groups):
        return {
            "met": False,
            "assessment": "does_not_meet",
            "score": round(len(matched) / len(requirement_groups) * 100, 2),
            "evidence": "; ".join(education),
        }

    matching_entries = [
        item
        for item in education
        if any(
            _education_requirement_matches(requirement, item)
            for group in requirement_groups
            for requirement in group
        )
    ]
    def is_ongoing(item: str) -> bool:
        lowered = item.casefold()
        if re.search(r"\b(ongoing|in progress|pursuing|expected|currently|present)\b", lowered):
            return True
        year_range = re.search(r"\b(20\d{2})\s*[-–]\s*(20\d{2})\b", lowered)
        return bool(year_range and int(year_range.group(2)) > date.today().year)

    ongoing = any(is_ongoing(item) for item in matching_entries)
    if ongoing:
        return {
            "met": None,
            "assessment": "ongoing",
            "score": 50.0,
            "evidence": "; ".join(matching_entries),
        }
    return {
        "met": True,
        "assessment": "meets",
        "score": 100.0,
        "evidence": "; ".join(matching_entries),
    }


def _experience_years(resume: Any) -> float | None:
    professional_years = getattr(resume, "professional_experience_years", None)
    if professional_years is not None:
        return float(professional_years)
    total_years = getattr(resume, "total_experience_years", None)
    if total_years is not None:
        return float(total_years)

    # A conservative fallback for older structured responses that contain
    # durations but omitted the aggregate.  Ambiguous date ranges remain
    # unknown rather than being treated as zero.
    total_months = 0
    found_duration = False
    for experience in getattr(resume, "experiences", None) or []:
        duration = getattr(experience, "duration", None) or ""
        years = re.search(r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b", duration.casefold())
        months = re.search(r"(\d+(?:\.\d+)?)\s*(?:months?|mos?)\b", duration.casefold())
        if years or months:
            found_duration = True
            total_months += round(float(years.group(1)) * 12) if years else 0
            total_months += round(float(months.group(1))) if months else 0
    return total_months / 12 if found_duration else None


def _score_weights() -> dict[str, float]:
    configured = {
        "required_skills": float(getattr(settings, "RESUME_ANALYSIS_REQUIRED_SKILLS_WEIGHT", 0.55)),
        "preferred_skills": float(getattr(settings, "RESUME_ANALYSIS_PREFERRED_SKILLS_WEIGHT", 0.15)),
        "experience": float(getattr(settings, "RESUME_ANALYSIS_EXPERIENCE_WEIGHT", 0.15)),
        "education": float(getattr(settings, "RESUME_ANALYSIS_EDUCATION_WEIGHT", 0.15)),
    }
    configured = {key: max(value, 0.0) for key, value in configured.items()}
    total = sum(configured.values())
    if total <= 0:
        return {"required_skills": 0.55, "preferred_skills": 0.15, "experience": 0.15, "education": 0.15}
    return {key: value / total for key, value in configured.items()}


def _factor(
    *,
    name: str,
    key: str,
    score: float | None,
    weight: float,
    status: str,
    matched: list[str] | None = None,
    missing: list[str] | None = None,
    explanation: str = "",
) -> dict[str, Any]:
    return {
        "name": name,
        "key": key,
        "score": round(score, 2) if score is not None else None,
        "weight": round(weight, 4),
        "weight_percent": round(weight * 100, 2),
        "status": status,
        "matched": matched or [],
        "missing": missing or [],
        "explanation": explanation,
    }


def calculate_match(job: Any, resume: Any) -> dict[str, Any]:
    """Calculate a 0-100 match score and retain every scoring decision.

    Formula:

    ``score = sum(component_score * component_weight) /
    sum(weights for components with reliable evidence)``

    A component applies only when the job states that requirement.  Unknown
    resume evidence is excluded from the numeric denominator and reported as
    ``score_confidence`` (evidence coverage), never rendered as a false 0%.
    """

    weights = _score_weights()
    required = _expand_skill_requirements(list(getattr(job, "required_skills", None) or []))
    required_canonical = {
        canonical
        for _, alternatives in required
        for canonical in alternatives
    }
    preferred = [
        entry
        for entry in _expand_skill_requirements(list(getattr(job, "preferred_skills", None) or []))
        if not any(canonical in required_canonical for canonical in entry[1])
        and not re.search(
            r"\b(degree|bachelor|master|phd|education|diploma)\b",
            entry[0].casefold(),
        )
    ]
    resume_skill_entries = _unique_skill_entries(_resume_skill_values(resume))
    skill_evidence_available = _resume_skill_evidence_available(resume, _resume_skill_values(resume))

    factors: list[dict[str, Any]] = []
    weighted_total = 0.0
    evaluated_weight = 0.0
    potential_weight = 0.0

    matching_required: list[str] = []
    missing_required: list[str] = []
    matching_preferred: list[str] = []
    missing_preferred: list[str] = []

    for entries, name, key, weight in (
        (required, "Required skills", "required_skills", weights["required_skills"]),
        (preferred, "Preferred skills", "preferred_skills", weights["preferred_skills"]),
    ):
        if not entries:
            continue
        potential_weight += weight
        if not skill_evidence_available:
            factors.append(
                _factor(
                    name=name,
                    key=key,
                    score=None,
                    weight=weight,
                    status="insufficient_information",
                    explanation="The structured resume response did not provide reliable skill evidence.",
                )
            )
            continue
        matching, missing = _matched_and_missing(entries, resume_skill_entries)
        value = len(matching) / len(entries)
        factors.append(
            _factor(
                name=name,
                key=key,
                score=value * 100,
                weight=weight,
                status="evaluated",
                matched=matching,
                missing=missing,
                explanation=f"{len(matching)} of {len(entries)} stated requirements evidenced.",
            )
        )
        weighted_total += value * weight
        evaluated_weight += weight
        if key == "required_skills":
            matching_required, missing_required = matching, missing
        else:
            matching_preferred, missing_preferred = matching, missing

    minimum_experience = getattr(job, "minimum_experience", None)
    experience_years = _experience_years(resume)
    experience_met: bool | None = None
    if minimum_experience is not None:
        weight = weights["experience"]
        potential_weight += weight
        if experience_years is None:
            factors.append(
                _factor(
                    name="Experience",
                    key="experience",
                    score=None,
                    weight=weight,
                    status="insufficient_information",
                    explanation="The resume does not provide enough reliable duration evidence.",
                )
            )
        else:
            experience_met = experience_years >= float(minimum_experience)
            value = 1.0 if float(minimum_experience) == 0 else min(
                experience_years / float(minimum_experience), 1.0
            )
            factors.append(
                _factor(
                    name="Experience",
                    key="experience",
                    score=value * 100,
                    weight=weight,
                    status="evaluated",
                    explanation=(
                        f"{experience_years:g} years evidenced against a minimum of "
                        f"{float(minimum_experience):g} years."
                    ),
                )
            )
            weighted_total += value * weight
            evaluated_weight += weight

    education_evaluation = _education_evaluation(
        list(getattr(job, "education_requirement", None) or []),
        list(getattr(resume, "education", None) or []),
    )
    education_met = education_evaluation["met"]
    if education_evaluation["assessment"] != "not_applicable":
        weight = weights["education"]
        potential_weight += weight
        if education_evaluation["score"] is None:
            factors.append(
                _factor(
                    name="Education",
                    key="education",
                    score=None,
                    weight=weight,
                    status="insufficient_information",
                    explanation=education_evaluation["evidence"],
                )
            )
        else:
            factors.append(
                _factor(
                    name="Education",
                    key="education",
                    score=education_evaluation["score"],
                    weight=weight,
                    status="evaluated",
                    explanation=education_evaluation["evidence"],
                )
            )
            weighted_total += (education_evaluation["score"] / 100) * weight
            evaluated_weight += weight

    score = (
        round(weighted_total / evaluated_weight * 100, 2)
        if evaluated_weight
        else None
    )
    score_confidence = (
        round(evaluated_weight / potential_weight * 100, 2)
        if potential_weight
        else None
    )
    if score is None:
        score_status = "insufficient_information"
    elif score_confidence is not None and score_confidence < 100:
        score_status = "partial_evidence"
    else:
        score_status = "evaluated"

    matching_skills = list(dict.fromkeys(matching_required + matching_preferred))
    missing_skills = list(dict.fromkeys(missing_required + missing_preferred))
    return {
        "score": score,
        "score_confidence": score_confidence,
        "score_status": score_status,
        "matching_skills": matching_skills,
        "missing_skills": missing_skills,
        "matching_required_skills": matching_required,
        "missing_required_skills": missing_required,
        "matching_preferred_skills": matching_preferred,
        "missing_preferred_skills": missing_preferred,
        "experience_met": experience_met,
        "experience_years": experience_years,
        "education_met": education_met,
        "education_assessment": education_evaluation["assessment"],
        "education_evidence": education_evaluation["evidence"],
        "score_factors": factors,
    }
