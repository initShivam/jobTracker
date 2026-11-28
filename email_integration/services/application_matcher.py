import logging
import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple
from django.contrib.auth.models import User
from applications.models import JobApplication
from email_integration.models import JobApplicationEmailEvent, ProcessedEmail

logger = logging.getLogger(__name__)

MATCH_THRESHOLD_HIGH = 0.60
MATCH_THRESHOLD_AMBIGUOUS = 0.35


def normalize_string(val: Optional[str]) -> str:
    """Normalize strings for fuzzy comparison."""
    if not val:
        return ""
    val = val.lower().strip()
    # Strip common corporate suffixes
    val = re.sub(r"\b(inc|incorporated|llc|corp|corporation|ltd|limited|co|technologies|solutions|group|services)\b\.?", "", val)
    val = re.sub(r"[^\w\s]", "", val)
    return re.sub(r"\s+", " ", val).strip()


def string_similarity(a: str, b: str) -> float:
    """Return similarity ratio between 0.0 and 1.0."""
    na = normalize_string(a)
    nb = normalize_string(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.85
    return SequenceMatcher(None, na, nb).ratio()


class ApplicationMatcher:
    """Matches an incoming email event to an existing JobApplication or determines new application."""

    @classmethod
    def match(
        cls,
        user: User,
        extracted: Dict[str, Any],
        email: Any,  # NormalizedEmail
    ) -> Tuple[Optional[JobApplication], str, float, List[Dict[str, Any]]]:
        """Returns (matched_application, match_status, score, candidate_scores).

        match_status can be:
        - "high_confidence"
        - "ambiguous"
        - "no_match"
        """
        # Fetch active applications for this user
        applications = list(JobApplication.objects.filter(user=user).prefetch_related("email_events"))
        if not applications:
            return None, "no_match", 0.0, []

        candidate_scores: List[Tuple[JobApplication, float, Dict[str, Any]]] = []

        thread_id = getattr(email, "thread_id", "")
        # Find which application previously received an email in this thread
        thread_app_id = None
        if thread_id:
            prior_event = (
                JobApplicationEmailEvent.objects.filter(
                    application__user=user,
                    processed_email__provider_thread_id=thread_id,
                )
                .select_related("application")
                .first()
            )
            if prior_event:
                thread_app_id = prior_event.application_id

        ext_company = extracted.get("company_name") or ""
        ext_role = extracted.get("job_role") or ""
        ext_ref = extracted.get("application_reference") or ""
        sender_email = getattr(email, "sender_email", "")

        for app in applications:
            score = 0.0
            factors = {}

            # 1. Thread match (strong signal)
            if thread_app_id and app.id == thread_app_id:
                score += 0.45
                factors["thread_match"] = 0.45

            # 2. Company similarity
            comp_sim = string_similarity(app.company, ext_company)
            if comp_sim >= 0.8:
                comp_score = 0.40 * comp_sim
                score += comp_score
                factors["company_match"] = round(comp_score, 2)

            # 3. Role similarity
            role_sim = string_similarity(app.role, ext_role)
            if role_sim >= 0.7:
                role_score = 0.30 * role_sim
                score += role_score
                factors["role_match"] = round(role_score, 2)

            # 4. Recruiter email match
            if sender_email and app.recruiter_email and sender_email.lower() == app.recruiter_email.lower():
                score += 0.15
                factors["recruiter_email_match"] = 0.15

            # 5. Reference ID match in notes
            if ext_ref and ext_ref in app.notes:
                score += 0.50
                factors["reference_match"] = 0.50

            score = min(1.0, score)
            if score > 0.1:
                candidate_scores.append((app, score, factors))

        if not candidate_scores:
            return None, "no_match", 0.0, []

        # Sort descending by score
        candidate_scores.sort(key=lambda x: x[1], reverse=True)
        top_app, top_score, _ = candidate_scores[0]

        # Check for ambiguity with 2nd place
        if len(candidate_scores) > 1:
            second_app, second_score, _ = candidate_scores[1]
            if top_score >= MATCH_THRESHOLD_AMBIGUOUS and (top_score - second_score) < 0.15:
                # Close score between two applications -> Ambiguous!
                return (
                    top_app,
                    "ambiguous",
                    top_score,
                    [{"app_id": a.id, "company": a.company, "role": a.role, "score": s} for a, s, _ in candidate_scores[:3]],
                )

        if top_score >= MATCH_THRESHOLD_HIGH:
            return (
                top_app,
                "high_confidence",
                top_score,
                [{"app_id": a.id, "company": a.company, "role": a.role, "score": s} for a, s, _ in candidate_scores[:3]],
            )
        elif top_score >= MATCH_THRESHOLD_AMBIGUOUS:
            return (
                top_app,
                "ambiguous",
                top_score,
                [{"app_id": a.id, "company": a.company, "role": a.role, "score": s} for a, s, _ in candidate_scores[:3]],
            )

        return None, "no_match", top_score, []
