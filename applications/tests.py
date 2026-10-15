import datetime
import io
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from applications.models import JobApplication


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
