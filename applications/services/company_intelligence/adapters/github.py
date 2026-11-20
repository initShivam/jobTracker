"""GitHub Adapter — collects technology evidence from company public repositories."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from django.conf import settings

from ..base import CompanySourceAdapter, EvidenceRecord, SourceAdapterError
from ..normalize import normalize_technology_name
from ..security import SSRFSecurityError, safe_fetch_url



logger = logging.getLogger(__name__)


class GitHubAdapter(CompanySourceAdapter):
    source_name: str = "GitHub Public Repositories"
    source_type: str = "github_api"

    def is_available(self) -> bool:
        return True

    def _get_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "JobTracker-CompanyIntelligence/1.0",
        }
        token = getattr(settings, "COMPANY_INTELLIGENCE_GITHUB_TOKEN", None)
        if token:
            headers["Authorization"] = f"token {token}"
        return headers

    def _infer_github_org(self, company: Any) -> str | None:
        if company.github_org:
            return company.github_org.strip()
        # If domain is like 'github.com/org', extract org
        if "github.com" in company.website.lower():
            path_parts = urlparse(company.website).path.strip("/").split("/")
            if path_parts and path_parts[0]:
                return path_parts[0]
        return None

    def collect(self, company: Any) -> list[EvidenceRecord]:
        org = self._infer_github_org(company)
        if not org:
            logger.info("No GitHub organization found for company %s", company.name)
            return []

        headers = self._get_headers()
        timeout = float(getattr(settings, "COMPANY_INTELLIGENCE_REQUEST_TIMEOUT", 10.0))
        url = f"https://api.github.com/orgs/{org}/repos?per_page=20&sort=pushed"

        try:
            safe_resp = safe_fetch_url(url, headers=headers, timeout=timeout)
            if safe_resp.status_code == 404:
                # Try user repos endpoint as fallback
                url = f"https://api.github.com/users/{org}/repos?per_page=20&sort=pushed"
                safe_resp = safe_fetch_url(url, headers=headers, timeout=timeout)

            if safe_resp.status_code == 403 and "rate limit" in safe_resp.text.lower():
                logger.warning("GitHub API rate limit exceeded for %s", org)
                return []
            if safe_resp.status_code != 200:
                logger.warning("GitHub API returned status %s for %s", safe_resp.status_code, org)
                return []

            repos = json.loads(safe_resp.text)
            if not isinstance(repos, list):
                return []

        except SSRFSecurityError as exc:
            logger.warning("SSRF check blocked GitHub API request for %s: %s", org, exc)
            return []
        except Exception as exc:
            logger.warning("GitHub API request failed for %s: %s", org, exc)
            return []


        evidence_records: list[EvidenceRecord] = []
        seen_techs: set[str] = set()

        for repo in repos:
            if not isinstance(repo, dict) or repo.get("fork"):
                continue

            repo_name = repo.get("name", "")
            repo_url = repo.get("html_url", "")
            pushed_at_str = repo.get("pushed_at")
            pushed_at = None
            if pushed_at_str:
                try:
                    pushed_at = datetime.fromisoformat(pushed_at_str.replace("Z", "+00:00"))
                except Exception:
                    pass

            # 1. Primary repository language
            primary_lang = repo.get("language")
            if primary_lang:
                canonical, category = normalize_technology_name(primary_lang)
                if canonical not in seen_techs:
                    seen_techs.add(canonical)
                    evidence_records.append(
                        EvidenceRecord(
                            source_url=repo_url,
                            evidence_text=f"Repository {repo_name} primary language is {primary_lang}.",
                            source_type="github_api",
                            evidence_label="repository_derived",
                            raw_technology_name=primary_lang,
                            canonical_technology_name=canonical,
                            category=category,
                            team_context=f"Repo: {repo_name}",
                            source_published_at=pushed_at,
                            extraction_method="github_repo_primary_language",
                        )
                    )

            # 2. Repo topics
            topics = repo.get("topics", [])
            for topic in topics:
                if not isinstance(topic, str):
                    continue
                canonical, category = normalize_technology_name(topic)
                if canonical != topic.title() or category != "other":
                    if canonical not in seen_techs:
                        seen_techs.add(canonical)
                        evidence_records.append(
                            EvidenceRecord(
                                source_url=repo_url,
                                evidence_text=f"Repository {repo_name} tagged with topic '{topic}'.",
                                source_type="github_api",
                                evidence_label="repository_derived",
                                raw_technology_name=topic,
                                canonical_technology_name=canonical,
                                category=category,
                                team_context=f"Repo: {repo_name}",
                                source_published_at=pushed_at,
                                extraction_method="github_repo_topic",
                            )
                        )

        return evidence_records
