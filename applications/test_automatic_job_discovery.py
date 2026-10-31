import datetime
import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from celery.exceptions import Retry
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.models import (
    CandidateResumeSnapshot,
    JobPosting,
    JobPostingSource,
    JobProviderSync,
    JobRecommendation,
)
from applications.services.job_discovery.base import (
    JobProviderTemporaryError,
    JobRecord,
    ProviderPage,
)
from applications.services.job_discovery.deduplicate import upsert_job_record
from applications.services.job_discovery.adapters.jooble import JoobleAdapter
from applications.services.job_discovery.sync import (
    GlobalSyncResult,
    ProviderSyncOutcome,
    acquire_job_discovery_lock,
    release_job_discovery_lock,
    refresh_for_user,
    sync_postings,
    sync_global_postings,
)
from applications.tasks import (
    expire_stale_job_postings,
    rebuild_all_recommendations,
    rebuild_user_recommendations,
    scheduled_job_sync,
)
from applications.services.resume_ai import ResumeData
from job_tracker.celery import app as celery_app
from job_tracker.settings import _job_discovery_beat_schedule


def _record(source="Automated provider", source_id="one"):
    return JobRecord(
        source_name=source,
        source_job_id=source_id,
        title="Python Engineer",
        company_name="Automated Co",
        description="Build Python services.",
        original_url=f"https://jobs.example.test/{source_id}",
        location="India",
        country="in",
        work_mode="remote",
        posted_at=datetime.datetime.now(datetime.timezone.utc),
    )


