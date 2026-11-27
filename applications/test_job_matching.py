import datetime
from decimal import Decimal
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.models import (
    JobPreference,
    JobPosting,
    JobPostingSource,
    JobRecommendation,
    SavedJob,
)
from accounts.models import Profile
from applications.storage import PrivateAnalysisStorage
from applications.services.job_discovery.adapters.adzuna import AdzunaAdapter
from applications.services.job_discovery.adapters.ashby import (
    AshbyAdapter,
    parse_ashby_payload,
)
from applications.services.job_discovery.adapters.fixture import FixtureAdapter
from applications.services.job_discovery.adapters.greenhouse import GreenhouseAdapter
from applications.services.job_discovery.adapters._common import (
    board_entries,
    country_code_from_location,
)
from applications.services.job_discovery.adapters.jooble import JoobleAdapter
from applications.services.job_discovery.adapters.lever import LeverAdapter
from applications.services.job_discovery.base import (
    JobProviderConfigurationError,
    JobProviderPermanentError,
    JobProviderTemporaryError,
    JobRecord,
    ProviderPage,
)
from applications.services.job_discovery.board_discovery import (
    BoardCandidate,
    candidate_from_public_url,
    verify_board,
)
from applications.services.job_discovery.deduplicate import expire_postings, upsert_job_record
from applications.services.job_discovery.filtering import PrefilterConfig, prefilter_records
from applications.services.job_discovery.matching import match_job_to_resume
from applications.services.job_discovery.normalize import canonicalize_url
from applications.services.job_discovery.profile_evidence import refresh_candidate_snapshot
from applications.services.job_discovery.requirements import heuristic_requirements
from applications.services.job_discovery.sync import (
    get_configured_adapters,
    rebuild_recommendations,
    sync_postings,
)
from applications.services.resume_ai import ResumeData
from applications.tests import _text_pdf


def _record(
    *,
    source_id="one",
    url="https://jobs.example.test/one",
    description="Python backend work",
    source_name="Test source",
    company_name="Example Co",
    posted_at=None,
):
    if posted_at is None:
        posted_at = timezone.now() - datetime.timedelta(days=2)
    return JobRecord(
        source_name=source_name,
        source_job_id=source_id,
        title="Python Engineer",
        company_name=company_name,
        description=description,
        original_url=url,
        location="India",
        country="in",
        work_mode="remote",
        posted_at=posted_at,
    )


