import json
from io import BytesIO
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from applications.models import (
    Company,
    CompanyIntel,
    JobApplication,
    JobPosting,
    JobPostingSource,
    JobPreference,
    JobRecommendation,
    ResearchRun,
    Resume,
    ResumeAnalysis,
    SavedCompany,
    SavedJob,
    UserActivityLog,
    UserSearchHistory,
)


class UserDataIsolationTests(TestCase):
    """Comprehensive test suite verifying complete multi-user data isolation

    across the entire Job Tracker platform.
    """

    def setUp(self):
        cache.clear()
        # Create User A
        self.user_a = User.objects.create_user(
            username="usera",
            email="usera@example.com",
            password="PasswordA123!",
            first_name="Alice",
            last_name="UserA",
        )
        self.profile_a, _ = Profile.objects.get_or_create(user=self.user_a)
        self.profile_a.phone_number = "111-111-1111"
        self.profile_a.headline = "Alice Headline"
        self.profile_a.save()

        # Create User B
        self.user_b = User.objects.create_user(
            username="userb",
            email="userb@example.com",
            password="PasswordB123!",
            first_name="Bob",
            last_name="UserB",
        )
        self.profile_b, _ = Profile.objects.get_or_create(user=self.user_b)
        self.profile_b.phone_number = "222-222-2222"
        self.profile_b.headline = "Bob Headline"
        self.profile_b.save()

        # Clients for each user
        self.client_a = Client()
        self.client_a.login(username="usera", password="PasswordA123!")

        self.client_b = Client()
        self.client_b.login(username="userb", password="PasswordB123!")

        # Shared public reference company and job posting
        self.company_ms = Company.objects.create(
            name="Microsoft",
            domain="microsoft.com",
            website="https://www.microsoft.com",
            country="United States",
            headquarters="Redmond, WA",
            industry="Software",
        )
        self.job_posting = JobPosting.objects.create(
            title="Senior Software Engineer",
            company_name="Microsoft",
            description="Build scalable distributed cloud systems with Python and Django.",
            location="Redmond, WA",
            country="United States",
            work_mode="hybrid",
            is_active=True,
            source_name="Adzuna",
            source_job_id="ms-12345",
            original_url="https://careers.microsoft.com/job/12345",
            canonical_url="https://careers.microsoft.com/job/12345",
        )
        JobPostingSource.objects.create(
            posting=self.job_posting,
            source_name="Adzuna",
            source_job_id="ms-12345",
            source_url="https://careers.microsoft.com/job/12345",
        )

    # 1. User A creates a job application. User B cannot see it.
    def test_job_application_isolation(self):
        app_a = JobApplication.objects.create(
            user=self.user_a,
            company="Microsoft",
            role="Cloud Engineer",
            status="Interview",
            salary="150000",
            applied_date=timezone.now().date(),
        )

        # User A can see it in list and detail
        resp_a_list = self.client_a.get(reverse("application_list"))
        self.assertEqual(resp_a_list.status_code, 200)
        self.assertContains(resp_a_list, "Cloud Engineer")

        resp_a_detail = self.client_a.get(reverse("application_detail", args=[app_a.pk]))
        self.assertEqual(resp_a_detail.status_code, 200)
        self.assertContains(resp_a_detail, "Cloud Engineer")

        # User B CANNOT see it in list
        resp_b_list = self.client_b.get(reverse("application_list"))
        self.assertEqual(resp_b_list.status_code, 200)
        self.assertNotContains(resp_b_list, "Cloud Engineer")

        # User B is denied access to User A's application detail (returns 404)
        resp_b_detail = self.client_b.get(reverse("application_detail", args=[app_a.pk]))
        self.assertEqual(resp_b_detail.status_code, 404)

        # User B cannot edit User A's application
        resp_b_edit = self.client_b.post(
            reverse("application_update", args=[app_a.pk]),
            {"company": "Hacked", "role": "Hacked Role", "status": "Applied"},
        )
        self.assertEqual(resp_b_edit.status_code, 404)
        app_a.refresh_from_db()
        self.assertEqual(app_a.company, "Microsoft")

        # User B cannot delete User A's application
        resp_b_delete = self.client_b.post(reverse("application_delete", args=[app_a.pk]))
        self.assertEqual(resp_b_delete.status_code, 404)
        self.assertTrue(JobApplication.objects.filter(pk=app_a.pk).exists())

    # 2. User A generates Microsoft Company Intelligence. User B cannot access that research record.
    def test_company_intelligence_isolation(self):
        # User A saves private intel for Microsoft
        intel_a = CompanyIntel.objects.create(
            user=self.user_a,
            company=self.company_ms,
            company_name="Microsoft",
            research_data={"tech_stack": ["Python", "Azure", "C#"], "private_notes": "A's secret interview strategy"},
            notes="Focus on Azure architecture questions.",
        )

        # User A can access it via API
        resp_a = self.client_a.get(reverse("api_company_intel_detail", args=[intel_a.pk]))
        self.assertEqual(resp_a.status_code, 200)
        data_a = resp_a.json()
        self.assertEqual(data_a["company_name"], "Microsoft")
        self.assertIn("Azure", data_a["research_data"]["tech_stack"])

        # User B CANNOT access User A's intel detail (returns 404)
        resp_b = self.client_b.get(reverse("api_company_intel_detail", args=[intel_a.pk]))
        self.assertEqual(resp_b.status_code, 404)

        # User B CANNOT see User A's intel in list
        resp_b_list = self.client_b.get(reverse("api_company_intel_list"))
        self.assertEqual(resp_b_list.status_code, 200)
        self.assertEqual(resp_b_list.json()["total"], 0)

        # User B cannot edit or delete User A's intel
        resp_b_update = self.client_b.put(
            reverse("api_company_intel_detail", args=[intel_a.pk]),
            json.dumps({"notes": "Compromised by B"}),
            content_type="application/json",
        )
        self.assertEqual(resp_b_update.status_code, 404)
        intel_a.refresh_from_db()
        self.assertEqual(intel_a.notes, "Focus on Azure architecture questions.")

        resp_b_del = self.client_b.delete(reverse("api_company_intel_detail", args=[intel_a.pk]))
        self.assertEqual(resp_b_del.status_code, 404)
        self.assertTrue(CompanyIntel.objects.filter(pk=intel_a.pk).exists())

    # 3. User A uploads a resume. User B cannot access or download it.
    def test_resume_isolation(self):
        resume_a = Resume.objects.create(
            user=self.user_a,
            title="Alice Cloud Resume",
            target_role="Cloud Architect",
            content={"summary": "Expert in distributed cloud architecture."},
            status="published",
        )

        # User A can preview their resume
        resp_a_preview = self.client_a.get(reverse("resume_builder_preview", args=[resume_a.pk]))
        self.assertEqual(resp_a_preview.status_code, 200)

        # User B CANNOT preview User A's resume (returns 404)
        resp_b_preview = self.client_b.get(reverse("resume_builder_preview", args=[resume_a.pk]))
        self.assertEqual(resp_b_preview.status_code, 404)

        # User B CANNOT duplicate User A's resume
        resp_b_dup = self.client_b.post(reverse("resume_builder_duplicate", args=[resume_a.pk]))
        self.assertEqual(resp_b_dup.status_code, 404)

        # User B CANNOT trigger AI suggestions on User A's resume
        resp_b_ai = self.client_b.post(
            reverse("resume_builder_ai_suggest", args=[resume_a.pk]),
            json.dumps({"section": "summary"}),
            content_type="application/json",
        )
        self.assertEqual(resp_b_ai.status_code, 404)

        # User B CANNOT download resume attached to User A's application
        app_a = JobApplication.objects.create(
            user=self.user_a,
            company="Microsoft",
            role="Architect",
            applied_date=timezone.now().date(),
            resume=SimpleUploadedFile("alice_resume.pdf", b"%PDF-1.4 simulated resume bytes", content_type="application/pdf"),
        )
        resp_b_dl = self.client_b.get(reverse("resume_download", args=[app_a.pk]))
        self.assertEqual(resp_b_dl.status_code, 404)

    # 4. User A generates an ATS report. User B cannot see it.
    def test_resume_analysis_isolation(self):
        analysis_a = ResumeAnalysis.objects.create(
            user=self.user_a,
            analysis_type="ats",
            match_score=88,
            matching_skills=["Python", "Django", "SQL"],
            missing_skills=["Kubernetes"],
            status="completed",
        )

        # User A can see it in history and detail
        resp_a = self.client_a.get(reverse("resume_analysis_detail", args=[analysis_a.pk]))
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, "88")

        # User B CANNOT see User A's ATS analysis (returns 404)
        resp_b = self.client_b.get(reverse("resume_analysis_detail", args=[analysis_a.pk]))
        self.assertEqual(resp_b.status_code, 404)

        # User B CANNOT see User A's analysis in history list
        resp_b_list = self.client_b.get(reverse("resume_analysis"))
        self.assertEqual(resp_b_list.status_code, 200)
        self.assertNotContains(resp_b_list, reverse("resume_analysis_detail", args=[analysis_a.pk]))

        # User B cannot delete User A's analysis
        resp_b_del = self.client_b.post(reverse("resume_analysis_delete", args=[analysis_a.pk]))
        self.assertEqual(resp_b_del.status_code, 404)
        self.assertTrue(ResumeAnalysis.objects.filter(pk=analysis_a.pk).exists())

    # 5. User A saves a job. User B cannot see it in their saved jobs.
    def test_saved_job_isolation(self):
        # User A saves the job
        SavedJob.objects.create(user=self.user_a, posting=self.job_posting)

        # User A sees job as saved
        resp_a = self.client_a.get(reverse("api_jobs"), {"saved": "true"})
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(len(resp_a.json()["results"]), 1)

        # User B does NOT see the job as saved
        resp_b = self.client_b.get(reverse("api_jobs"), {"saved": "true"})
        self.assertEqual(resp_b.status_code, 200)
        self.assertEqual(len(resp_b.json()["results"]), 0)

        # Saving job via toggle for User B does not affect User A
        self.client_b.post(reverse("api_job_save", args=[self.job_posting.pk]))
        self.assertTrue(SavedJob.objects.filter(user=self.user_b, posting=self.job_posting).exists())
        self.assertTrue(SavedJob.objects.filter(user=self.user_a, posting=self.job_posting).exists())

        # User B un-saving the job leaves User A's saved job intact
        self.client_b.post(reverse("api_job_save", args=[self.job_posting.pk]))
        self.assertFalse(SavedJob.objects.filter(user=self.user_b, posting=self.job_posting).exists())
        self.assertTrue(SavedJob.objects.filter(user=self.user_a, posting=self.job_posting).exists())

    # 6. User A changes job preferences. User B's preferences remain unchanged.
    def test_job_preference_isolation(self):
        # User A sets preferences
        pref_a = JobPreference.objects.create(
            user=self.user_a,
            target_roles=["Backend Engineer", "Python Developer"],
            locations=["Seattle", "Remote"],
            work_mode="remote",
            salary_min=140000,
        )
        # User B sets different preferences
        pref_b = JobPreference.objects.create(
            user=self.user_b,
            target_roles=["Frontend Engineer", "React Developer"],
            locations=["New York"],
            work_mode="onsite",
            salary_min=90000,
        )

        # User A updates preferences via API
        update_payload = {
            "target_roles": ["Principal Architect"],
            "locations": ["San Francisco"],
            "work_mode": "hybrid",
            "salary_min": "200000",
        }
        resp = self.client_a.post(
            reverse("api_job_preferences"),
            json.dumps(update_payload),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)

        # Verify User A's preferences updated
        pref_a.refresh_from_db()
        self.assertIn("Principal Architect", pref_a.target_roles)

        # Verify User B's preferences remained completely unaffected
        pref_b.refresh_from_db()
        self.assertIn("Frontend Engineer", pref_b.target_roles)
        self.assertEqual(pref_b.locations, ["New York"])
        self.assertEqual(pref_b.work_mode, "onsite")
        self.assertEqual(pref_b.salary_min, 90000)

    # 7. User A updates their profile. User B's profile remains unchanged.
    def test_profile_isolation(self):
        # User A updates profile
        self.profile_a.headline = "Senior Cloud Architect at TechCorp"
        self.profile_a.bio = "Alice's extensive background in cloud."
        self.profile_a.save()

        # User B's profile must be unchanged
        self.profile_b.refresh_from_db()
        self.assertEqual(self.profile_b.headline, "Bob Headline")
        self.assertEqual(self.profile_b.bio, "")

        # Profile view renders only the logged in user's profile
        resp_a = self.client_a.get(reverse("profile"))
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, "Alice")
        self.assertNotContains(resp_a, "Bob Headline")

        resp_b = self.client_b.get(reverse("profile"))
        self.assertEqual(resp_b.status_code, 200)
        self.assertContains(resp_b, "Bob")
        self.assertNotContains(resp_b, "Alice's extensive background in cloud.")

    # 8. User A creates an activity log. User B cannot access it.
    def test_activity_log_isolation(self):
        log_a = UserActivityLog.objects.create(
            user=self.user_a,
            activity_type="application",
            action="application_created",
            description="Alice applied for Senior Cloud Architect",
            metadata={"secret_application_id": 9999},
        )

        # User A can see their activity log
        resp_a = self.client_a.get(reverse("api_user_activities"))
        self.assertEqual(resp_a.status_code, 200)
        data_a = resp_a.json()
        self.assertEqual(len(data_a["results"]), 1)
        self.assertEqual(data_a["results"][0]["description"], "Alice applied for Senior Cloud Architect")

        # User B CANNOT see User A's activity log
        resp_b = self.client_b.get(reverse("api_user_activities"))
        self.assertEqual(resp_b.status_code, 200)
        data_b = resp_b.json()
        self.assertEqual(len(data_b["results"]), 0)

    # 9. User B attempts IDOR to access User A's private API endpoint. Access must be denied (404).
    def test_idor_prevention_across_all_endpoints(self):
        # User A creates various private records
        app_a = JobApplication.objects.create(
            user=self.user_a,
            company="Google",
            role="Staff SRE",
            applied_date=timezone.now().date(),
        )
        resume_a = Resume.objects.create(user=self.user_a, title="Staff SRE Resume", content={"summary": "SRE"})
        analysis_a = ResumeAnalysis.objects.create(user=self.user_a, analysis_type="ats", match_score=95)
        intel_a = CompanyIntel.objects.create(user=self.user_a, company_name="Google", notes="Confidential notes")

        # Test IDOR across all of User A's resources using User B's client
        idor_targets = [
            ("GET", reverse("application_detail", args=[app_a.pk])),
            ("GET", reverse("application_update", args=[app_a.pk])),
            ("POST", reverse("application_delete", args=[app_a.pk])),
            ("GET", reverse("resume_download", args=[app_a.pk])),
            ("GET", reverse("resume_builder_preview", args=[resume_a.pk])),
            ("POST", reverse("resume_builder_duplicate", args=[resume_a.pk])),
            ("POST", reverse("resume_builder_ai_suggest", args=[resume_a.pk])),
            ("GET", reverse("resume_analysis_detail", args=[analysis_a.pk])),
            ("POST", reverse("resume_analysis_delete", args=[analysis_a.pk])),
            ("GET", reverse("api_company_intel_detail", args=[intel_a.pk])),
            ("PUT", reverse("api_company_intel_detail", args=[intel_a.pk])),
            ("DELETE", reverse("api_company_intel_detail", args=[intel_a.pk])),
        ]

        for method, url in idor_targets:
            with self.subTest(method=method, url=url):
                if method == "GET":
                    resp = self.client_b.get(url)
                elif method == "POST":
                    resp = self.client_b.post(url)
                elif method == "PUT":
                    resp = self.client_b.put(url, "{}", content_type="application/json")
                elif method == "DELETE":
                    resp = self.client_b.delete(url)
                # Every single endpoint must reject User B with 404 (or 403)
                self.assertIn(resp.status_code, (403, 404), f"IDOR vulnerability on {method} {url} returned {resp.status_code}")

    # 10. Dashboard isolation & Account switching in the same browser session
    def test_dashboard_isolation_and_account_switching(self):
        today = timezone.now().date()
        # User A has 3 applications (1 Interview, 1 Applied, 1 Offer)
        JobApplication.objects.create(user=self.user_a, company="Company 1", role="Role 1", status="Interview", applied_date=today)
        JobApplication.objects.create(user=self.user_a, company="Company 2", role="Role 2", status="Applied", applied_date=today)
        JobApplication.objects.create(user=self.user_a, company="Company 3", role="Role 3", status="Offer", applied_date=today)

        # User B has NO applications
        browser = Client()

        # Step 1: User A logs in on this browser
        browser.login(username="usera", password="PasswordA123!")
        resp_a = browser.get(reverse("dashboard"))
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(resp_a.context["total_applications"], 3)
        self.assertEqual(resp_a.context["interview_count"], 1)
        self.assertEqual(resp_a.context["applied_count"], 1)
        self.assertEqual(resp_a.context["offer_count"], 1)

        # Step 2: User A logs out
        logout_resp = browser.post(reverse("logout"))
        self.assertEqual(logout_resp.status_code, 302)

        # Step 3: User B logs in using the SAME browser client
        browser.login(username="userb", password="PasswordB123!")
        resp_b = browser.get(reverse("dashboard"))
        self.assertEqual(resp_b.status_code, 200)

        # User B's dashboard must NOT display any of User A's stats or applications
        self.assertEqual(resp_b.context["total_applications"], 0)
        self.assertEqual(resp_b.context["interview_count"], 0)
        self.assertEqual(resp_b.context["applied_count"], 0)
        self.assertEqual(resp_b.context["offer_count"], 0)
        self.assertEqual(len(resp_b.context["recent_applications"]), 0)
        self.assertEqual(len(resp_b.context["upcoming_interviews"]), 0)

    # 11. User-specific cache key isolation
    def test_cache_keys_are_isolated_by_user(self):
        cache_key_a = f"user:{self.user_a.pk}:company_intel:microsoft"
        cache_key_b = f"user:{self.user_b.pk}:company_intel:microsoft"

        cache.set(cache_key_a, {"user": "Alice", "data": "Alice's Microsoft Intel"})
        cache.set(cache_key_b, {"user": "Bob", "data": "Bob's Microsoft Intel"})

        # Different cache entries must not overwrite each other
        self.assertNotEqual(cache.get(cache_key_a), cache.get(cache_key_b))
        self.assertEqual(cache.get(cache_key_a)["user"], "Alice")
        self.assertEqual(cache.get(cache_key_b)["user"], "Bob")
