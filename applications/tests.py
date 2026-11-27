import datetime
import io
import json
from django import forms
from django.test import TestCase, Client
from django.test import override_settings
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from types import SimpleNamespace
from unittest.mock import Mock, patch

from docx import Document
from pypdf import PdfWriter

from applications.forms import ResumeAnalysisForm
from applications.models import JobApplication, ResumeAnalysis
from applications.storage import PrivateAnalysisStorage
from applications.validators import validate_resume_upload
from applications.services.resume_ai import (
    AIConfigurationError,
    AIServiceError,
    AnalysisNarrative,
    EducationAnalysis,
    ExperienceAnalysis,
    JobRequirements,
    Project,
    ResumeData,
    ResumeAnalysisError,
    Experience,
    get_configured_model,
    parse_job_description,
    parse_resume,
)
from applications.services.resume_extractor import (
    ResumeExtractionError,
    extract_resume_text,
)
from applications.services.resume_matching import calculate_match
from applications.services.resume_pipeline import run_resume_analysis


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_app(user, company="Acme Corp"):
    """Create a minimal JobApplication belonging to *user*."""
    return JobApplication.objects.create(
        user=user,
        company=company,
        role="Backend Engineer",
        status="Applied",
        applied_date=datetime.date.today(),
        application_source="LinkedIn",
    )


def _https_client():
    """Return a test Client that presents an X-Forwarded-Proto: https header."""
    return Client(
        headers={"x-forwarded-proto": "https"},
        SERVER_NAME="testserver",
    )


# ---------------------------------------------------------------------------
# Multi-user data isolation
# ---------------------------------------------------------------------------

