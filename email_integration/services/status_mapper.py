import logging
from typing import Optional, Tuple
from applications.models import STATUS_CHOICES

logger = logging.getLogger(__name__)

# Rank statuses hierarchically to prevent backwards transitions from out-of-order emails
# Note: Terminal statuses like Rejected and Withdrawn can happen from any state
STATUS_PROGRESSION_RANK = {
    "Applied": 10,
    "Viewed": 20,
    "Shortlisted": 30,
    "Assessment": 40,
    "Interview": 50,
    "HR Round": 60,
    "Technical Round": 70,
    "Offer": 80,
    "Accepted": 90,
    "Rejected": 100,
    "Withdrawn": 100,
}

EVENT_TO_STATUS_MAP = {
    "APPLICATION_CONFIRMATION": "Applied",
    "APPLICATION_SUBMITTED": "Applied",
    "APPLICATION_UNDER_REVIEW": "Shortlisted",
    "SHORTLISTED": "Shortlisted",
    "ASSESSMENT_INVITATION": "Assessment",
    "INTERVIEW_INVITATION": "Interview",
    "INTERVIEW_UPDATE": "Interview",
    "REJECTION": "Rejected",
    "OFFER": "Offer",
    "WITHDRAWAL": "Withdrawn",
}


class StatusMapper:
    """Translates detected email event types into existing JobApplication statuses safely."""

    @classmethod
    def map_event_to_status(cls, event_type: str) -> Optional[str]:
        """Returns the corresponding JobApplication status string, or None if no direct mapping."""
        return EVENT_TO_STATUS_MAP.get(event_type)

    @classmethod
    def should_update_status(
        cls,
        current_status: str,
        new_status: str,
        event_timestamp=None,
        last_event_timestamp=None,
    ) -> Tuple[bool, str]:
        """Determines if current_status should transition to new_status safely.

        Returns (can_update, reason).
        """
        if not new_status or current_status == new_status:
            return False, "Status is identical"

        # Out-of-order check
        if event_timestamp and last_event_timestamp and event_timestamp < last_event_timestamp:
            return False, "Email timestamp is older than last recorded application event"

        # Terminal statuses accepted/withdrawn/rejected should not transition to earlier stages
        if current_status in ("Accepted", "Withdrawn") and new_status not in ("Withdrawn",):
            return False, f"Application is already in terminal state '{current_status}'"

        current_rank = STATUS_PROGRESSION_RANK.get(current_status, 0)
        new_rank = STATUS_PROGRESSION_RANK.get(new_status, 0)

        # Allow rejection or withdrawal at any stage
        if new_status in ("Rejected", "Withdrawn"):
            return True, f"Transitioning to terminal state '{new_status}'"

        # Do not downgrade status
        if new_rank < current_rank:
            return False, f"Cannot downgrade application status from '{current_status}' to '{new_status}'"

        return True, f"Valid status transition from '{current_status}' to '{new_status}'"
