import logging
import re
from typing import Dict, Optional, Tuple
from .email_normalizer import NormalizedEmail

logger = logging.getLogger(__name__)

# Supported Event Types
EVENT_TYPES = [
    "APPLICATION_CONFIRMATION",
    "APPLICATION_SUBMITTED",
    "APPLICATION_UNDER_REVIEW",
    "SHORTLISTED",
    "ASSESSMENT_INVITATION",
    "INTERVIEW_INVITATION",
    "INTERVIEW_UPDATE",
    "REJECTION",
    "OFFER",
    "WITHDRAWAL",
    "APPLICATION_UPDATE",
    "JOB_ALERT",
    "MARKETING",
    "UNRELATED_NOTIFICATION",
    "UNKNOWN",
]

# Patterns that definitively identify newsletters, job recommendations, or promotional mail
JOB_ALERT_SUBJECT_PATTERNS = [
    re.compile(r"\bjobs\s+you\s+may\s+be\s+interested\s+in\b", re.IGNORECASE),
    re.compile(r"\bjobs\s+recommended\s+for\s+you\b", re.IGNORECASE),
    re.compile(r"\bnew\s+jobs\s+matching\b", re.IGNORECASE),
    re.compile(r"\bjob\s+alert\b", re.IGNORECASE),
    re.compile(r"\btop\s+job\s+picks\b", re.IGNORECASE),
    re.compile(r"\brecommended\s+jobs\b", re.IGNORECASE),
    re.compile(r"\bexplore\s+open\s+roles\b", re.IGNORECASE),
    re.compile(r"\bweekly\s+job\s+digest\b", re.IGNORECASE),
    re.compile(r"\bdaily\s+job\s+alert\b", re.IGNORECASE),
]

JOB_ALERT_BODY_PATTERNS = [
    re.compile(r"\bview\s+all\s+\d+\s+new\s+jobs\b", re.IGNORECASE),
    re.compile(r"\bbased\s+on\s+your\s+job\s+search\b", re.IGNORECASE),
    re.compile(r"\bhere\s+are\s+jobs\s+that\s+match\b", re.IGNORECASE),
    re.compile(r"\bsee\s+more\s+jobs\s+like\s+this\b", re.IGNORECASE),
]

MARKETING_PATTERNS = [
    re.compile(r"\bunsubscribe\s+from\s+these\s+marketing\b", re.IGNORECASE),
    re.compile(r"\bnewsletter\b", re.IGNORECASE),
    re.compile(r"\bwebinar\b", re.IGNORECASE),
    re.compile(r"\bdiscount\b", re.IGNORECASE),
    re.compile(r"\bblack\s+friday\b", re.IGNORECASE),
]

# Unrelated platform notifications (LinkedIn network updates, profile views, connection requests)
UNRELATED_NOTIFICATION_PATTERNS = [
    re.compile(r"\b(?:who\s+)?viewed\s+your\s+profile\b", re.IGNORECASE),
    re.compile(r"\binvitation\s+to\s+connect\b", re.IGNORECASE),
    re.compile(r"\binvited\s+you\s+to\s+connect\b", re.IGNORECASE),
    re.compile(r"\bpeople\s+you\s+may\s+know\b", re.IGNORECASE),
    re.compile(r"\bcelebrate\s+.*\s+work\s+anniversary\b", re.IGNORECASE),
    re.compile(r"\bcongratulate\s+.*\s+on\b", re.IGNORECASE),
    re.compile(r"\bjoin\s+your\s+network\b", re.IGNORECASE),
    re.compile(r"\bnew\s+message\s+from\b", re.IGNORECASE),
    re.compile(r"\bsecurity\s+alert\b", re.IGNORECASE),
    re.compile(r"\bverify\s+your\s+email\b", re.IGNORECASE),
]

CONFIRMATION_PATTERNS = [
    re.compile(r"\bthank\s+you\s+for\s+(?:your\s+application|applying|submitting\s+your\s+application)\b", re.IGNORECASE),
    re.compile(r"\byour\s+application\s+(?:was\s+sent|has\s+been\s+sent|is\s+sent|was\s+submitted|has\s+been\s+submitted|was\s+received|has\s+been\s+received|was\s+delivered|was\s+successful)\b", re.IGNORECASE),
    re.compile(r"\byour\s+application\s+to\s+[A-Za-z0-9\s.,&'-]+?\s+was\s+successful\b", re.IGNORECASE),
    re.compile(r"\b(?:we\s+have|we've|we)\s+received\s+your\s+application\b", re.IGNORECASE),
    re.compile(r"\bapplication\s+(?:was\s+sent|has\s+been\s+sent|sent|submitted|received|confirmation|confirmed|acknowledged)\b", re.IGNORECASE),
    re.compile(r"\b(?:you\s+)?successfully\s+applied\s+(?:for|to)\b", re.IGNORECASE),
    re.compile(r"\byou(?:'ve|\s+have)?\s+applied\s+(?:for|to)\b", re.IGNORECASE),
    re.compile(r"\bconfirmation\s+of\s+your\s+application\b", re.IGNORECASE),
    re.compile(r"\bapplication\s+for\s+[A-Za-z0-9\s.,&'-]+?\s+submitted\b", re.IGNORECASE),
]

