"""Build and reuse structured evidence from the authenticated profile resume."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from django.contrib.auth.models import User
from django.db import transaction

from applications.models import CandidateResumeSnapshot
from applications.services.resume_ai import ResumeAnalysisError, ResumeData, parse_resume
from applications.services.resume_extractor import extract_resume_text


class CandidateEvidenceError(ResumeAnalysisError):
    """The user's saved resume cannot provide reliable matching evidence."""


def _profile_and_bytes(user: User):
    profile = getattr(user, "profile", None)
    if profile is None or not profile.resume:
        raise CandidateEvidenceError(
            "Upload a PDF or DOCX resume to your profile before refreshing job matches."
        )
    try:
        with profile.resume.open("rb") as source:
            content = source.read()
    except (OSError, ValueError) as exc:
        raise CandidateEvidenceError(
            "Your profile resume could not be opened. Upload it again on your profile page."
        ) from exc
    if not content:
        raise CandidateEvidenceError("Your profile resume is empty.")
    return profile, content


def profile_resume_fingerprint(user: User) -> tuple[Any, str]:
    profile, content = _profile_and_bytes(user)
    return profile, hashlib.sha256(content).hexdigest()


def snapshot_is_current(user: User, snapshot: CandidateResumeSnapshot | None) -> bool:
    if snapshot is None or snapshot.status != "ready" or not snapshot.parsed_resume:
        return False
    try:
        profile, fingerprint = profile_resume_fingerprint(user)
    except CandidateEvidenceError:
        return False
    return (
        snapshot.resume_fingerprint == fingerprint
        and snapshot.source_profile_id == profile.pk
    )


@transaction.atomic
def refresh_candidate_snapshot(
    user: User,
    *,
    client: Any = None,
) -> CandidateResumeSnapshot:
    profile, content = _profile_and_bytes(user)
    fingerprint = hashlib.sha256(content).hexdigest()
    try:
        with profile.resume.open("rb") as source:
            resume_text = extract_resume_text(source)
        parsed_resume = parse_resume(resume_text, client=client)
    except CandidateEvidenceError:
        raise
    except Exception as exc:
        snapshot, _ = CandidateResumeSnapshot.objects.update_or_create(
            user=user,
            defaults={
                "source_profile": profile,
                "resume_fingerprint": fingerprint,
                "parsed_resume": {},
                "status": "failed",
                "error_message": "The profile resume could not be converted into matching evidence.",
                "parsed_at": None,
            },
        )
        raise CandidateEvidenceError(snapshot.error_message) from exc

    snapshot, _ = CandidateResumeSnapshot.objects.update_or_create(
        user=user,
        defaults={
            "source_profile": profile,
            "resume_fingerprint": fingerprint,
            "parsed_resume": parsed_resume.model_dump(mode="json"),
            "status": "ready",
            "error_message": "",
            "parsed_at": datetime.now(timezone.utc),
        },
    )
    return snapshot


def get_candidate_snapshot(user: User) -> CandidateResumeSnapshot | None:
    snapshot = CandidateResumeSnapshot.objects.filter(user=user).first()
    return snapshot if snapshot_is_current(user, snapshot) else None


def get_candidate_resume_data(user: User) -> ResumeData:
    snapshot = get_candidate_snapshot(user)
    if snapshot is None:
        raise CandidateEvidenceError(
            "Refresh your profile resume evidence before ranking jobs."
        )
    try:
        return ResumeData.model_validate(snapshot.parsed_resume)
    except Exception as exc:
        raise CandidateEvidenceError(
            "The saved resume evidence is invalid. Refresh it from your profile resume."
        ) from exc
