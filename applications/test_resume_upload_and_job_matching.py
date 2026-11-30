"""End-to-end tests for resume upload, information extraction, and job matching."""

from datetime import datetime, timezone
from io import BytesIO
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from applications.models import (
    CandidateResumeSnapshot,
    JobPosting,
    JobRecommendation,
)
from applications.services.resume_ai import (
    heuristic_parse_resume,
    parse_resume,
)
from applications.services.resume_extractor import extract_resume_text
from applications.services.resume_profile_import import extract_profile_suggestions
from applications.services.job_discovery.profile_evidence import (
    get_candidate_snapshot,
    refresh_candidate_snapshot,
)
from applications.services.job_discovery.sync import rebuild_recommendations


from applications.tests import _text_pdf


class HeuristicResumeExtractionTest(TestCase):
    def test_heuristic_parser_extracts_all_fields_without_ai(self):
        resume_text = (
            "Samantha Taylor\n"
            "Senior Python Engineer\n"
            "samantha.taylor@example.com\n"
            "+1 (555) 234-5678\n"
            "San Francisco, CA\n"
            "https://linkedin.com/in/samanthataylor\n"
            "https://github.com/staylor\n"
            "https://samanthataylor.dev\n\n"
            "SKILLS\n"
            "Python, Django, PostgreSQL, Docker, React, REST APIs, Git\n\n"
            "EXPERIENCE\n"
            "Lead Backend Developer (2020 - 2024)\n"
            "Designed and built distributed microservices using Django and PostgreSQL.\n\n"
            "EDUCATION\n"
            "Bachelor of Science in Computer Science, Stanford University\n\n"
            "PROJECTS\n"
            "AI Job Search Automation\n"
            "Engineered matching algorithms for job recommendations.\n"
        )
        parsed = heuristic_parse_resume(resume_text)

        self.assertEqual(parsed.name, "Samantha Taylor")
        self.assertEqual(parsed.email, "samantha.taylor@example.com")
        self.assertIn("555", parsed.phone)
        self.assertIn("Python", parsed.headline)
        self.assertIn("Python", parsed.skills)
        self.assertIn("Django", parsed.skills)
        self.assertIn("PostgreSQL", parsed.skills)
        self.assertIn("Docker", parsed.skills)
        self.assertGreaterEqual(parsed.total_experience_years, 3.0)
        self.assertTrue(len(parsed.education) > 0)
        self.assertTrue(len(parsed.experiences) > 0)

    def test_parse_resume_falls_back_when_ai_key_absent(self):
        with override_settings(GROQ_API_KEY=None):
            parsed = parse_resume(
                "Marcus Vance\n"
                "Data Analyst\n"
                "marcus@example.com\n"
                "Python, SQL, Pandas\n"
                "3 years experience"
            )
            self.assertEqual(parsed.name, "Marcus Vance")
            self.assertEqual(parsed.email, "marcus@example.com")
            self.assertIn("Python", parsed.skills)
            self.assertIn("Pandas", parsed.skills)
            self.assertEqual(parsed.total_experience_years, 3.0)


class ResumeUploadAndJobMatchingEndToEndTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="jobseeker",
            email="jobseeker@example.com",
            password="StrongPassword123!",
            is_active=True,
        )
        self.client = Client()
        self.client.login(username="jobseeker", password="StrongPassword123!")

        # Create sample job postings
        self.posting1 = JobPosting.objects.create(
            source_name="Greenhouse",
            source_job_id="acme:job-py-01",
            title="Senior Python Backend Engineer",
            company_name="Acme Tech",
            description="We need a Senior Python Engineer with Django, PostgreSQL, and Docker. 3+ years experience.",
            original_url="https://acme.com/jobs/py-01?gh_jid=101",
            canonical_url="https://acme.com/jobs/py-01?gh_jid=101",
            location="India",
            country="in",
            work_mode="remote",
            is_active=True,
            requirements={
                "role": "Senior Python Backend Engineer",
                "required_skills": ["Python", "Django", "PostgreSQL"],
                "preferred_skills": ["Docker"],
                "minimum_experience": 3.0,
                "education_requirement": ["Bachelor degree in Computer Science"],
                "extraction_method": "deterministic_heuristic",
            },
            requirements_status="ready",
        )
        from applications.models import JobPostingSource
        JobPostingSource.objects.create(
            posting=self.posting1,
            source_name="Greenhouse",
            source_job_id="acme:job-py-01",
            source_url=self.posting1.canonical_url,
        )

    def test_profile_upload_and_job_matching_pipeline(self):
        pdf_data = _text_pdf(
            "Samantha Taylor\n"
            "Senior Python Engineer\n"
            "samantha.taylor@example.com\n"
            "Python, Django, PostgreSQL, Docker\n"
            "5 years experience"
        )
        upload_file = SimpleUploadedFile("my_resume.pdf", pdf_data, content_type="application/pdf")

        # 1. Upload resume to profile
        response = self.client.post(
            reverse("profile"),
            {
                "phone_number": "+1 555-0199",
                "headline": "Senior Python Engineer",
                "resume": upload_file,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.user.profile.refresh_from_db()
        self.assertTrue(bool(self.user.profile.resume))

        # 2. Extract profile suggestions from resume
        with self.user.profile.resume.open("rb") as f:
            suggestions = extract_profile_suggestions(f)
        self.assertEqual(suggestions["first_name"], "Samantha")
        self.assertEqual(suggestions["last_name"], "Taylor")
        self.assertEqual(suggestions["email"], "samantha.taylor@example.com")

        # 3. Refresh candidate snapshot
        snapshot = refresh_candidate_snapshot(self.user)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.status, "ready")
        self.assertIn("Python", snapshot.parsed_resume.get("skills", []))
        self.assertIn("Django", snapshot.parsed_resume.get("skills", []))

        # 4. Rebuild recommendations
        recs_count = rebuild_recommendations(self.user)
        self.assertGreaterEqual(recs_count, 1)

        # 5. Check recommendations in database
        recommendation = JobRecommendation.objects.filter(
            user=self.user, posting=self.posting1
        ).first()
        self.assertIsNotNone(recommendation)
        self.assertFalse(recommendation.hard_disqualified)
        self.assertIn("Python", recommendation.matched_skills)
        self.assertIn("Django", recommendation.matched_skills)
        self.assertGreater(recommendation.score, 50.0)

        # 6. Verify Job Matches page renders recommendations cleanly
        matches_response = self.client.get(reverse("job_matches"))
        self.assertEqual(matches_response.status_code, 200)
        self.assertContains(matches_response, "Senior Python Backend Engineer")
        self.assertContains(matches_response, "Acme Tech")