INTERVIEW_PATTERNS = [
    re.compile(r"\binvitation\s+to\s+interview\b", re.IGNORECASE),
    re.compile(r"\binterview\s+invitation\b", re.IGNORECASE),
    re.compile(r"\bschedule\s+your\s+(?:interview|call|discussion)\b", re.IGNORECASE),
    re.compile(r"\bwe(?:'d|\s+would)\s+like\s+to\s+invite\s+you\s+to\s+(?:an?\s+)?interview\b", re.IGNORECASE),
    re.compile(r"\binterview\s+confirmed\b", re.IGNORECASE),
    re.compile(r"\binterview\s+details\b", re.IGNORECASE),
]

ASSESSMENT_PATTERNS = [
    re.compile(r"\bonline\s+assessment\b", re.IGNORECASE),
    re.compile(r"\bcoding\s+challenge\b", re.IGNORECASE),
    re.compile(r"\bhackerrank\b", re.IGNORECASE),
    re.compile(r"\bcodility\b", re.IGNORECASE),
    re.compile(r"\bcomplete\s+the\s+(?:technical\s+)?assessment\b", re.IGNORECASE),
]

REJECTION_PATTERNS = [
    re.compile(r"\bunfortunately,?\s+we\s+(?:are\s+unable|will\s+not\s+be\s+moving\s+forward|have\s+decided\s+not\s+to\s+move\s+forward)\b", re.IGNORECASE),
    re.compile(r"\bwe\s+will\s+not\s+be\s+progressing\s+your\s+application\b", re.IGNORECASE),
    re.compile(r"\bother\s+candidates\s+(?:whose\s+experience|who\s+more\s+closely)\b", re.IGNORECASE),
    re.compile(r"\bnot\s+selected\s+for\s+further\s+consideration\b", re.IGNORECASE),
    re.compile(r"\bnot\s+moving\s+forward\b", re.IGNORECASE),
]

OFFER_PATTERNS = [
    re.compile(r"\boffer\s+of\s+employment\b", re.IGNORECASE),
    re.compile(r"\bformal\s+offer\b", re.IGNORECASE),
    re.compile(r"\bpleased\s+to\s+offer\s+you\b", re.IGNORECASE),
    re.compile(r"\bcongratulations\s+on\s+your\s+offer\b", re.IGNORECASE),
]


class RuleBasedClassifier:
    """Fast, deterministic pre-classifier for unambiguous job emails and noise."""

    @classmethod
    def classify(cls, email: NormalizedEmail) -> Tuple[Optional[str], float, str]:
        """Returns (event_type, confidence, reason).

        If ambiguous, returns (None, 0.0, "Ambiguous").
        """
        combined = f"{email.subject}\n{email.snippet}\n{email.clean_text[:2000]}"

        # 1. Job Alert Detection (Highest priority to avoid creating false applications)
        for p in JOB_ALERT_SUBJECT_PATTERNS:
            if p.search(email.subject):
                return "JOB_ALERT", 0.98, "Subject contains a job alert or recommendation digest phrase."

        alert_body_hits = sum(1 for p in JOB_ALERT_BODY_PATTERNS if p.search(combined))
        if alert_body_hits >= 2:
            return "JOB_ALERT", 0.95, "Body contains multiple job recommendation alert phrases."

        # 2. Marketing / Promotional / Unrelated Platform Notifications
        if any(p.search(email.subject) for p in MARKETING_PATTERNS):
            return "MARKETING", 0.95, "Subject contains newsletter or marketing terms."

        if any(p.search(email.subject) for p in UNRELATED_NOTIFICATION_PATTERNS):
            return "UNRELATED_NOTIFICATION", 0.95, "Subject matches non-job platform notification format."

        # 3. Application Confirmation / Submission
        for p in CONFIRMATION_PATTERNS:
            if p.search(email.subject) or p.search(combined[:1000]):
                return "APPLICATION_CONFIRMATION", 0.95, "Reason: The email contains a recognized job application confirmation phrase."

        # 4. Rejection
        for p in REJECTION_PATTERNS:
            if p.search(combined):
                return "REJECTION", 0.94, "Reason: The email contains a recognized job application status update."

        # 5. Interview Invitation
        for p in INTERVIEW_PATTERNS:
            if p.search(email.subject) or p.search(combined[:1000]):
                return "INTERVIEW_INVITATION", 0.92, "Reason: The email contains an interview invitation or schedule notice."

        # 6. Assessment Invitation
        for p in ASSESSMENT_PATTERNS:
            if p.search(email.subject) or p.search(combined[:1000]):
                return "ASSESSMENT_INVITATION", 0.90, "Reason: The email contains an online assessment or technical challenge invitation."

        # 7. Offer
        for p in OFFER_PATTERNS:
            if p.search(email.subject) or p.search(combined[:1000]):
                return "OFFER", 0.95, "Reason: The email contains a formal job offer notice."

        return None, 0.0, "Needs AI classification"
