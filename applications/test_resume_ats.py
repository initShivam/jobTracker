import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Profile
from applications.models import JobPosting, ResumeAnalysis, SavedJob
from applications.services.resume_ats import analyze_ats_resume
from applications.storage import PrivateAnalysisStorage
from applications.tests import _text_pdf


def upload_pdf(text="Candidate Name\ncandidate@example.com\n+1 555 123 4567\n\nSUMMARY\nExperienced developer\n\nEXPERIENCE\nDeveloper\n\nEDUCATION\nBSc\n\nSKILLS\nPython, SQL"):
    return SimpleUploadedFile("resume.pdf", _text_pdf(text), "application/pdf")


@override_settings(GROQ_API_KEY=None)
class ResumeAnalysisModesTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = PrivateAnalysisStorage(location=Path(self.tmp.name) / "analysis")
        self.storage_patch = patch.object(ResumeAnalysis._meta.get_field("resume"), "storage", self.storage)
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        self.user = User.objects.create_user(username="mode-owner", password="secret")
        self.profile = Profile.objects.get(user=self.user)
        self.client.force_login(self.user)
        self.url = reverse("resume_analysis_submit")

    def test_ats_mode_runs_without_job_description_and_stores_separate_type(self):
        result = {"parsed_resume": {"detected_sections": {}}, "score": 72.5, "score_factors": [], "improvement_suggestions": ["Add skills."], "final_verdict": "General ATS check."}
        with patch("applications.views.analyze_ats_resume", return_value=result) as scorer, patch("applications.views.run_resume_analysis") as job_pipeline:
            response = self.client.post(self.url, {"analysis_type": "ats", "resume_source": "upload", "resume_file": upload_pdf()})
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.analysis_type, "ats")
        self.assertEqual(analysis.job_description, "")
        self.assertEqual(float(analysis.match_score), 72.5)
        self.assertEqual(analysis.scoring_model_version, "ats_structure_v1")
        scorer.assert_called_once()
        job_pipeline.assert_not_called()

    def test_job_match_requires_a_nonempty_job_description(self):
        response = self.client.post(self.url, {"analysis_type": "job_match", "resume_source": "upload", "resume_file": upload_pdf()})
        self.assertEqual(response.status_code, 200)
        self.assertIn("job_description", response.context["form"].errors)
        self.assertFalse(ResumeAnalysis.objects.exists())

    def test_job_match_still_uses_existing_pipeline_and_stores_type(self):
        from applications.tests import _analysis_result
        description = "We need a Python developer with Django experience and strong SQL skills."
        with patch("applications.views.run_resume_analysis", return_value=_analysis_result()) as pipeline:
            response = self.client.post(self.url, {"analysis_type": "job_match", "resume_source": "upload", "resume_file": upload_pdf(), "job_description": description})
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.analysis_type, "job_match")
        self.assertEqual(analysis.job_description, description)
        self.assertEqual(analysis.scoring_model_version, "job_match_v1")
        pipeline.assert_called_once()

    def test_job_match_can_use_owned_saved_job_description(self):
        from applications.tests import _analysis_result
        url = "https://example.test/jobs/python-role"
        posting = JobPosting.objects.create(title="Python Role", company_name="Example", description="Build Python services using Django and PostgreSQL.", original_url=url, canonical_url=url, source_name="Test", description_fingerprint="e" * 64)
        SavedJob.objects.create(user=self.user, posting=posting)
        with patch("applications.views.run_resume_analysis", return_value=_analysis_result()) as pipeline:
            response = self.client.post(self.url, {"analysis_type": "job_match", "resume_source": "upload", "resume_file": upload_pdf(), "job_posting": posting.pk})
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.source_job_id, posting.pk)
        self.assertEqual(analysis.job_description, posting.description)
        pipeline.assert_called_once()

    def test_ats_scoring_is_deterministic_and_has_no_job_keyword_category(self):
        first = analyze_ats_resume(upload_pdf())
        second = analyze_ats_resume(upload_pdf())
        self.assertEqual(first["score"], second["score"])
        self.assertEqual({factor["key"] for factor in first["score_factors"]}, {"parsing", "structure", "contact", "readability"})
        self.assertNotIn("matching_skills", first)
        self.assertGreater(first["score"], 0)

    def test_resume_analysis_page_exposes_both_modes(self):
        response = self.client.get(reverse("resume_analysis"))
        self.assertContains(response, "ATS Score")
        self.assertContains(response, "Job-Specific Analysis")
        self.assertContains(response, "data-analysis-mode=\"ats\"")
        self.assertContains(response, "data-analysis-mode=\"job_match\"")

    def test_ats_results_are_private_to_the_analysis_owner(self):
        analysis = ResumeAnalysis.objects.create(user=self.user, analysis_type="ats", status="completed", match_score=67)
        self.assertEqual(self.client.get(reverse("resume_analysis_detail", args=[analysis.pk])).status_code, 200)
        other = User.objects.create_user(username="other-mode-owner", password="secret")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("resume_analysis_detail", args=[analysis.pk])).status_code, 404)

