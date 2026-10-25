"""Explicit public ATS board verification, separate from job synchronization.

There is no universal Greenhouse endpoint that maps arbitrary companies to
board tokens. This module therefore verifies a board URL or slug supplied by a
person or deployment configuration; it never guesses a token, writes jobs, or
updates the Django database.
"""

from __future__ import annotations

from dataclasses import dataclass
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from typing import Any

import requests


SUPPORTED_ATS = {"greenhouse", "lever", "ashby"}
_PUBLIC_HOSTS = {
    "greenhouse": "boards.greenhouse.io",
    "lever": "jobs.lever.co",
    "ashby": "jobs.ashbyhq.com",
}


@dataclass(frozen=True)
class BoardCandidate:
    ats: str
    slug: str
    company_name: str = ""
    public_url: str = ""


@dataclass(frozen=True)
class BoardVerification:
    candidate: BoardCandidate
    endpoint: str
    verified: bool
    status_code: int | None = None
    jobs_count: int | None = None
    message: str = ""


def candidate_from_public_url(url: str, *, company_name: str = "") -> BoardCandidate:
    """Convert one explicit public ATS board URL into a verification target."""

    parts = urlsplit(str(url or "").strip())
    if parts.scheme.casefold() not in {"http", "https"}:
        raise ValueError("A board URL must use http or https.")
    hostname = (parts.hostname or "").casefold()
    ats = next((name for name, host in _PUBLIC_HOSTS.items() if hostname == host), None)
    if ats is None:
        raise ValueError(
            "Use an explicit boards.greenhouse.io, jobs.lever.co, or jobs.ashbyhq.com URL."
        )
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        raise ValueError("The public board URL must include a board slug.")
    return BoardCandidate(
        ats=ats,
        slug=segments[0],
        company_name=company_name.strip(),
        public_url=url.strip(),
    )


def _endpoint(candidate: BoardCandidate) -> tuple[str, dict[str, str]]:
    ats = candidate.ats.casefold().strip()
    slug = candidate.slug.strip()
    if ats not in SUPPORTED_ATS or not slug:
        raise ValueError("A supported ATS and non-empty board slug are required.")
    if ats == "greenhouse":
        return (
            f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
            {"content": "true"},
        )
    if ats == "lever":
        return f"https://api.lever.co/v0/postings/{slug}", {"mode": "xml"}
    return (
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
        {"includeCompensation": "true"},
    )


def _payload_count(ats: str, response: Any) -> int:
    if ats == "lever":
        return len(ET.fromstring(response.content).findall(".//job"))
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("The provider response was not an object.")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        raise ValueError("The provider response did not contain a jobs list.")
    return len(jobs)


def verify_board(
    candidate: BoardCandidate,
    *,
    timeout: float = 15,
    session: Any = requests,
) -> BoardVerification:
    """Read one public board endpoint and return verification metadata only."""

    ats = candidate.ats.casefold().strip()
    endpoint, params = _endpoint(candidate)
    try:
        response = session.get(endpoint, params=params, timeout=float(timeout))
    except requests.Timeout:
        return BoardVerification(candidate, endpoint, False, message="request timed out")
    except requests.RequestException:
        return BoardVerification(candidate, endpoint, False, message="board could not be reached")

    if response.status_code != 200:
        return BoardVerification(
            candidate,
            endpoint,
            False,
            status_code=response.status_code,
            message=f"provider returned HTTP {response.status_code}",
        )
    try:
        jobs_count = _payload_count(ats, response)
    except (AttributeError, ET.ParseError, TypeError, ValueError, KeyError):
        return BoardVerification(
            candidate,
            endpoint,
            False,
            status_code=response.status_code,
            message="provider returned an unexpected board response",
        )
    return BoardVerification(
        candidate,
        endpoint,
        True,
        status_code=response.status_code,
        jobs_count=jobs_count,
        message="public board response verified",
    )