class JobMatchingServiceTest(TestCase):
    def test_ats_country_is_attributed_only_when_location_names_market(self):
        self.assertEqual(country_code_from_location("Bengaluru, India", "in"), "in")
        self.assertEqual(country_code_from_location("Remote - Worldwide", "us"), "")
        self.assertEqual(country_code_from_location("Toronto", "ca"), "")

    def test_url_canonicalization_removes_tracking_without_changing_destination(self):
        self.assertEqual(
            canonicalize_url("HTTPS://Jobs.Example.test/role/?utm_source=mail&id=7#top"),
            "https://jobs.example.test/role?id=7",
        )

    def test_upsert_preserves_original_provider_url_and_stores_separate_canonical_url(self):
        posting, _ = upsert_job_record(
            _record(url="https://jobs.example.test/one?utm_source=provider&gh_src=mail")
        )
        self.assertEqual(
            posting.original_url,
            "https://jobs.example.test/one?utm_source=provider&gh_src=mail",
        )
        self.assertEqual(posting.canonical_url, "https://jobs.example.test/one?gh_src=mail")

    def test_deduplication_uses_stable_id_and_keeps_distinct_jobs(self):
        first, created = upsert_job_record(_record())
        self.assertTrue(created)
        updated, created = upsert_job_record(
            _record(description="Python backend work with APIs")
        )
        self.assertFalse(created)
        self.assertEqual(first.pk, updated.pk)
        second, created = upsert_job_record(
            _record(
                source_id="two",
                url="https://jobs.example.test/two",
                description="Python data analysis work",
            )
        )
        self.assertTrue(created)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(JobPosting.objects.count(), 2)
        self.assertEqual(JobPostingSource.objects.count(), 2)

    def test_expire_postings_only_deactivates_stale_expired_records(self):
        posting, _ = upsert_job_record(_record())
        now = timezone.now()
        JobPosting.objects.filter(pk=posting.pk).update(
            last_seen_at=now - datetime.timedelta(days=3),
            expires_at=now - datetime.timedelta(days=1),
        )

        self.assertEqual(expire_postings(stale_before=now), 1)
        posting.refresh_from_db()
        self.assertFalse(posting.is_active)

        posting.is_active = True
        posting.expires_at = None
        posting.save(update_fields=["is_active", "expires_at", "updated_at"])
        self.assertEqual(expire_postings(stale_before=now), 0)
        posting.refresh_from_db()
        self.assertTrue(posting.is_active)

    def test_cross_provider_duplicate_preserves_source_associations_and_invalidates_changed_requirements(self):
        posting, _ = upsert_job_record(_record(source_id="one"))
        posting.requirements = {"required_skills": ["Python"]}
        posting.requirements_status = "ready"
        posting.save(update_fields=["requirements", "requirements_status"])
        duplicate, created = upsert_job_record(
            JobRecord(
                source_name="Second source",
                source_job_id="second-one",
                title="Python Engineer",
                company_name="Example Co",
                description="Python backend work",
                original_url="https://other.example.test/one",
                location="India",
                country="in",
                work_mode="remote",
            )
        )
        self.assertFalse(created)
        self.assertEqual(duplicate.pk, posting.pk)
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.source_name, "Test source")
        duplicate, created = upsert_job_record(
            _record(description="Python backend work with a changed description")
        )
        self.assertFalse(created)
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.requirements_status, "pending")
        self.assertEqual(set(duplicate.sources.values_list("source_name", flat=True)), {"Test source", "Second source"})

    def test_heuristic_requirements_are_bounded_and_conservative(self):
        result = heuristic_requirements(
            "Required: Python and SQL. Preferred: Docker. 2+ years experience.",
            "Backend Engineer",
        )
        self.assertIn("Python", result["required_skills"])
        self.assertIn("SQL", result["required_skills"])
        self.assertIn("Docker", result["preferred_skills"])
        self.assertEqual(result["minimum_experience"], 2.0)
        self.assertEqual(result["extraction_method"], "deterministic_heuristic")

    def test_ashby_parser_skips_unlisted_jobs_and_falls_back_to_html(self):
        records = parse_ashby_payload(
            "helioscale",
            "Helioscale",
            {
                "jobs": [
                    {
                        "id": "listed-1",
                        "title": "Software Engineer, Networking",
                        "location": "Bengaluru, India",
                        "isListed": True,
                        "jobUrl": "https://jobs.ashbyhq.com/helioscale/listed-1",
                        "publishedAt": "2026-10-23T12:00:00Z",
                        "isRemote": True,
                        "workplaceType": "Hybrid",
                        "compensation": {
                            "summaryComponents": [
                                {
                                    "compensationType": "Salary",
                                    "currencyCode": "USD",
                                    "minValue": 100000,
                                    "maxValue": 120000,
                                }
                            ]
                        },
                        "descriptionPlain": "Build network services with Go.",
                    },
                    {
                        "id": "draft-1",
                        "title": "Unpublished Engineer",
                        "location": "Bengaluru, India",
                        "isListed": False,
                        "jobUrl": "https://jobs.ashbyhq.com/helioscale/draft-1",
                        "descriptionPlain": "This draft must not surface.",
                    },
                    {
                        "id": "listed-2",
                        "title": "Data Engineer",
                        "location": "Bengaluru, India",
                        "jobUrl": "https://jobs.ashbyhq.com/helioscale/listed-2",
                        "descriptionHtml": "<p>Build data pipelines with SQL &amp; Python.</p>",
                    },
                ]
            },
            country="in",
        )
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].source_job_id, "helioscale:listed-1")
        self.assertEqual(records[0].work_mode, "hybrid")
        self.assertEqual(records[0].salary_currency, "USD")
        self.assertEqual(records[0].salary_min, Decimal("100000"))
        self.assertIn("SQL & Python", records[1].description)

    @override_settings(ASHBY_JOB_BOARD_NAMES="example-board:Example Employer")
    @patch("applications.services.job_discovery.adapters.ashby.requests.get")
    def test_ashby_adapter_uses_public_board_endpoint(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "jobs": [
                    {
                        "id": "ashby-1",
                        "title": "Python Engineer",
                        "location": "New York, United States",
                        "isListed": True,
                        "jobUrl": "https://jobs.ashbyhq.com/example-board/ashby-1",
                        "publishedAt": "2026-10-23T12:00:00Z",
                        "descriptionPlain": "Build Python services.",
                    }
                ]
            },
        )
        page = AshbyAdapter().search("Python", country="us")
        self.assertEqual(len(page.jobs), 1)
        self.assertEqual(page.jobs[0].source_job_id, "example-board:ashby-1")
        self.assertEqual(
            get.call_args.kwargs["params"],
            {"includeCompensation": "true"},
        )

    @override_settings(ASHBY_JOB_BOARD_NAMES="example-board:Example Employer")
    @patch("applications.services.job_discovery.adapters.ashby.requests.get")
    def test_ashby_reuses_board_payload_but_filters_each_country(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "jobs": [
                    {
                        "id": "in-1",
                        "title": "Python Engineer India",
                        "location": "Bengaluru, India",
                        "jobUrl": "https://jobs.ashbyhq.com/example-board/in-1",
                        "descriptionPlain": "Python role.",
                    },
                    {
                        "id": "us-1",
                        "title": "Python Engineer US",
                        "location": "New York, United States",
                        "jobUrl": "https://jobs.ashbyhq.com/example-board/us-1",
                        "descriptionPlain": "Python role.",
                    },
                    {
                        "id": "analyst-1",
                        "title": "Data Analyst India",
                        "location": "Mumbai, India",
                        "jobUrl": "https://jobs.ashbyhq.com/example-board/analyst-1",
                        "descriptionPlain": "Analyze reports.",
                    },
                ]
            },
        )
        adapter = AshbyAdapter()

        india = adapter.search("Python", country="in")
        united_states = adapter.search("Python", country="us")

        self.assertEqual([job.title for job in india.jobs], ["Python Engineer India"])
        self.assertEqual([job.title for job in united_states.jobs], ["Python Engineer US"])
        self.assertNotIn("Data Analyst India", [job.title for job in india.jobs])
        self.assertEqual(india.jobs[0].country, "in")
        self.assertEqual(united_states.jobs[0].country, "us")
        self.assertEqual(get.call_count, 1)

    def test_job_score_is_repeatable_and_breakdown_matches_score(self):
        requirements = {
            "required_skills": ["Python", "Django"],
            "preferred_skills": ["PostgreSQL"],
            "minimum_experience": 2,
            "education_requirement": ["Bachelor's degree in Computer Science"],
        }
        resume = {
            "skills": ["Python", "Django"],
            "professional_experience_years": 2,
            "education": ["B.Tech in Computer Science, 2024"],
            "projects": [{"name": "API", "skills_used": ["Postgres"]}],
        }
        result = match_job_to_resume(requirements, resume)
        self.assertIsNotNone(result["score"])
        self.assertGreaterEqual(result["score"], 0)
        self.assertLessEqual(result["score"], 100)
        contributions = sum(
            item["contribution"] or 0
            for item in result["score_breakdown"]["components"].values()
        )
        self.assertAlmostEqual(float(result["score"]), contributions, places=2)
        self.assertEqual(result["hard_requirement_failures"], [])
        self.assertIn("Python", result["matched_skills"])

    def test_java_does_not_match_javascript_and_unknown_evidence_is_unverified(self):
        result = match_job_to_resume(
            {"required_skills": ["Java"], "minimum_experience": 2},
            {"skills": ["JavaScript"]},
        )
        self.assertEqual(result["score"], 0.0)
        self.assertIn("Java", result["missing_skills"])
        self.assertTrue(result["hard_requirement_failures"])

        unknown = match_job_to_resume(
            {"required_skills": ["Python"], "minimum_experience": 2},
            {"professional_experience_years": 3},
        )
        self.assertEqual(unknown["score"], 100.0)
        self.assertIn("Required skills", unknown["unverified_requirements"])
        self.assertEqual(unknown["hard_requirement_failures"], [])

    @patch("applications.services.job_discovery.sync.ensure_requirements", side_effect=RuntimeError("extract failed"))
    @patch(
        "applications.services.job_discovery.sync.get_candidate_resume_data",
        return_value=ResumeData(skills=["Python"]),
    )
    def test_failed_recommendation_rebuild_removes_stale_score(self, _resume, _requirements):
        user = User.objects.create_user(username="rebuild-user")
        JobPreference.objects.create(user=user, remote_scope="anywhere")
        posting, _ = upsert_job_record(
            _record(
                source_name="Greenhouse",
                source_id="stripe:rebuild-test",
                company_name="Stripe",
                url="https://stripe.com/careers/listing/python-engineer/9001?gh_jid=9001",
            )
        )
        JobRecommendation.objects.create(
            user=user,
            posting=posting,
            score=91,
            score_version="v1",
            explanation="old evidence",
        )

        self.assertEqual(rebuild_recommendations(user), 0)
        self.assertFalse(JobRecommendation.objects.filter(user=user, posting=posting).exists())
        posting.refresh_from_db()
        self.assertEqual(posting.requirements_status, "unavailable")

    @patch(
        "applications.services.job_discovery.sync.get_candidate_resume_data",
        return_value=ResumeData(skills=["Python"]),
    )
    def test_rebuild_removes_only_proven_demo_recommendations(self, _resume):
        user = User.objects.create_user(username="demo-rebuild-user")
        demo_url = "https://example.com/demo/data-analyst-002"
        demo, _ = upsert_job_record(
            JobRecord(
                source_name="Demo fixtures",
                source_job_id="demo-data-analyst-002",
                title="Data Analyst Intern",
                company_name="Demo Insights Lab",
                description="Fixture listing for tests.",
                original_url=demo_url,
            )
        )
        demo_recommendation = JobRecommendation.objects.create(
            user=user,
            posting=demo,
            score=75,
        )
        saved = SavedJob.objects.create(user=user, posting=demo)

        self.assertEqual(rebuild_recommendations(user), 0)

        self.assertFalse(JobRecommendation.objects.filter(pk=demo_recommendation.pk).exists())
        self.assertTrue(SavedJob.objects.filter(pk=saved.pk).exists())
        self.assertTrue(JobPosting.objects.filter(pk=demo.pk).exists())

    @patch("applications.services.job_discovery.profile_evidence.parse_resume")
    def test_profile_resume_is_extracted_once_into_private_structured_snapshot(self, parse_resume):
        with tempfile.TemporaryDirectory(prefix="job-match-snapshot-") as directory:
            storage = PrivateAnalysisStorage(location=directory)
            with patch.object(Profile._meta.get_field("resume"), "storage", storage):
                user = User.objects.create_user(username="snapshot-user")
                user.profile.resume.save(
                    "profile.pdf",
                    ContentFile(_text_pdf("Python evidence")),
                    save=True,
                )
                parse_resume.return_value = ResumeData(skills=["Python"])
                snapshot = refresh_candidate_snapshot(user)
        self.assertEqual(snapshot.status, "ready")
        self.assertEqual(snapshot.parsed_resume["skills"], ["Python"])
        self.assertTrue(snapshot.resume_fingerprint)
        parse_resume.assert_called_once()

    @override_settings(JOB_DISCOVERY_PROVIDER="fixture", DEBUG=True)
    def test_fixture_sync_is_repeatable_and_provider_failure_keeps_jobs_active(self):
        preference = JobPreference.objects.create(
            user=User.objects.create_user(username="sync-user"),
            target_roles=["Python"],
            remote_scope="anywhere",
        )
        first = sync_postings(preference, adapter=FixtureAdapter())
        self.assertEqual(first.fetched, 2)
        self.assertEqual(first.created, 2)
        second = sync_postings(preference, adapter=FixtureAdapter())
        self.assertEqual(second.created, 0)
        self.assertEqual(second.updated, 2)
        self.assertTrue(JobPosting.objects.filter(is_active=True).exists())

        class FailingAdapter:
            source_name = "Failing source"
            documentation_url = ""
            attribution_url = ""
            is_demo = False

            def search(self, query, *, country, page=1, page_size=25):
                raise JobProviderTemporaryError("provider unavailable")

        failed = sync_postings(preference, adapter=FailingAdapter())
        self.assertEqual(failed.fetched, 0)
        self.assertEqual(failed.errors, ["provider unavailable"])
        self.assertTrue(JobPosting.objects.filter(is_active=True).exists())

    @override_settings(
        ADZUNA_APP_ID="test-id",
        ADZUNA_APP_KEY="test-key",
        JOB_PROVIDER_TIMEOUT_SECONDS=4,
    )
    @patch("applications.services.job_discovery.adapters.adzuna.requests.get")
    def test_adzuna_adapter_normalizes_response_and_keeps_original_url(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "count": 1,
                "results": [
                    {
                        "id": "adzuna-1",
                        "title": "Python Developer",
                        "company": {"display_name": "Adzuna Co"},
                        "description": "Build Python services.",
                        "location": {"display_name": "India"},
                        "redirect_url": "https://jobs.example.test/a?utm_source=test",
                        "created": "2026-10-23T00:00:00Z",
                    }
                ],
            },
        )
        page = AdzunaAdapter().search("Python", country="in")
        self.assertEqual(page.jobs[0].source_job_id, "adzuna-1")
        self.assertEqual(page.jobs[0].original_url, "https://jobs.example.test/a?utm_source=test")
        self.assertEqual(get.call_args.kwargs["params"]["app_id"], "test-id")
        self.assertEqual(get.call_args.kwargs["params"]["what"], "Python")
        self.assertEqual(get.call_args.kwargs["timeout"], 4.0)

    @override_settings(ADZUNA_APP_ID="test-id", ADZUNA_APP_KEY="test-key")
    @patch("applications.services.job_discovery.adapters.adzuna.requests.get")
    def test_adzuna_skips_incomplete_records_and_does_not_turn_category_into_experience(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "count": 2,
                "results": [
                    {"id": "incomplete", "title": "Missing description"},
                    {
                        "id": "complete",
                        "title": "Python Developer",
                        "company": {"display_name": "Example Co"},
                        "description": "Build Python services.",
                        "category": {"label": "IT Jobs"},
                        "redirect_url": "https://jobs.example.test/complete",
                    },
                ],
            },
        )

        page = AdzunaAdapter().search("Python", country="in")

        self.assertEqual(len(page.jobs), 1)
        self.assertEqual(page.jobs[0].source_job_id, "complete")
        self.assertEqual(page.jobs[0].experience_level, "")

    @override_settings(ADZUNA_APP_ID="test-id", ADZUNA_APP_KEY="test-key")
    @patch("applications.services.job_discovery.adapters.adzuna.requests.get")
    def test_adzuna_tolerates_non_numeric_result_count(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {"count": "not-a-number", "results": []},
        )
        page = AdzunaAdapter().search("Python", country="in")
        self.assertEqual(page.jobs, ())
        self.assertFalse(page.has_more)

    @override_settings(
        ADZUNA_APP_ID="",
        ADZUNA_APP_KEY="",
        GREENHOUSE_BOARD_TOKENS="",
        ASHBY_JOB_BOARD_NAMES="",
        JOOBLE_API_KEY="",
        JOOBLE_API_KEYS="",
        LEVER_SITE_NAMES="",
    )
    def test_each_live_adapter_requires_explicit_configuration(self):
        with self.assertRaises(JobProviderConfigurationError):
            AdzunaAdapter(app_id="", app_key="")
        with self.assertRaises(JobProviderConfigurationError):
            GreenhouseAdapter(board_tokens="")
        with self.assertRaises(JobProviderConfigurationError):
            AshbyAdapter(board_names="")
        with self.assertRaises(JobProviderConfigurationError):
            JoobleAdapter(api_key="")
        with self.assertRaises(JobProviderConfigurationError):
            LeverAdapter(site_names="")

    def test_greenhouse_board_configuration_parses_board_token_and_company(self):
        self.assertEqual(board_entries("stripe:Stripe"), [("stripe", "Stripe")])
        self.assertEqual(
            GreenhouseAdapter(board_tokens="stripe:Stripe").boards,
            [("stripe", "Stripe")],
        )

    @override_settings(DEBUG=True, JOB_DISCOVERY_PROVIDER="disabled", JOB_DISCOVERY_PROVIDERS="")
    def test_debug_mode_does_not_implicitly_enable_demo_data(self):
        adapters, errors = get_configured_adapters()
        self.assertEqual(adapters, [])
        self.assertTrue(any("No job provider" in error for error in errors))

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="adzuna,greenhouse",
        ADZUNA_APP_ID="test-id",
        ADZUNA_APP_KEY="test-key",
        GREENHOUSE_BOARD_TOKENS="",
    )
    def test_missing_one_provider_does_not_hide_another_configured_provider(self):
        adapters, errors = get_configured_adapters()
        self.assertEqual([adapter.source_name for adapter in adapters], ["Adzuna"])
        self.assertTrue(any("Greenhouse is not configured" in error for error in errors))

    def test_reference_style_prefilter_is_opt_in_and_drops_title_location_and_stale_jobs(self):
        now = timezone.now()
        records = (
            _record(posted_at=now - datetime.timedelta(days=2)),
            JobRecord(
                source_name="Test source",
                source_job_id="senior",
                title="Senior Python Engineer",
                company_name="Example Co",
                description="Python backend work",
                original_url="https://jobs.example.test/senior",
                location="San Francisco, US",
                country="us",
                posted_at=now,
            ),
            JobRecord(
                source_name="Test source",
                source_job_id="stale",
                title="Python Engineer",
                company_name="Example Co",
                description="Python backend work",
                original_url="https://jobs.example.test/stale",
                location="India",
                country="in",
                posted_at=now - datetime.timedelta(days=45),
            ),
        )
        kept, stats = prefilter_records(
            records,
            PrefilterConfig(
                include_title_patterns=(r"\bpython\b",),
                exclude_title_patterns=(r"\bsenior\b",),
                locations=("india",),
                max_age_days=30,
            ),
        )
        self.assertEqual([record.source_job_id for record in kept], ["one"])
        self.assertEqual(stats.dropped_title, 1)
        self.assertEqual(stats.dropped_age, 1)

    @override_settings(
        JOB_DISCOVERY_INCLUDE_TITLE_PATTERNS=(r"\bdata analyst\b",),
        JOB_DISCOVERY_EXCLUDE_TITLE_PATTERNS=(),
        JOB_DISCOVERY_FILTER_LOCATIONS=(),
        JOB_DISCOVERY_MAX_AGE_DAYS=None,
    )
    def test_authoritative_sync_applies_prefilter_before_persistence(self):
        preference = JobPreference.objects.create(
            user=User.objects.create_user(username="prefilter-sync-user"),
            remote_scope="india",
        )
        result = sync_postings(preference, adapter=FixtureAdapter())
        self.assertEqual(result.fetched, 2)
        self.assertEqual(result.created, 1)
        self.assertEqual(JobPosting.objects.count(), 1)
        self.assertEqual(JobPosting.objects.get().title, "Data Analyst Intern")

    def test_board_discovery_verifies_explicit_public_url_without_database_writes(self):
        candidate = candidate_from_public_url(
            "https://jobs.ashbyhq.com/example-board",
            company_name="Example Employer",
        )
        self.assertEqual(candidate, BoardCandidate("ashby", "example-board", "Example Employer", "https://jobs.ashbyhq.com/example-board"))
        session = Mock()
        session.get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {"jobs": [{"id": "one"}]},
        )
        result = verify_board(candidate, session=session)
        self.assertTrue(result.verified)
        self.assertEqual(result.jobs_count, 1)
        self.assertEqual(JobPosting.objects.count(), 0)

    @override_settings(GREENHOUSE_BOARD_TOKENS="example-board:Example Employer")
    @patch("applications.services.job_discovery.adapters.greenhouse.requests.get")
    def test_greenhouse_adapter_uses_public_board_endpoint_and_normalizes_job(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "jobs": [
                    {
                        "id": 123,
                        "title": "Python Engineer",
                        "location": {"name": "New York, United States"},
                        "absolute_url": "https://boards.greenhouse.io/example/jobs/123",
                        "updated_at": "2026-10-23T12:00:00Z",
                        "content": "<p>Build Python services.</p>",
                    }
                ]
            },
        )
        page = GreenhouseAdapter().search("Python", country="us")
        self.assertEqual(len(page.jobs), 1)
        self.assertEqual(page.jobs[0].source_job_id, "example-board:123")
        self.assertEqual(page.jobs[0].company_name, "Example Employer")
        self.assertEqual(page.jobs[0].original_url, "https://boards.greenhouse.io/example/jobs/123")
        self.assertEqual(get.call_args.kwargs["params"], {"content": "true"})

    @override_settings(GREENHOUSE_BOARD_TOKENS="example-board:Example Employer")
    @patch("applications.services.job_discovery.adapters.greenhouse.requests.get")
    def test_greenhouse_reuses_board_payload_but_filters_each_country(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "jobs": [
                    {
                        "id": 1,
                        "title": "Python Engineer India",
                        "location": {"name": "Bengaluru, India"},
                        "absolute_url": "https://jobs.example.test/in-1",
                        "content": "Python role.",
                    },
                    {
                        "id": 2,
                        "title": "Python Engineer US",
                        "location": {"name": "New York, United States"},
                        "absolute_url": "https://jobs.example.test/us-1",
                        "content": "Python role.",
                    },
                    {
                        "id": 3,
                        "title": "Data Analyst India",
                        "location": {"name": "Mumbai, India"},
                        "absolute_url": "https://jobs.example.test/analyst-1",
                        "content": "Analyze reports.",
                    },
                ]
            },
        )
        adapter = GreenhouseAdapter()

        india = adapter.search("Python", country="in")
        united_states = adapter.search("Python", country="us")

        self.assertEqual([job.title for job in india.jobs], ["Python Engineer India"])
        self.assertEqual([job.title for job in united_states.jobs], ["Python Engineer US"])
        self.assertNotIn("Data Analyst India", [job.title for job in india.jobs])
        self.assertEqual(india.jobs[0].country, "in")
        self.assertEqual(united_states.jobs[0].country, "us")
        self.assertEqual(get.call_count, 1)

    @override_settings(LEVER_SITE_NAMES="example-company:Example Employer")
    @patch("applications.services.job_discovery.adapters.lever.requests.get")
    def test_lever_adapter_uses_documented_public_xml_feed(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            content=(
                b"<jobs><job>"
                b"<id>lever-1</id><position>Python Engineer</position>"
                b"<description><![CDATA[<div>Build Python services.</div>]]></description>"
                b"<apply_url>https://jobs.lever.co/example-company/lever-1/apply</apply_url>"
                b"<employer>Example Employer</employer><location>Remote</location>"
                b"<commitment>Full-Time</commitment><post_date>1792756800000</post_date>"
                b"</job></jobs>"
            ),
        )
        page = LeverAdapter().search("Python", country="us")
        self.assertEqual(len(page.jobs), 1)
        self.assertEqual(page.jobs[0].source_job_id, "example-company:lever-1")
        self.assertEqual(page.jobs[0].original_url, "https://jobs.lever.co/example-company/lever-1/apply")
        self.assertEqual(page.jobs[0].employment_type, "Full-Time")
        self.assertEqual(get.call_args.kwargs["params"], {"mode": "xml"})

    @override_settings(LEVER_SITE_NAMES="example-company:Example Employer")
    @patch("applications.services.job_discovery.adapters.lever.requests.get")
    def test_lever_reuses_xml_feed_but_filters_each_country(self, get):
        get.return_value = SimpleNamespace(
            status_code=200,
            content=(
                b"<jobs>"
                b"<job><id>in-1</id><position>Python Engineer India</position>"
                b"<description>Python role</description>"
                b"<apply_url>https://jobs.lever.co/example-company/in-1/apply</apply_url>"
                b"<location>Bengaluru, India</location><employer>Example Employer</employer></job>"
                b"<job><id>us-1</id><position>Python Engineer US</position>"
                b"<description>Python role</description>"
                b"<apply_url>https://jobs.lever.co/example-company/us-1/apply</apply_url>"
                b"<location>New York, United States</location><employer>Example Employer</employer></job>"
                b"<job><id>analyst-1</id><position>Data Analyst India</position>"
                b"<description>Analyze reports.</description>"
                b"<apply_url>https://jobs.lever.co/example-company/analyst-1/apply</apply_url>"
                b"<location>Mumbai, India</location><employer>Example Employer</employer></job>"
                b"</jobs>"
            ),
        )
        adapter = LeverAdapter()

        india = adapter.search("Python", country="in")
        united_states = adapter.search("Python", country="us")

        self.assertEqual([job.title for job in india.jobs], ["Python Engineer India"])
        self.assertEqual([job.title for job in united_states.jobs], ["Python Engineer US"])
        self.assertNotIn("Data Analyst India", [job.title for job in india.jobs])
        self.assertEqual(india.jobs[0].country, "in")
        self.assertEqual(united_states.jobs[0].country, "us")
        self.assertEqual(get.call_count, 1)

    @override_settings(JOOBLE_API_KEY="test-key", JOOBLE_API_COUNTRY="in")
    @patch("applications.services.job_discovery.adapters.jooble.requests.post")
    def test_jooble_adapter_posts_documented_payload_and_normalizes_job(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "totalCount": 1,
                "jobs": [
                    {
                        "id": 456,
                        "title": "Data Analyst",
                        "location": "Bengaluru, India",
                        "snippet": "Analyze data with Python and SQL.",
                        "salary": "800000 - 1200000 INR",
                        "type": "Full-time",
                        "link": "https://in.jooble.org/jdp/456",
                        "company": "Example Employer",
                        "updated": "2026-10-23T12:00:00.0000000",
                    }
                ],
            },
        )
        page = JoobleAdapter().search("Data Analyst", country="in", page_size=10)
        self.assertEqual(len(page.jobs), 1)
        self.assertEqual(page.jobs[0].source_job_id, "456")
        self.assertEqual(page.jobs[0].salary_min, Decimal("800000"))
        self.assertEqual(page.jobs[0].salary_max, Decimal("1200000"))
        self.assertEqual(post.call_args.kwargs["json"]["ResultOnPage"], 10)
        self.assertEqual(post.call_args.kwargs["json"]["keywords"], "Data Analyst")
        self.assertTrue(post.call_args.args[0].endswith("/test-key"))

    @override_settings(JOOBLE_API_KEY="test-key", JOOBLE_API_COUNTRY="in")
    @patch("applications.services.job_discovery.adapters.jooble.requests.post")
    def test_jooble_requires_a_key_for_each_requested_country(self, post):
        with self.assertRaises(JobProviderConfigurationError):
            JoobleAdapter().search("Python", country="us")
        post.assert_not_called()

    def test_provider_errors_classify_timeout_rate_limit_auth_and_malformed_responses(self):
        cases = (
            (AdzunaAdapter, {"ADZUNA_APP_ID": "id", "ADZUNA_APP_KEY": "key"}, "get", "adzuna"),
            (GreenhouseAdapter, {"GREENHOUSE_BOARD_TOKENS": "board:Employer"}, "get", "greenhouse"),
            (AshbyAdapter, {"ASHBY_JOB_BOARD_NAMES": "board:Employer"}, "get", "ashby"),
            (LeverAdapter, {"LEVER_SITE_NAMES": "site:Employer"}, "get", "lever"),
            (JoobleAdapter, {"JOOBLE_API_KEY": "key", "JOOBLE_API_COUNTRY": "in"}, "post", "jooble"),
        )
        for adapter_class, config, method, module_name in cases:
            with self.subTest(provider=module_name), override_settings(**config):
                adapter = adapter_class()
                patch_target = f"applications.services.job_discovery.adapters.{module_name}.requests.{method}"
                with patch(patch_target) as request:
                    request.side_effect = requests.Timeout()
                    with self.assertRaises(JobProviderTemporaryError):
                        adapter.search("Python", country="in")
                with patch(patch_target) as request:
                    request.return_value = SimpleNamespace(status_code=429)
                    with self.assertRaises(JobProviderTemporaryError):
                        adapter.search("Python", country="in")
                with patch(patch_target) as request:
                    request.return_value = SimpleNamespace(status_code=403)
                    with self.assertRaises(JobProviderPermanentError):
                        adapter.search("Python", country="in")
                with patch(patch_target) as request:
                    if module_name == "lever":
                        request.return_value = SimpleNamespace(status_code=200, content=b"<not-xml")
                    else:
                        request.return_value = SimpleNamespace(status_code=200, json=lambda: {})
                    with self.assertRaises(JobProviderPermanentError):
                        adapter.search("Python", country="in")


class JobMatchingFlowTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="match-owner",
            password="StrongPassword123!",
        )
        self.other = User.objects.create_user(username="match-other")
        self.client.force_login(self.user)
        self.posting = JobPosting.objects.create(
            title="Python Developer",
            company_name="Matching Co",
            description="Python and Django role.",
            location="India",
            country="in",
            work_mode="remote",
            employment_type="Full-time",
            original_url="https://stripe.com/careers/listing/python-developer/123?gh_jid=123",
            canonical_url="https://stripe.com/careers/listing/python-developer/123?gh_jid=123",
            source_name="Greenhouse",
            source_job_id="stripe:match-1",
            description_fingerprint="a" * 64,
            requirements={"required_skills": ["Python"]},
            requirements_status="ready",
        )
        JobPostingSource.objects.create(
            posting=self.posting,
            source_name="Greenhouse",
            source_job_id="stripe:match-1",
            source_url=self.posting.canonical_url,
        )
        self.recommendation = JobRecommendation.objects.create(
            user=self.user,
            posting=self.posting,
            score=88.5,
            score_version="v1",
            score_breakdown={
                "components": {
                    "required_skills": {
                        "score": 100,
                        "weight_percent": 50,
                        "contribution": 50,
                        "status": "evaluated",
                    }
                },
                "score_confidence": 100,
            },
            matched_skills=["Python"],
            missing_skills=[],
            unverified_requirements=[],
            explanation="Python is evidenced.",
        )

    def test_anonymous_match_pages_require_authentication(self):
        self.client.logout()
        response = self.client.get(reverse("job_matches"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)
        response = self.client.get(reverse("api_recommended_jobs"))
        self.assertEqual(response.status_code, 302)

    @override_settings(JOB_DISCOVERY_PROVIDER="disabled", JOB_DISCOVERY_PROVIDERS="")
    def test_owner_sees_ranked_match_and_can_save_or_unsave(self):
        response = self.client.get(reverse("job_matches"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Python Developer")
        self.assertContains(response, "88.50%")
        self.assertContains(response, "View original / Apply")
        self.assertContains(response, "Employer status is not independently verified.")
        self.assertContains(response, 'id="id_source"')
        self.assertContains(response, "All sources")
        self.assertContains(response, "job-matches.css")
        self.assertContains(response, f'href="{self.posting.original_url}"')
        self.assertContains(response, "No live job source is configured")
        self.assertNotContains(response, "Demo data · not live")

        save_url = reverse("api_job_save", kwargs={"pk": self.posting.pk})
        self.assertEqual(self.client.post(save_url).json(), {"saved": True, "job_id": self.posting.pk})
        self.assertTrue(SavedJob.objects.filter(user=self.user, posting=self.posting).exists())
        self.assertEqual(self.client.post(save_url).json(), {"saved": False, "job_id": self.posting.pk})

    def test_demo_fixture_recommendations_are_hidden_without_deleting_saved_jobs(self):
        demo_url = "https://example.com/demo/data-analyst-002"
        demo = JobPosting.objects.create(
            title="Data Analyst Intern",
            company_name="Demo Insights Lab",
            description="Fixture listing for tests.",
            original_url=demo_url,
            canonical_url=demo_url,
            source_name="Demo fixtures",
            source_job_id="demo-data-analyst-002",
            description_fingerprint="d" * 64,
        )
        JobPostingSource.objects.create(
            posting=demo,
            source_name="Demo fixtures",
            source_job_id="demo-data-analyst-002",
            source_url=demo_url,
        )
        JobRecommendation.objects.create(user=self.user, posting=demo, score=75)
        saved_demo = SavedJob.objects.create(user=self.user, posting=demo)

        page = self.client.get(reverse("job_matches"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Python Developer")
        self.assertNotContains(page, "Data Analyst Intern")
        self.assertNotContains(page, demo_url)
        self.assertTrue(SavedJob.objects.filter(pk=saved_demo.pk).exists())

        recommended = self.client.get(reverse("api_recommended_jobs")).json()
        self.assertEqual(recommended["count"], 1)
        self.assertEqual(recommended["results"][0]["original_url"], self.posting.original_url)
        all_jobs = self.client.get(reverse("api_jobs")).json()
        self.assertEqual(all_jobs["count"], 1)
        self.assertEqual(all_jobs["results"][0]["original_url"], self.posting.original_url)
        self.assertEqual(
            self.client.get(reverse("job_match_detail", kwargs={"pk": demo.pk})).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("api_job_match_details", kwargs={"pk": demo.pk})).status_code,
            404,
        )

    @override_settings(GREENHOUSE_BOARD_TOKENS="stripe:Stripe")
    @patch("applications.services.job_discovery.adapters.greenhouse.requests.get")
    def test_greenhouse_absolute_url_reaches_the_matching_page_unchanged(self, get):
        provider_url = (
            "https://stripe.com/careers/listing/aeo-and-geo-marketing-manager/"
            "7844214?gh_jid=7844214"
        )
        get.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "jobs": [
                    {
                        "id": 7844214,
                        "title": "AEO and GEO Marketing Manager",
                        "location": {"name": "New York, United States"},
                        "absolute_url": provider_url,
                        "content": "Build marketing programs with analytics and strategy.",
                    }
                ]
            },
        )
        record = GreenhouseAdapter().search("Marketing", country="us").jobs[0]
        posting, _ = upsert_job_record(record)
        JobRecommendation.objects.create(
            user=self.user,
            posting=posting,
            score=80,
        )

        stored = JobPosting.objects.get(pk=posting.pk)
        response = self.client.get(reverse("job_matches"))

        self.assertEqual(stored.company_name, "Stripe")
        self.assertEqual(stored.source_name, "Greenhouse")
        self.assertEqual(stored.original_url, provider_url)
        self.assertContains(response, f'href="{provider_url}"')
        self.assertNotContains(response, "example.com/demo/")

    def test_unverified_source_and_placeholder_provider_url_are_not_exposed(self):
        unknown_url = "https://careers.unknown-source.test/open-role"
        unknown = JobPosting.objects.create(
            title="Unverified Imported Role",
            company_name="Unknown Source Co",
            description="Not tied to a supported provider.",
            original_url=unknown_url,
            canonical_url=unknown_url,
            source_name="Manual import",
            source_job_id="manual:unverified",
            description_fingerprint="e" * 64,
        )
        JobPostingSource.objects.create(
            posting=unknown,
            source_name="Manual import",
            source_job_id="manual:unverified",
            source_url=unknown_url,
        )
        JobRecommendation.objects.create(user=self.user, posting=unknown, score=60)

        placeholder_url = "https://example.com/fake/greenhouse-role"
        placeholder = JobPosting.objects.create(
            title="Greenhouse Placeholder Role",
            company_name="Placeholder Co",
            description="A URL placeholder despite its provider label.",
            original_url=placeholder_url,
            canonical_url=placeholder_url,
            source_name="Greenhouse",
            source_job_id="board:placeholder",
            description_fingerprint="f" * 64,
        )
        JobPostingSource.objects.create(
            posting=placeholder,
            source_name="Greenhouse",
            source_job_id="board:placeholder",
            source_url=placeholder_url,
        )
        JobRecommendation.objects.create(user=self.user, posting=placeholder, score=55)

        unsafe_url = "javascript:alert(1)"
        unsafe = JobPosting.objects.create(
            title="Unsafe URL Role",
            company_name="Stripe",
            description="A non-HTTP application URL must never be linked.",
            original_url=unsafe_url,
            canonical_url=unsafe_url,
            source_name="Greenhouse",
            source_job_id="stripe:unsafe",
            description_fingerprint="g" * 64,
        )
        JobPostingSource.objects.create(
            posting=unsafe,
            source_name="Greenhouse",
            source_job_id="stripe:unsafe",
            source_url=unsafe_url,
        )
        JobRecommendation.objects.create(user=self.user, posting=unsafe, score=50)

        page = self.client.get(reverse("job_matches"))
        self.assertNotContains(page, "Unverified Imported Role")
        self.assertNotContains(page, "Greenhouse Placeholder Role")
        self.assertNotContains(page, "Unsafe URL Role")
        self.assertNotContains(page, unknown_url)
        self.assertNotContains(page, placeholder_url)
        self.assertNotContains(page, unsafe_url)
        self.assertEqual(self.client.get(reverse("api_recommended_jobs")).json()["count"], 1)

    def test_ashby_source_attribution_is_visible_on_match_and_detail(self):
        self.posting.source_name = "Ashby"
        self.posting.source_job_id = "ashby:match-1"
        self.posting.save(update_fields=["source_name", "source_job_id", "updated_at"])
        source = self.posting.sources.get()
        source.source_name = "Ashby"
        source.source_job_id = "ashby:match-1"
        source.save(update_fields=["source_name", "source_job_id"])

        matches = self.client.get(reverse("job_matches"))
        self.assertContains(matches, 'href="https://www.ashbyhq.com/"')
        self.assertContains(matches, ">Ashby</a>")

        detail = self.client.get(
            reverse("job_match_detail", kwargs={"pk": self.posting.pk})
        )
        self.assertContains(detail, 'href="https://www.ashbyhq.com/"')
        self.assertContains(detail, ">Ashby</a>")

    def test_job_detail_prefills_existing_application_tracker(self):
        detail = self.client.get(
            reverse("job_match_detail", kwargs={"pk": self.posting.pk})
        )
        response = self.client.get(detail.context["track_application_url"])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"]["company"].value(), "Matching Co")
        self.assertEqual(response.context["form"]["role"].value(), "Python Developer")
        self.assertEqual(response.context["form"]["location"].value(), "India")
        self.assertEqual(
            response.context["form"]["job_link"].value(),
            self.posting.original_url,
        )

    def test_inactive_posting_is_not_exposed_in_matches_or_recommended_api(self):
        self.posting.is_active = False
        self.posting.save(update_fields=["is_active", "updated_at"])

        page = self.client.get(reverse("job_matches"))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Python Developer")

        api = self.client.get(reverse("api_recommended_jobs"))
        self.assertEqual(api.status_code, 200)
        self.assertEqual(api.json()["count"], 0)

    @patch("applications.job_views.get_candidate_snapshot", return_value=object())
    @patch("applications.job_views.refresh_for_user")
    def test_partial_provider_failure_is_reported_without_hiding_stored_jobs(
        self,
        refresh_for_user,
        _get_candidate_snapshot,
    ):
        refresh_for_user.return_value = SimpleNamespace(
            is_demo=False,
            fetched=1,
            recommendations=1,
            errors=["Adzuna did not respond before the timeout."],
        )

        response = self.client.post(reverse("job_matches_refresh"), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Partial provider failure")
        self.assertContains(response, "Python Developer")

    def test_match_details_and_preferences_are_owner_scoped(self):
        detail = self.client.get(reverse("api_job_match_details", kwargs={"pk": self.posting.pk}))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["recommendation"]["score"], 88.5)
        self.assertEqual(detail.json()["original_url"], self.posting.original_url)
        self.assertFalse(detail.json()["freshness"]["employer_status_verified"])
        page = self.client.get(reverse("api_recommended_jobs"))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["count"], 1)

        preference_url = reverse("job_preferences")
        with patch("applications.tasks.rebuild_user_recommendations.delay") as queued:
            response = self.client.post(
                preference_url,
                {
                    "target_roles": "Python Developer, Data Analyst",
                    "locations": "Bengaluru",
                    "countries": "in",
                    "remote_scope": "india",
                    "work_mode": "remote",
                    "experience_level": "entry",
                    "employment_types": "Full-time",
                    "salary_currency": "INR",
                    "excluded_terms": "night shift",
                },
            )
        self.assertEqual(response.status_code, 302)
        queued.assert_called_once_with(self.user.pk)
        preference = JobPreference.objects.get(user=self.user)
        self.assertEqual(preference.target_roles, ["Python Developer", "Data Analyst"])
        self.assertEqual(preference.excluded_terms, ["night shift"])

        api_preferences = reverse("api_job_preferences")
        with patch("applications.tasks.rebuild_user_recommendations.delay") as queued:
            response = self.client.patch(
                api_preferences,
                data=json.dumps({"target_roles": ["ML Engineer"], "remote_scope": "worldwide_remote"}),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        queued.assert_called_once_with(self.user.pk)
        self.assertEqual(JobPreference.objects.get(user=self.user).target_roles, ["ML Engineer"])

        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("job_match_detail", kwargs={"pk": self.posting.pk})).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("api_job_match_details", kwargs={"pk": self.posting.pk})).status_code,
            404,
        )