class AutomaticJobDiscoveryTest(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_celery_registers_all_background_tasks(self):
        celery_app.loader.import_default_modules()
        registered = {
            name
            for name in celery_app.tasks.keys()
            if name.startswith("applications.tasks.")
        }
        self.assertTrue(
            {
                "applications.tasks.scheduled_job_sync",
                "applications.tasks.rebuild_all_recommendations",
                "applications.tasks.expire_stale_job_postings",
                "applications.tasks.rebuild_user_recommendations",
            }.issubset(registered)
        )

    def test_shared_sync_lock_prevents_overlapping_runs(self):
        first = acquire_job_discovery_lock()
        self.assertIsNotNone(first)
        self.assertIsNone(acquire_job_discovery_lock())
        release_job_discovery_lock(first)
        self.assertIsNotNone(acquire_job_discovery_lock())

    @patch("applications.tasks.rebuild_recommendations", return_value=3)
    @patch("applications.tasks.get_candidate_snapshot", return_value=object())
    def test_user_recommendation_task_rebuilds_only_the_requested_user(
        self, _snapshot, rebuild
    ):
        user = User.objects.create_user(username="targeted-recommendation-user")

        result = rebuild_user_recommendations.run(user.pk)

        self.assertEqual(
            result,
            {"status": "completed", "user_id": user.pk, "recommendations": 3},
        )
        rebuild.assert_called_once_with(user)

    def test_beat_schedule_obeys_enable_flag_and_interval(self):
        self.assertEqual(_job_discovery_beat_schedule(False, 2), {})
        schedule = _job_discovery_beat_schedule(True, 3.5)
        self.assertEqual(
            schedule["scheduled-job-discovery"]["task"],
            "applications.tasks.scheduled_job_sync",
        )
        self.assertEqual(
            schedule["scheduled-job-discovery"]["schedule"],
            datetime.timedelta(hours=3.5),
        )
        self.assertEqual(len(schedule), 1)

    def test_global_result_reports_partial_providers_as_failed(self):
        result = GlobalSyncResult(
            cycle_id="cycle-test",
            outcomes=[
                ProviderSyncOutcome("good", "succeeded"),
                ProviderSyncOutcome("partial", "partial"),
                ProviderSyncOutcome("bad", "failed"),
            ],
        )
        self.assertEqual(result.successful_providers, ["good"])
        self.assertEqual(result.failed_providers, ["partial", "bad"])
        payload = result.as_dict()
        self.assertEqual(payload["successful_providers"], ["good"])
        self.assertEqual(payload["failed_providers"], ["partial", "bad"])

    @override_settings(
        JOB_DISCOVERY_ENABLED=True,
        JOB_DISCOVERY_PROVIDERS="greenhouse,adzuna,jooble,lever,ashby",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in", "us", "gb"),
        JOB_DISCOVERY_SYNC_ROLES=("Python Engineer", "Data Analyst"),
        GREENHOUSE_BOARD_TOKENS="private-board-token:Private Employer",
        LEVER_SITE_NAMES="",
        ASHBY_JOB_BOARD_NAMES="",
        ADZUNA_APP_ID="private-adzuna-id",
        ADZUNA_APP_KEY="private-adzuna-key",
        JOOBLE_API_KEY="private-jooble-us-key",
        JOOBLE_API_COUNTRY="us",
        JOOBLE_API_KEYS="gb:private-jooble-gb-key",
    )
    def test_provider_diagnostics_report_configuration_coverage_and_recent_counts(self):
        JobProviderSync.objects.create(
            provider_name="Greenhouse",
            status="partial",
            started_at=timezone.now(),
            fetched=11,
            created=4,
            updated=3,
            expired=0,
            rejected=1,
            errors=["private-error-detail"],
        )
        output = StringIO()

        call_command("check_job_discovery_providers", stdout=output)

        report = output.getvalue()
        self.assertIn("Automatic discovery enabled: True", report)
        self.assertIn("Selected providers: greenhouse, adzuna, jooble, lever, ashby", report)
        self.assertIn("Greenhouse: selected=yes | fully configured=yes | board entries=1", report)
        self.assertIn("Adzuna: selected=yes | fully configured=yes", report)
        self.assertIn("Lever: selected=yes | fully configured=no | missing=LEVER_SITE_NAMES", report)
        self.assertIn("Ashby: selected=yes | fully configured=no | missing=ASHBY_JOB_BOARD_NAMES", report)
        self.assertIn("in=missing, us=configured, gb=configured", report)
        self.assertIn("JOOBLE_API_KEYS (missing country keys: in)", report)
        self.assertIn("status=partial", report)
        self.assertIn("fetched=11 created=4 updated=3 expired=0 rejected=1", report)
        for secret in (
            "private-board-token",
            "private-adzuna-id",
            "private-adzuna-key",
            "private-jooble-us-key",
            "private-jooble-gb-key",
            "private-error-detail",
        ):
            self.assertNotIn(secret, report)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="adzuna,jooble",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in", "us"),
        JOB_DISCOVERY_SYNC_ROLES=(),
        ADZUNA_APP_ID="",
        ADZUNA_APP_KEY="",
        JOOBLE_API_KEY="",
        JOOBLE_API_KEYS="",
    )
    def test_provider_diagnostics_name_missing_credentials_and_jooble_roles(self):
        output = StringIO()

        call_command("check_job_discovery_providers", stdout=output)

        report = output.getvalue()
        self.assertIn("missing=ADZUNA_APP_ID; ADZUNA_APP_KEY", report)
        self.assertIn("missing=JOOBLE_API_KEY or JOOBLE_API_KEYS", report)
        self.assertIn("missing country keys: in, us", report)
        self.assertIn("JOB_DISCOVERY_SYNC_ROLES (Jooble requires keywords)", report)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=("Python Engineer", "Data Analyst"),
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_global_sync_uses_each_configured_role_query(self, get_adapters):
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.return_value = ProviderPage(jobs=())
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.outcomes[0].status, "succeeded")
        self.assertEqual(
            [call.args[0] for call in adapter.search.call_args_list],
            ["Python Engineer", "Data Analyst"],
        )

    @override_settings(
        JOB_DISCOVERY_SYNC_COUNTRIES=("in", "us"),
        JOB_DISCOVERY_SYNC_ROLES=("Python Engineer",),
        JOOBLE_API_KEY="",
        JOOBLE_API_KEYS="us:configured-us-key",
    )
    @patch("applications.services.job_discovery.adapters.jooble.requests.post")
    def test_missing_jooble_market_key_does_not_block_configured_market(self, post):
        post.return_value = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "totalCount": 1,
                "jobs": [
                    {
                        "id": "jooble-us-1",
                        "title": "Python Engineer",
                        "company": "Market Co",
                        "snippet": "Build Python services.",
                        "link": "https://jobs.example.test/jooble-us-1",
                        "location": "New York, United States",
                    }
                ],
            },
        )
        adapter = JoobleAdapter()

        result = sync_postings(
            SimpleNamespace(
                target_roles=("Python Engineer",),
                countries=("in", "us"),
                remote_scope="anywhere",
            ),
            adapter=adapter,
        )

        self.assertFalse(result.completed)
        self.assertEqual(result.fetched, 1, f"provider errors: {result.errors}")
        self.assertEqual(result.created, 1)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("in:", result.errors[0])
        self.assertEqual(post.call_count, 1)
        self.assertTrue(
            JobPosting.objects.filter(source_name="Jooble", source_job_id="jooble-us-1").exists()
        )

    @override_settings(
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOOBLE_API_KEY="configured-key",
        JOOBLE_API_COUNTRY="in",
        JOOBLE_API_KEYS="",
    )
    @patch("applications.services.job_discovery.adapters.jooble.requests.post")
    def test_jooble_rejects_empty_keywords_without_request(self, post):
        result = sync_postings(
            SimpleNamespace(
                target_roles=(),
                countries=("in",),
                remote_scope="anywhere",
            ),
            adapter=JoobleAdapter(),
        )

        self.assertFalse(result.completed)
        self.assertEqual(result.fetched, 0)
        self.assertIn("keyword", result.errors[0].casefold())
        post.assert_not_called()

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_global_sync_fetches_once_for_the_application_and_records_audit(self, get_adapters):
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.documentation_url = ""
        adapter.attribution_url = ""
        adapter.search.return_value = ProviderPage(jobs=(_record(),))
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.fetched, 1)
        self.assertEqual(result.created, 1)
        self.assertEqual(result.successful_providers, ["Automated provider"])
        adapter.search.assert_called_once()
        audit = JobProviderSync.objects.get(provider_name="Automated provider")
        self.assertEqual(audit.status, "succeeded")
        self.assertEqual(audit.fetched, 1)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_provider_jobs_are_normalized_and_deduplicated_before_persistence(
        self, get_adapters
    ):
        first = _record(source_id="first")
        first = JobRecord(**{**first.__dict__, "title": "  Python   Engineer  "})
        duplicate = JobRecord(
            **{
                **_record(source_id="second").__dict__,
                "original_url": "https://jobs.example.test/first?utm_source=feed",
            }
        )
        # Tracking parameters are removed before provider records are
        # deduplicated by canonical application URL.
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.return_value = ProviderPage(jobs=(first, duplicate))
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.fetched, 2)
        self.assertEqual(result.created, 1)
        self.assertEqual(result.updated, 1)
        self.assertEqual(JobPosting.objects.count(), 1)
        posting = JobPosting.objects.get()
        self.assertEqual(posting.title, "Python Engineer")
        self.assertEqual(posting.canonical_url, "https://jobs.example.test/first")
        self.assertEqual(JobPostingSource.objects.filter(posting=posting).count(), 1)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_PROVIDER_MAX_RETRIES=0,
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_provider_failure_does_not_expire_existing_listing(self, get_adapters):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)

        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.side_effect = JobProviderTemporaryError("provider unavailable")
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.outcomes[0].status, "failed")
        posting.refresh_from_db()
        self.assertTrue(posting.is_active)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_PROVIDER_MAX_RETRIES=1,
        JOB_PROVIDER_RETRY_BACKOFF_SECONDS=0.25,
    )
    @patch("applications.services.job_discovery.sync.time.sleep")
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_temporary_provider_failure_gets_one_bounded_retry(
        self, get_adapters, sleep
    ):
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.side_effect = [
            JobProviderTemporaryError("temporarily unavailable"),
            ProviderPage(jobs=(_record(),)),
        ]
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.outcomes[0].status, "succeeded")
        self.assertEqual(result.fetched, 1)
        self.assertEqual(adapter.search.call_count, 2)
        sleep.assert_called_once_with(0.25)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Greenhouse,Lever",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_PROVIDER_MAX_RETRIES=0,
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_one_provider_failure_does_not_stop_the_next_provider(self, get_adapters):
        greenhouse = Mock()
        greenhouse.source_name = "Greenhouse"
        greenhouse.is_demo = False
        greenhouse.search.side_effect = JobProviderTemporaryError("unavailable")
        lever = Mock()
        lever.source_name = "Lever"
        lever.is_demo = False
        lever.search.return_value = ProviderPage(jobs=(_record("Lever", "lever-1"),))
        get_adapters.return_value = ([greenhouse, lever], [])

        result = sync_global_postings()

        self.assertEqual(
            [(outcome.provider, outcome.status) for outcome in result.outcomes],
            [("Greenhouse", "failed"), ("Lever", "succeeded")],
        )
        self.assertEqual(result.failed_providers, ["Greenhouse"])
        self.assertTrue(JobPosting.objects.filter(source_name="Lever").exists())

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_DISCOVERY_STALE_AFTER_HOURS=1,
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_later_page_failure_after_update_is_partial_and_does_not_expire(
        self, get_adapters
    ):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)

        updated_record = _record()
        updated_record = JobRecord(
            **{
                **updated_record.__dict__,
                "description": "Build updated Python services.",
            }
        )
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.side_effect = [
            ProviderPage(jobs=(updated_record,), has_more=True),
            RuntimeError("unexpected provider transport failure"),
        ]
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings(max_pages=2)

        self.assertEqual(result.outcomes[0].status, "partial")
        self.assertEqual(result.failed_providers, ["Automated provider"])
        self.assertEqual(result.as_dict()["failed_providers"], ["Automated provider"])
        self.assertEqual(result.updated, 1)
        self.assertEqual(result.expired, 0)
        self.assertEqual(
            result.outcomes[0].errors,
            ["The provider search failed unexpectedly."],
        )
        posting.refresh_from_db()
        self.assertTrue(posting.is_active)
        self.assertEqual(posting.description, "Build updated Python services.")
        audit = JobProviderSync.objects.get(provider_name="Automated provider")
        self.assertEqual(audit.status, "partial")
        self.assertEqual(audit.updated, 1)
        self.assertEqual(audit.expired, 0)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_DISCOVERY_STALE_AFTER_HOURS=1,
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_rejected_listing_makes_run_partial_and_preserves_stale_jobs(
        self, get_adapters
    ):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)
        malformed = JobRecord(
            source_name="Automated provider",
            source_job_id="bad",
            title="",
            company_name="Automated Co",
            description="Missing title",
            original_url="https://jobs.example.test/bad",
        )
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.return_value = ProviderPage(jobs=(malformed,))
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.outcomes[0].status, "partial")
        self.assertEqual(result.outcomes[0].rejected, 1)
        self.assertEqual(result.expired, 0)
        posting.refresh_from_db()
        self.assertTrue(posting.is_active)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="Automated",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_DISCOVERY_STALE_AFTER_HOURS=1,
    )
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_successful_empty_result_expires_only_that_provider(self, get_adapters):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)

        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        adapter.search.return_value = ProviderPage(jobs=())
        get_adapters.return_value = ([adapter], [])

        result = sync_global_postings()

        self.assertEqual(result.outcomes[0].status, "succeeded")
        self.assertEqual(result.expired, 1)
        posting.refresh_from_db()
        self.assertFalse(posting.is_active)

    @override_settings(JOB_DISCOVERY_STALE_AFTER_HOURS=72)
    def test_stale_expiration_uses_a_strict_72_hour_cutoff(self):
        now = timezone.now()
        def distinct_record(source_id):
            record = _record(source_id=source_id)
            return JobRecord(**{**record.__dict__, "company_name": source_id})

        stale, _ = upsert_job_record(distinct_record("older-than-cutoff"))
        boundary, _ = upsert_job_record(distinct_record("at-cutoff"))
        fresh, _ = upsert_job_record(distinct_record("within-cutoff"))
        cutoff = now - datetime.timedelta(hours=72)
        stale_time = cutoff - datetime.timedelta(seconds=1)
        fresh_time = cutoff + datetime.timedelta(seconds=1)
        for posting, observed_at in (
            (stale, stale_time),
            (boundary, cutoff),
            (fresh, fresh_time),
        ):
            JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=observed_at)
            JobPostingSource.objects.filter(posting=posting).update(last_seen_at=observed_at)
        JobProviderSync.objects.create(
            provider_name="Automated provider",
            status="succeeded",
            started_at=now,
            completed_at=now,
        )

        result = expire_stale_job_postings.apply().get()

        self.assertEqual(result["expired"], 1)
        stale.refresh_from_db()
        boundary.refresh_from_db()
        fresh.refresh_from_db()
        self.assertFalse(stale.is_active)
        self.assertTrue(boundary.is_active)
        self.assertTrue(fresh.is_active)

    @override_settings(
        JOB_DISCOVERY_PROVIDERS="greenhouse",
        JOB_DISCOVERY_SYNC_COUNTRIES=("in",),
        JOB_DISCOVERY_SYNC_ROLES=(),
        JOB_DISCOVERY_STALE_AFTER_HOURS=72,
        CELERY_TASK_ALWAYS_EAGER=True,
    )
    @patch("applications.services.job_discovery.sync.get_candidate_resume_data")
    @patch("applications.services.job_discovery.sync.get_configured_adapters")
    def test_regression_ingestion_dedup_match_refresh_api_and_job_matches(
        self, get_adapters, get_resume
    ):
        user = User.objects.create_user(username="pipeline-regression-user")
        record = JobRecord(
            source_name="Greenhouse",
            source_job_id="example:python-engineer-1",
            title="Python Engineer",
            company_name="Example Employer",
            description="Required skills: Python and Django. Build Python services.",
            original_url="https://careers.example-employer.com/jobs/python-engineer-1",
            location="Bengaluru, India",
            country="in",
            work_mode="remote",
            posted_at=timezone.now(),
        )
        adapter = Mock()
        adapter.source_name = "Greenhouse"
        adapter.is_demo = False
        adapter.search.return_value = ProviderPage(jobs=(record,))
        get_adapters.return_value = ([adapter], [])
        get_resume.return_value = ResumeData(skills=["Python", "Django"])

        first_sync = sync_global_postings()
        posting = JobPosting.objects.get(source_name="Greenhouse", source_job_id=record.source_job_id)
        second_sync = sync_global_postings()

        self.assertEqual((first_sync.created, second_sync.created), (1, 0))
        self.assertEqual(JobPosting.objects.filter(source_name="Greenhouse").count(), 1)
        self.assertEqual(
            JobPostingSource.objects.filter(
                posting=posting,
                source_name="Greenhouse",
                source_job_id=record.source_job_id,
            ).count(),
            1,
        )

        client = Client(HTTP_HOST="testserver")
        client.force_login(user)
        with patch("applications.tasks.get_candidate_snapshot", return_value=object()):
            preference_response = client.patch(
                reverse("api_job_preferences"),
                data=json.dumps({"target_roles": ["Python Engineer"]}),
                content_type="application/json",
            )
        self.assertEqual(preference_response.status_code, 200)
        recommendation = JobRecommendation.objects.get(user=user, posting=posting)
        self.assertIsNotNone(recommendation.score)
        self.assertIn("Python", recommendation.matched_skills)

        api_response = client.get(reverse("api_recommended_jobs"), {"page_size": 50})
        self.assertEqual(api_response.status_code, 200)
        item = next(
            item for item in api_response.json()["results"] if item["id"] == posting.pk
        )
        self.assertEqual(item["source"], "Greenhouse")
        self.assertEqual(item["original_url"], record.original_url)
        self.assertEqual(item["recommendation"]["score"], float(recommendation.score))

        page = client.get(reverse("job_matches"), {"query": "Python Engineer"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Python Engineer")
        self.assertContains(page, "Example Employer")
        self.assertContains(page, f'href="{record.original_url}"')

    @override_settings(JOB_DISCOVERY_ENABLED=True, JOB_RECOMMENDATIONS_ENABLED=True)
    @patch("applications.tasks.rebuild_all_recommendations.delay")
    @patch("applications.tasks.sync_global_postings")
    def test_scheduled_task_uses_global_sync_and_queues_recommendations(
        self,
        sync_global,
        rebuild_all,
    ):
        sync_global.return_value = SimpleNamespace(
            cycle_id="cycle-1",
            configuration_errors=[],
            outcomes=[],
            successful_providers=["Automated provider"],
            failed_providers=[],
            created=1,
            updated=0,
            as_dict=lambda: {"cycle_id": "cycle-1"},
        )

        result = scheduled_job_sync.apply().get()

        self.assertEqual(result["status"], "completed")
        sync_global.assert_called_once_with()
        rebuild_all.assert_called_once_with("cycle-1")

    @override_settings(JOB_DISCOVERY_ENABLED=True, JOB_RECOMMENDATIONS_ENABLED=True)
    @patch("applications.tasks.rebuild_all_recommendations.delay")
    @patch("applications.tasks.sync_global_postings")
    def test_partial_provider_with_saved_jobs_queues_recommendations(
        self, sync_global, rebuild_all
    ):
        sync_global.return_value = SimpleNamespace(
            cycle_id="cycle-partial",
            configuration_errors=[],
            outcomes=[ProviderSyncOutcome("Greenhouse", "partial", fetched=1, created=1)],
            successful_providers=[],
            failed_providers=["Greenhouse"],
            created=1,
            updated=0,
            as_dict=lambda: {
                "cycle_id": "cycle-partial",
                "created": 1,
                "failed_providers": ["Greenhouse"],
            },
        )

        result = scheduled_job_sync.apply().get()

        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["failed_providers"], ["Greenhouse"])
        self.assertTrue(result["recommendations_queued"])
        rebuild_all.assert_called_once_with("cycle-partial")

    @override_settings(JOB_DISCOVERY_ENABLED=False)
    @patch("applications.tasks.sync_global_postings")
    def test_disabled_scheduled_sync_never_calls_provider_pipeline(self, sync_global):
        result = scheduled_job_sync.apply().get()
        self.assertEqual(result, {"status": "disabled"})
        sync_global.assert_not_called()

    @override_settings(
        JOB_DISCOVERY_ENABLED=True,
        JOB_DISCOVERY_PROVIDERS="",
        JOB_DISCOVERY_PROVIDER="disabled",
    )
    def test_enabled_schedule_without_a_provider_fails_without_provider_requests(self):
        result = scheduled_job_sync.apply().get()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["configuration_errors"])
        self.assertEqual(result["providers"], [])

    @override_settings(JOB_DISCOVERY_ENABLED=True)
    @patch("applications.tasks.sync_global_postings")
    def test_scheduled_sync_skips_when_manual_refresh_holds_shared_lock(
        self, sync_global
    ):
        token = acquire_job_discovery_lock()
        try:
            result = scheduled_job_sync.apply().get()
        finally:
            release_job_discovery_lock(token)
        self.assertEqual(result, {"status": "skipped", "reason": "already_running"})
        sync_global.assert_not_called()

    def test_manual_refresh_obeys_the_shared_scheduled_sync_lock(self):
        user = User.objects.create_user(username="manual-lock-user")
        adapter = Mock()
        adapter.source_name = "Automated provider"
        adapter.is_demo = False
        token = acquire_job_discovery_lock()
        try:
            with self.assertRaises(JobProviderTemporaryError):
                refresh_for_user(user, adapter=adapter)
        finally:
            release_job_discovery_lock(token)
        adapter.search.assert_not_called()

    def test_users_without_resume_evidence_are_not_processed(self):
        user = User.objects.create_user(username="no-resume")
        result = rebuild_all_recommendations.apply().get()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["updated"], 0)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    @override_settings(JOB_RECOMMENDATION_BATCH_SIZE=2)
    def test_recommendations_process_eligible_users_in_bounded_batches(self):
        for index in range(5):
            user = User.objects.create_user(username=f"batch-user-{index}")
            CandidateResumeSnapshot.objects.create(
                user=user,
                status="ready",
                parsed_resume={"skills": ["Python"]},
            )
        batch_sizes = []

        def record_batch(user_ids, _counts):
            batch_sizes.append(len(user_ids))

        with patch("applications.tasks._process_batch", side_effect=record_batch):
            result = rebuild_all_recommendations.apply().get()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(batch_sizes, [2, 2, 1])

    @patch("applications.tasks.get_candidate_snapshot", return_value=None)
    @patch(
        "applications.tasks.refresh_candidate_snapshot",
        side_effect=Exception("resume storage unavailable"),
    )
    def test_missing_resume_storage_does_not_abort_other_users(
        self,
        refresh_snapshot,
        _get_snapshot,
    ):
        user = User.objects.create_user(username="broken-resume")
        CandidateResumeSnapshot.objects.create(
            user=user,
            status="ready",
            parsed_resume={"skills": ["Python"]},
        )

        result = rebuild_all_recommendations.apply().get()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["failed"], 1)
        refresh_snapshot.assert_called_once()

    def test_expiration_task_uses_latest_successful_provider_sync(self):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)
        JobProviderSync.objects.create(
            provider_name="Automated provider",
            status="succeeded",
            started_at=old,
            completed_at=timezone.now(),
        )

        result = expire_stale_job_postings.apply().get()

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["expired"], 1)

    def test_expiration_task_does_not_use_an_older_success_after_new_failure(self):
        posting, _ = upsert_job_record(_record())
        old = timezone.now() - datetime.timedelta(days=10)
        JobPostingSource.objects.filter(posting=posting).update(last_seen_at=old)
        JobPosting.objects.filter(pk=posting.pk).update(last_seen_at=old)
        JobProviderSync.objects.create(
            provider_name="Automated provider",
            status="succeeded",
            started_at=old,
            completed_at=old,
        )
        JobProviderSync.objects.create(
            provider_name="Automated provider",
            status="failed",
            started_at=timezone.now(),
        )

        result = expire_stale_job_postings.apply().get()

        self.assertEqual(result["expired"], 0)
        posting.refresh_from_db()
        self.assertTrue(posting.is_active)

    @override_settings(JOB_DISCOVERY_ENABLED=True)
    @patch("applications.tasks.sync_global_postings", side_effect=RuntimeError("boom"))
    def test_scheduled_sync_retries_unexpected_failures(self, _sync_global):
        with patch.object(scheduled_job_sync, "retry", side_effect=Retry()) as retry:
            with self.assertRaises(Retry):
                scheduled_job_sync.run()
        retry.assert_called_once()
        self.assertGreaterEqual(retry.call_args.kwargs["countdown"], 60)