class MultiUserDataIsolationTest(TestCase):
    def setUp(self):
        self.client_a = _https_client()
        self.client_b = _https_client()

        self.user_a = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            password="AlicePassword123!",
        )
        self.user_b = User.objects.create_user(
            username="bob",
            email="bob@example.com",
            password="BobPassword123!",
        )

        self.app_a = _make_app(self.user_a)

    def test_unauthenticated_access_redirects_to_login(self):
        client = _https_client()
        response = client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

        response = client.get(reverse("application_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_user_cannot_see_other_user_applications_in_list(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.get(reverse("application_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Acme Corp")
        self.assertNotContains(response, "Backend Engineer")

    def test_user_cannot_view_other_user_application_detail(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.get(
            reverse("application_detail", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 404)

    def test_user_cannot_update_other_user_application(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.post(
            reverse("application_update", kwargs={"pk": self.app_a.pk}),
            data={
                "company": "Hacked Corp",
                "role": "Malicious Role",
                "status": "Applied",
                "applied_date": datetime.date.today(),
                "application_source": "LinkedIn",
            },
        )
        self.assertEqual(response.status_code, 404)
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.company, "Acme Corp")

    def test_user_cannot_delete_other_user_application(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.post(
            reverse("application_delete", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(JobApplication.objects.filter(pk=self.app_a.pk).exists())

    def test_user_can_access_own_application(self):
        self.client_a.login(username="alice", password="AlicePassword123!")
        response = self.client_a.get(
            reverse("application_detail", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Acme Corp")


class LocalDevelopmentHostTest(TestCase):
    def test_localhost_is_allowed_when_debugging(self):
        response = Client(HTTP_HOST="localhost:8000").get(reverse("landing"))
        self.assertEqual(response.status_code, 200)


# ---------------------------------------------------------------------------
# Resume authorization
# ---------------------------------------------------------------------------

class ResumeAuthorizationTest(TestCase):
    def setUp(self):
        self.client_a = _https_client()
        self.client_b = _https_client()

        self.user_a = User.objects.create_user(
            username="alice_r",
            email="alice_r@example.com",
            password="AlicePassword123!",
        )
        self.user_b = User.objects.create_user(
            username="bob_r",
            email="bob_r@example.com",
            password="BobPassword123!",
        )

        # Application without a resume
        self.app_no_resume = _make_app(self.user_a, company="NoResumeCorp")

        # Application with a fake in-memory resume file
        self.app_with_resume = _make_app(self.user_a, company="ResumeCorp")
        fake_pdf = io.BytesIO(b"%PDF-1.4 fake content")
        fake_pdf.name = "resume.pdf"
        self.app_with_resume.resume.save("resume.pdf", fake_pdf, save=True)

    def tearDown(self):
        # Clean up uploaded test file
        if self.app_with_resume.resume:
            try:
                self.app_with_resume.resume.delete(save=False)
            except Exception:
                pass

    def test_anonymous_user_redirected_to_login_for_resume(self):
        """Anonymous GET on resume_download redirects to login (not 404)."""
        client = _https_client()
        url = reverse("resume_download", kwargs={"pk": self.app_with_resume.pk})
        response = client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_owner_can_download_resume(self):
        """Authenticated owner gets a file response (200)."""
        self.client_a.login(username="alice_r", password="AlicePassword123!")
        url = reverse("resume_download", kwargs={"pk": self.app_with_resume.pk})
        response = self.client_a.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.get("Content-Disposition", ""))

    def test_other_user_cannot_download_resume(self):
        """User B cannot download User A's resume — must get 404."""
        self.client_b.login(username="bob_r", password="BobPassword123!")
        url = reverse("resume_download", kwargs={"pk": self.app_with_resume.pk})
        response = self.client_b.get(url)
        self.assertEqual(response.status_code, 404)

    def test_missing_resume_returns_404(self):
        """Requesting resume download when no file is stored returns 404."""
        self.client_a.login(username="alice_r", password="AlicePassword123!")
        url = reverse("resume_download", kwargs={"pk": self.app_no_resume.pk})
        response = self.client_a.get(url)
        self.assertEqual(response.status_code, 404)

    def test_nonexistent_application_returns_404(self):
        """Requesting resume for a non-existent pk returns 404."""
        self.client_a.login(username="alice_r", password="AlicePassword123!")
        url = reverse("resume_download", kwargs={"pk": 99999})
        response = self.client_a.get(url)
        self.assertEqual(response.status_code, 404)


# ---------------------------------------------------------------------------
# Upload validation (form-level)
# ---------------------------------------------------------------------------

class ResumeUploadValidationTest(TestCase):
    """Test the JobApplicationForm.clean_resume() validator."""

    def _base_post_data(self):
        return {
            "company": "TestCo",
            "role": "Engineer",
            "status": "Applied",
            "applied_date": datetime.date.today().isoformat(),
            "application_source": "LinkedIn",
            "employment_type": "Full Time",
        }

    def setUp(self):
        self.user = User.objects.create_user(
            username="uploader",
            email="uploader@example.com",
            password="UploaderPass123!",
        )
        self.client = _https_client()
        self.client.login(username="uploader", password="UploaderPass123!")
        self.url = reverse("application_create")

    def test_valid_pdf_upload_accepted(self):
        """A small valid .pdf file should create the application."""
        fake_pdf = io.BytesIO(b"%PDF-1.4 fake content")
        fake_pdf.name = "cv.pdf"
        data = self._base_post_data()
        data["resume"] = fake_pdf
        response = self.client.post(self.url, data, format="multipart")
        # Should redirect on success (302 to application_list)
        self.assertIn(response.status_code, [200, 302])
        if response.status_code == 302:
            self.assertTrue(JobApplication.objects.filter(company="TestCo").exists())

    def test_invalid_extension_rejected(self):
        """A .exe file should be rejected with a validation error."""
        fake_exe = io.BytesIO(b"MZ fake executable")
        fake_exe.name = "virus.exe"
        data = self._base_post_data()
        data["resume"] = fake_exe
        response = self.client.post(self.url, data, format="multipart")
        self.assertEqual(response.status_code, 200)  # Form re-rendered
        self.assertContains(response, "Only PDF, DOC and DOCX files are allowed.")
        self.assertFalse(JobApplication.objects.filter(company="TestCo").exists())

    def test_oversized_file_rejected(self):
        """A file larger than 5 MB should be rejected."""
        big_file = io.BytesIO(b"a" * (5 * 1024 * 1024 + 1))
        big_file.name = "big_resume.pdf"
        data = self._base_post_data()
        data["resume"] = big_file
        response = self.client.post(self.url, data, format="multipart")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Resume size cannot exceed 5 MB.")
        self.assertFalse(JobApplication.objects.filter(company="TestCo").exists())


# ---------------------------------------------------------------------------
# Resume Analysis feature
# ---------------------------------------------------------------------------

def _text_pdf(text="Python and Django"):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode())
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode()
    )
    return bytes(output)


def _docx_bytes(text="Python and Django"):
    document = Document()
    document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    output.name = "resume.docx"
    output.seek(0)
    return output


class ResumeExtractionTest(TestCase):
    def test_valid_pdf_is_read(self):
        resume = io.BytesIO(_text_pdf())
        resume.name = "resume.pdf"
        self.assertIn("Python and Django", extract_resume_text(resume))

    def test_valid_docx_is_read(self):
        self.assertIn("Python and Django", extract_resume_text(_docx_bytes()))

    def test_unsupported_format_is_rejected(self):
        resume = io.BytesIO(b"legacy document")
        resume.name = "resume.doc"
        with self.assertRaises(ResumeExtractionError):
            extract_resume_text(resume)

    def test_corrupt_and_empty_documents_are_rejected(self):
        corrupt = io.BytesIO(b"%PDF-1.4 not a real document")
        corrupt.name = "resume.pdf"
        with self.assertRaises(ResumeExtractionError):
            extract_resume_text(corrupt)

        empty_pdf = io.BytesIO()
        PdfWriter().write(empty_pdf)
        empty_pdf.name = "empty.pdf"
        with self.assertRaises(ResumeExtractionError):
            extract_resume_text(empty_pdf)

        corrupt_docx = io.BytesIO(b"PK but not a zip")
        corrupt_docx.name = "resume.docx"
        with self.assertRaises(ResumeExtractionError):
            extract_resume_text(corrupt_docx)

    def test_scanned_or_image_only_pdf_is_reported_as_unreadable(self):
        output = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.write(output)
        output.name = "scanned.pdf"
        output.seek(0)
        with self.assertRaisesRegex(ResumeExtractionError, "No readable text"):
            extract_resume_text(output)


class ResumeMatchingTest(TestCase):
    def test_matching_is_case_insensitive_and_score_is_bounded(self):
        job = JobRequirements(
            role="Backend Engineer",
            required_skills=["Python", "PostgreSQL"],
            preferred_skills=["Django"],
        )
        resume = ResumeData(skills=["python", "django"])
        result = calculate_match(job, resume)
        self.assertEqual(result["matching_skills"], ["Python", "Django"])
        self.assertEqual(result["missing_skills"], ["PostgreSQL"])
        self.assertGreaterEqual(result["score"], 0)
        self.assertLessEqual(result["score"], 100)

    def test_unknown_experience_and_education_are_not_failures(self):
        job = JobRequirements(
            required_skills=["Python"],
            minimum_experience=3,
            education_requirement=["Computer Science"],
        )
        result = calculate_match(job, ResumeData(skills=["Python"]))
        self.assertIsNone(result["experience_met"])
        self.assertIsNone(result["education_met"])
        self.assertEqual(
            [factor["name"] for factor in result["score_factors"]],
            ["Required skills", "Experience", "Education"],
        )
        self.assertEqual(
            [factor["status"] for factor in result["score_factors"]],
            ["evaluated", "insufficient_information", "insufficient_information"],
        )
        self.assertEqual(result["score"], 100)


class ResumeMatchingAuditTest(TestCase):
    def test_strong_candidate_includes_project_skills_and_suitable_education(self):
        result = calculate_match(
            JobRequirements(
                required_skills=["Python", "Django REST Framework"],
                preferred_skills=["PostgreSQL"],
                minimum_experience=2,
                education_requirement=["Bachelor's degree in Computer Science"],
            ),
            ResumeData(
                skills=["Python"],
                professional_experience_years=3,
                education=["B.Tech in Computer Science, 2024"],
                projects=[Project(name="API", skills_used=["DRF", "Postgres"])],
            ),
        )
        self.assertEqual(result["matching_required_skills"], ["Python", "Django REST Framework"])
        self.assertEqual(result["matching_preferred_skills"], ["PostgreSQL"])
        self.assertEqual(result["missing_skills"], [])
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["score_confidence"], 100)

    def test_common_abbreviations_are_canonicalized(self):
        job = JobRequirements(
            required_skills=[
                "JavaScript",
                "PostgreSQL",
                "Machine Learning",
                "Natural Language Processing",
                "Large Language Models",
                "Retrieval-Augmented Generation",
                "Django REST Framework",
            ]
        )
        resume = ResumeData(
            skills=["JS", "Postgres", "ML", "NLP", "LLMs", "RAG", "DRF"]
        )
        result = calculate_match(job, resume)
        self.assertEqual(result["missing_required_skills"], [])
        self.assertEqual(result["score"], 100)

    def test_partial_required_coverage_reports_missing_requirements(self):
        result = calculate_match(
            JobRequirements(required_skills=["Python", "Django", "PostgreSQL"]),
            ResumeData(skills=["Python"]),
        )
        self.assertEqual(result["matching_required_skills"], ["Python"])
        self.assertEqual(result["missing_required_skills"], ["Django", "PostgreSQL"])
        self.assertEqual(result["score_factors"][0]["score"], 33.33)

    def test_composite_job_skill_items_are_scored_as_explicit_atomic_skills(self):
        result = calculate_match(
            JobRequirements(
                required_skills=[
                    "Familiarity with NumPy, Pandas, Scikit-learn, TensorFlow or PyTorch"
                ]
            ),
            ResumeData(skills=["NumPy", "Pandas", "Scikit-learn"]),
        )
        self.assertEqual(
            result["matching_required_skills"], ["NumPy", "Pandas", "Scikit-learn"]
        )
        self.assertEqual(result["score_factors"][0]["score"], 60)
        self.assertEqual(result["missing_required_skills"], ["TensorFlow", "PyTorch"])

    def test_projects_can_prove_skills_but_do_not_satisfy_experience_duration(self):
        result = calculate_match(
            JobRequirements(
                required_skills=["Python", "Django"],
                minimum_experience=2,
            ),
            ResumeData(
                skills=[],
                professional_experience_years=0,
                projects=[Project(name="Tracker", skills_used=["Python", "Django"])],
            ),
        )
        self.assertEqual(result["matching_required_skills"], ["Python", "Django"])
        self.assertIs(result["experience_met"], False)
        self.assertEqual(result["score"], 78.57)

    def test_ongoing_degree_is_distinguished_from_unrelated_education(self):
        result = calculate_match(
            JobRequirements(education_requirement=["Bachelor's degree in Computer Science"]),
            ResumeData(education=["B.Tech in Computer Science (ongoing)"]),
        )
        self.assertEqual(result["education_assessment"], "ongoing")
        self.assertIsNone(result["education_met"])
        self.assertEqual(result["score_factors"][0]["score"], 50)

    def test_equivalent_degree_written_differently_is_recognized(self):
        result = calculate_match(
            JobRequirements(education_requirement=["Bachelor of Science in Computer Science"]),
            ResumeData(education=["B.Tech in Computer Science and Engineering"]),
        )
        self.assertEqual(result["education_assessment"], "meets")
        self.assertIs(result["education_met"], True)

    def test_required_and_preferred_are_disjoint_and_education_is_not_a_skill(self):
        result = calculate_match(
            JobRequirements(
                required_skills=["Python"],
                preferred_skills=["Python", "Bachelor degree in Computer Science"],
            ),
            ResumeData(skills=["Python"]),
        )
        self.assertEqual([factor["name"] for factor in result["score_factors"]], ["Required skills"])
        self.assertEqual(result["matching_skills"], ["Python"])

    def test_missing_structured_fields_are_insufficient_not_zero(self):
        result = calculate_match(
            JobRequirements(
                required_skills=["Python"],
                minimum_experience=2,
                education_requirement=["Computer Science"],
            ),
            ResumeData(name="Candidate"),
        )
        self.assertIsNone(result["score"])
        self.assertEqual(result["score_status"], "insufficient_information")
        self.assertEqual(result["missing_skills"], [])
        self.assertTrue(all(factor["score"] is None for factor in result["score_factors"]))

    def test_substring_like_skills_do_not_match_unrelated_names(self):
        result = calculate_match(
            JobRequirements(required_skills=["Java", "SQL"]),
            ResumeData(skills=["JavaScript", "NoSQL"]),
        )
        self.assertEqual(result["matching_skills"], [])
        self.assertEqual(result["missing_required_skills"], ["Java", "SQL"])
        self.assertEqual(result["score"], 0)

    def test_empty_job_requirements_have_no_numeric_score(self):
        result = calculate_match(JobRequirements(), ResumeData(skills=["Python"]))
        self.assertIsNone(result["score"])
        self.assertIsNone(result["score_confidence"])
        self.assertEqual(result["score_status"], "insufficient_information")


class ResumeAIServiceTest(TestCase):
    def _client(self, content):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )
        return client

    def test_structured_job_response_is_validated(self):
        client = self._client(json.dumps({"role": "Engineer", "required_skills": ["Python"]}))
        result = parse_job_description("Python engineer with backend experience.", client=client)
        self.assertEqual(result.role, "Engineer")
        self.assertEqual(result.required_skills, ["Python"])

    def test_malformed_and_invalid_responses_are_safe_errors(self):
        with self.assertRaises(AIServiceError):
            parse_job_description("A valid description for an engineer.", client=self._client("not json"))

        invalid = json.dumps({"minimum_experience": -1})
        with self.assertRaises(AIServiceError):
            parse_job_description("A valid description for an engineer.", client=self._client(invalid))

    @override_settings(GROQ_API_KEY=None)
    def test_missing_api_key_is_reported_without_initialization_failure(self):
        from applications.services.resume_ai import get_groq_client

        with self.assertRaises(AIConfigurationError):
            get_groq_client()

    def test_provider_authentication_failure_is_sanitized(self):
        class AuthError(Exception):
            status_code = 401

        client = Mock()
        client.chat.completions.create.side_effect = AuthError("secret provider payload")
        with self.assertRaisesRegex(AIServiceError, "credentials"):
            parse_job_description("A valid description for an engineer.", client=client)

    @override_settings(GROQ_MODEL="gpt-oss:120b")
    def test_existing_gpt_oss_alias_is_translated_to_groq_model_id(self):
        self.assertEqual(get_configured_model(), "openai/gpt-oss-120b")

    @override_settings(GROQ_MODEL="openai/gpt-oss-120b")
    def test_canonical_gpt_oss_model_id_is_preserved(self):
        self.assertEqual(get_configured_model(), "openai/gpt-oss-120b")

    @override_settings(GROQ_MODEL="gpt-oss:120b")
    def test_ai_request_sends_groq_canonical_model_id(self):
        client = self._client(json.dumps({"role": "Engineer"}))
        parse_job_description("Python engineer with backend experience.", client=client)
        self.assertEqual(
            client.chat.completions.create.call_args.kwargs["model"],
            "openai/gpt-oss-120b",
        )

    def test_provider_rate_limit_model_and_timeout_errors_are_sanitized(self):
        for status_code, expected in ((429, "rate limit"), (404, "model"), (400, "model")):
            class ProviderError(Exception):
                pass

            ProviderError.status_code = status_code
            client = Mock()
            client.chat.completions.create.side_effect = ProviderError("private payload")
            with self.assertRaisesRegex(AIServiceError, expected):
                parse_job_description("A valid description for an engineer.", client=client)

        class ProviderTimeout(Exception):
            pass

        timeout_client = Mock()
        timeout_client.chat.completions.create.side_effect = ProviderTimeout("private payload")
        with self.assertRaisesRegex(AIServiceError, "timed out"):
            parse_job_description("A valid description for an engineer.", client=timeout_client)

    @patch("applications.services.resume_pipeline.generate_narrative")
    @patch("applications.services.resume_pipeline.parse_resume")
    @patch("applications.services.resume_pipeline.parse_job_description")
    @patch("applications.services.resume_pipeline.extract_resume_text", return_value="resume text")
    def test_pipeline_returns_validated_structured_result(
        self,
        extract_text,
        parse_job,
        parse_resume_data,
        narrative,
    ):
        parse_job.return_value = JobRequirements(required_skills=["Python"])
        parse_resume_data.return_value = ResumeData(skills=["python"])
        from applications.services.resume_ai import AnalysisNarrative

        narrative.return_value = AnalysisNarrative(
            final_verdict="Python is evidenced.",
            improvement_suggestions=["Add measurable outcomes."],
        )
        result = run_resume_analysis(io.BytesIO(b"unused"), "A sufficiently detailed job description.", client=Mock())
        self.assertEqual(result["match_score"], 100)
        self.assertEqual(result["matching_skills"], ["Python"])
        self.assertIn("100.00 out of 100", result["final_verdict"])
        self.assertIn("All stated required skills", result["final_verdict"])

    def test_missing_resume_fields_are_not_converted_to_empty_evidence(self):
        result = parse_resume("A readable resume with no structured fields.", client=self._client(json.dumps({"name": "Candidate"})))
        self.assertEqual(result.name, "Candidate")
        self.assertNotIn("skills", result.model_fields_set)
        match = calculate_match(JobRequirements(required_skills=["Python"]), result)
        self.assertIsNone(match["score"])

    @patch("applications.services.resume_pipeline.generate_narrative")
    @patch("applications.services.resume_pipeline.parse_resume")
    @patch("applications.services.resume_pipeline.parse_job_description")
    @patch("applications.services.resume_pipeline.extract_resume_text", return_value="resume text")
    def test_final_verdict_agrees_with_score_and_missing_evidence(
        self,
        extract_text,
        parse_job,
        parse_resume_data,
        narrative,
    ):
        parse_job.return_value = JobRequirements(required_skills=["Python", "Django"])
        parse_resume_data.return_value = ResumeData(skills=["Python"])
        narrative.return_value = AnalysisNarrative(final_verdict="This candidate is perfect.")
        result = run_resume_analysis(
            io.BytesIO(b"unused"),
            "A sufficiently detailed job description.",
            client=Mock(),
        )
        self.assertIn("50.00 out of 100", result["final_verdict"])
        self.assertIn("Django", result["final_verdict"])
        self.assertNotIn("perfect", result["final_verdict"].casefold())

    @patch("applications.services.resume_pipeline.generate_narrative")
    @patch("applications.services.resume_pipeline.parse_resume")
    @patch("applications.services.resume_pipeline.parse_job_description")
    @patch("applications.services.resume_pipeline.extract_resume_text", return_value="resume text")
    def test_final_verdict_does_not_claim_unavailable_required_skills(
        self,
        extract_text,
        parse_job,
        parse_resume_data,
        narrative,
    ):
        parse_job.return_value = JobRequirements(
            required_skills=["Python"],
            minimum_experience=2,
        )
        # The resume explicitly provides duration evidence but omits the skills
        # field, so required skills are unknown rather than failed or matched.
        parse_resume_data.return_value = ResumeData(professional_experience_years=3)
        narrative.return_value = AnalysisNarrative(
            final_verdict="The candidate has every required skill."
        )
        result = run_resume_analysis(
            io.BytesIO(b"unused"),
            "A sufficiently detailed job description.",
            client=Mock(),
        )
        self.assertIn("100.00 out of 100", result["final_verdict"])
        self.assertIn("Not reliably evaluated: Required skills", result["final_verdict"])
        self.assertNotIn("All stated required skills", result["final_verdict"])
        self.assertNotIn("every required skill", result["final_verdict"].casefold())


def _analysis_result():
    return {
        "parsed_resume": {
            "name": "Candidate",
            "email": "candidate@example.com",
        "phone": None,
        "total_experience_years": 2,
        "professional_experience_years": 2,
            "experiences": [],
            "skills": ["Python"],
            "education": [],
            "projects": [],
            "certifications": [],
        },
        "parsed_job": {
            "role": "Engineer",
            "required_skills": ["Python"],
            "preferred_skills": [],
            "minimum_experience": None,
            "education_requirement": [],
            "responsibilities": [],
        },
        "match_score": 100,
        "matching_skills": ["Python"],
        "missing_skills": [],
        "experience_analysis": {"summary": "", "requirement": None, "evidence": "", "assessment": "unknown"},
        "education_analysis": {"summary": "", "requirement": None, "evidence": "", "assessment": "unknown"},
        "project_analysis": [],
        "score_factors": [{
            "name": "Required skills",
            "key": "required_skills",
            "score": 100,
            "weight": 0.55,
            "weight_percent": 55,
            "status": "evaluated",
            "matched": ["Python"],
            "missing": [],
            "explanation": "1 of 1 stated requirements evidenced.",
        }],
        "score_confidence": 100,
        "score_status": "evaluated",
        "improvement_suggestions": ["Emphasize Python outcomes."],
        "final_verdict": "The resume shows evidence of Python experience for this role.",
    }


class ResumeAnalysisFlowTest(TestCase):
    def setUp(self):
        self.client = _https_client()
        self.user = User.objects.create_user(
            username="analysis_user",
            email="analysis@example.com",
            password="AnalysisPassword123!",
        )
        self.other_user = User.objects.create_user(
            username="other_analysis_user",
            email="other-analysis@example.com",
            password="AnalysisPassword123!",
        )
        self.client.login(username="analysis_user", password="AnalysisPassword123!")
        self.description = "Looking for a Python engineer to build reliable backend services."

    def test_page_and_sidebar_are_protected_and_visible(self):
        anonymous = _https_client()
        response = anonymous.get(reverse("resume_analysis"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

        response = self.client.get(reverse("resume_analysis"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Resume Analysis")
        self.assertContains(response, "Analyze Resume")

    @patch("applications.views.run_resume_analysis")
    def test_owner_can_submit_and_view_persisted_analysis(self, run_analysis):
        run_analysis.return_value = _analysis_result()
        upload = SimpleUploadedFile(
            "resume.pdf",
            _text_pdf(),
            content_type="application/pdf",
        )
        response = self.client.post(
            reverse("resume_analysis_submit"),
            {"resume_file": upload, "job_description": self.description},
        )
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.status, "completed")
        self.assertEqual(analysis.match_score, 100)
        detail = self.client.get(response.url)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Overall Match Score")
        self.assertContains(detail, "Python")
        analysis.delete()

    def test_result_renders_backend_0_to_100_score_directly_as_percent(self):
        result = _analysis_result()
        result["match_score"] = 80.9
        analysis = ResumeAnalysis.objects.create(
            user=self.user,
            job_description=self.description,
            parsed_resume=result["parsed_resume"],
            parsed_job=result["parsed_job"],
            match_score=result["match_score"],
            matching_skills=result["matching_skills"],
            missing_skills=result["missing_skills"],
            experience_analysis=result["experience_analysis"],
            education_analysis=result["education_analysis"],
            project_analysis=result["project_analysis"],
            score_factors=result["score_factors"],
            score_confidence=100,
            score_status="evaluated",
            improvement_suggestions=result["improvement_suggestions"],
            final_verdict="The evidence-based match score is 80.90 out of 100.",
            status="completed",
        )
        response = self.client.get(reverse("resume_analysis_detail", kwargs={"pk": analysis.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "80.90%")
        self.assertNotContains(response, "8090%")
        analysis.delete()

    @patch("applications.views.run_resume_analysis")
    def test_existing_application_resume_can_be_reused(self, run_analysis):
        run_analysis.return_value = _analysis_result()
        application = _make_app(self.user, company="Reusable Resume Co")
        application.resume.save("existing.pdf", ContentFile(_text_pdf()), save=True)
        response = self.client.post(
            reverse("resume_analysis_submit"),
            {
                "existing_application": application.pk,
                "job_description": self.description,
            },
        )
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.source_application_id, application.pk)
        self.assertFalse(bool(analysis.resume))
        analysis.delete()
        application.resume.delete(save=False)

    @patch("applications.views.run_resume_analysis")
    def test_analysis_failure_is_persisted_without_internal_details(self, run_analysis):
        run_analysis.side_effect = ResumeAnalysisError("The AI provider timed out. Please try again.")
        upload = SimpleUploadedFile("resume.pdf", _text_pdf(), content_type="application/pdf")
        response = self.client.post(
            reverse("resume_analysis_submit"),
            {"resume_file": upload, "job_description": self.description},
        )
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.get(user=self.user)
        self.assertEqual(analysis.status, "failed")
        self.assertContains(self.client.get(response.url), "AI provider timed out")
        analysis.delete()

    def test_invalid_upload_and_empty_description_are_rejected(self):
        upload = SimpleUploadedFile("resume.exe", b"MZ", content_type="application/octet-stream")
        response = self.client.post(
            reverse("resume_analysis_submit"),
            {"resume_file": upload, "job_description": self.description},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Only PDF and DOCX resumes are supported.")
        self.assertFalse(ResumeAnalysis.objects.filter(user=self.user).exists())

        upload = SimpleUploadedFile("resume.pdf", _text_pdf(), content_type="application/pdf")
        response = self.client.post(
            reverse("resume_analysis_submit"),
            {"resume_file": upload, "job_description": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Paste a job description")

    @patch("applications.views.run_resume_analysis", return_value=_analysis_result())
    def test_other_users_cannot_view_or_delete_analysis(self, run_analysis):
        upload = SimpleUploadedFile("resume.pdf", _text_pdf(), content_type="application/pdf")
        self.client.post(
            reverse("resume_analysis_submit"),
            {"resume_file": upload, "job_description": self.description},
        )
        analysis = ResumeAnalysis.objects.get(user=self.user)
        other_client = _https_client()
        other_client.login(username="other_analysis_user", password="AnalysisPassword123!")
        self.assertEqual(
            other_client.get(reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})).status_code,
            404,
        )
        self.assertEqual(
            other_client.post(reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})).status_code,
            404,
        )
        self.assertTrue(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
        analysis.delete()


class PrivateResumeStorageSecurityTests(TestCase):
    """Test security, validation, and durability behaviors for private resume storage."""

    def setUp(self):
        self.user = User.objects.create_user(username="storage_user", password="Password123!")
        self.client = _https_client()
        self.client.login(username="storage_user", password="Password123!")

    def test_resume_download_storage_error_returns_404(self):
        app = JobApplication.objects.create(
            user=self.user,
            company="CloudCo",
            role="DevOps",
            status="Applied",
            applied_date=datetime.date.today(),
            resume="resumes/missing_file.pdf",
        )
        url = reverse("resume_download", kwargs={"pk": app.pk})
        with patch.object(app.resume, "open", side_effect=OSError("Storage backend timeout")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 404)

    def test_storage_url_always_raises_value_error(self):
        storage = PrivateAnalysisStorage()
        with self.assertRaises(ValueError):
            storage.url("test_resume.pdf")

    def test_storage_generate_presigned_url_supported(self):
        storage = PrivateAnalysisStorage()
        with patch.object(storage.backend, "url", return_value="https://bucket.s3.amazonaws.com/test.pdf?sig=123"):
            presigned = storage.generate_presigned_url("test.pdf", expire=600)
            self.assertEqual(presigned, "https://bucket.s3.amazonaws.com/test.pdf?sig=123")

    def test_storage_generate_presigned_url_unsupported(self):
        storage = PrivateAnalysisStorage()
        with patch.object(storage, "backend", spec=[]):
            with self.assertRaises(NotImplementedError):
                storage.generate_presigned_url("test.pdf")

    def test_storage_delete_handles_exceptions_gracefully(self):
        storage = PrivateAnalysisStorage()
        with patch.object(storage.backend, "delete", side_effect=OSError("S3 Network error")):
            result = storage.delete("nonexistent_key.pdf")
            self.assertFalse(result)

    def test_validate_resume_upload_path_traversal_rejected(self):
        traversal_file = SimpleUploadedFile(
            "test.pdf",
            b"%PDF-1.4 test content",
            content_type="application/pdf",
        )
        traversal_file._name = "../../etc/passwd.pdf"
        with self.assertRaises(forms.ValidationError) as ctx:
            validate_resume_upload(traversal_file)
        self.assertIn("unsafe path traversal", str(ctx.exception))

    def test_validate_resume_upload_null_bytes_rejected(self):
        null_byte_file = SimpleUploadedFile(
            "resume\x00.pdf",
            b"%PDF-1.4 test content",
            content_type="application/pdf",
        )
        with self.assertRaises(forms.ValidationError) as ctx:
            validate_resume_upload(null_byte_file)
        self.assertIn("invalid or unsafe characters", str(ctx.exception))

    def test_validate_resume_upload_disallowed_mime_rejected(self):
        html_file = SimpleUploadedFile(
            "cv.pdf",
            b"%PDF-1.4 test",
            content_type="text/html",
        )
        with self.assertRaises(forms.ValidationError) as ctx:
            validate_resume_upload(html_file)
        self.assertIn("format is not permitted", str(ctx.exception))

    def test_validate_resume_upload_empty_file_rejected(self):
        empty_file = SimpleUploadedFile(
            "empty.pdf",
            b"",
            content_type="application/pdf",
        )
        with self.assertRaises(forms.ValidationError) as ctx:
            validate_resume_upload(empty_file)
        self.assertIn("file is empty", str(ctx.exception))

    def test_s3_backend_configuration_parameters(self):
        mock_backend_class = Mock()
        with override_settings(
            PRIVATE_RESUME_STORAGE_BACKEND="storages.backends.s3boto3.S3Boto3Storage",
            AWS_STORAGE_BUCKET_NAME="my-job-tracker-resumes",
            AWS_ACCESS_KEY_ID="test-access-key",
            AWS_SECRET_ACCESS_KEY="test-secret-key",
            AWS_S3_REGION_NAME="ap-south-1",
            AWS_S3_ENDPOINT_URL="https://s3.ap-south-1.amazonaws.com",
            AWS_S3_SIGNATURE_VERSION="s3v4",
            AWS_DEFAULT_ACL=None,
            PRIVATE_RESUME_SIGNED_URL_EXPIRY_SECONDS=600,
        ):
            with patch("applications.storage.import_string", return_value=mock_backend_class):
                PrivateAnalysisStorage()
                mock_backend_class.assert_called_once()
                kwargs = mock_backend_class.call_args.kwargs
                self.assertEqual(kwargs.get("bucket_name"), "my-job-tracker-resumes")
                self.assertEqual(kwargs.get("access_key"), "test-access-key")
                self.assertEqual(kwargs.get("secret_key"), "test-secret-key")
                self.assertEqual(kwargs.get("region_name"), "ap-south-1")
                self.assertEqual(kwargs.get("endpoint_url"), "https://s3.ap-south-1.amazonaws.com")
                self.assertEqual(kwargs.get("signature_version"), "s3v4")
                self.assertFalse(kwargs.get("file_overwrite"))
                self.assertTrue(kwargs.get("querystring_auth"))
                self.assertEqual(kwargs.get("querystring_expire"), 600)

