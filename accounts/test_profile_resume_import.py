import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from applications.storage import PrivateAnalysisStorage
from .models import Profile
from applications.services.resume_profile_import import extract_profile_suggestions


class ProfileResumeImportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="profile-import-")
        self.addCleanup(self.tmp.cleanup)
        self.storage = PrivateAnalysisStorage(location=Path(self.tmp.name))
        self.storage_patch = patch.object(Profile._meta.get_field("resume"), "storage", self.storage)
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        self.user = User.objects.create_user(username="profile-import", email="existing@example.com", first_name="Existing")
        self.other = User.objects.create_user(username="profile-import-other")
        self.profile = self.user.profile
        self.profile.phone_number = "1112223333"
        self.profile.address = "Existing City"
        self.profile.save()
        self.profile.resume.save("owner.pdf", SimpleUploadedFile("owner.pdf", b"%PDF test"))
        self.client.force_login(self.user)
        self.import_url = reverse("profile_resume_import")
        self.confirm_url = reverse("profile_resume_import_confirm")
        self.suggestions = {
            "first_name": "New", "last_name": "Candidate", "email": "new@example.com",
            "phone_number": "+15551234567", "address": "Bengaluru, India", "headline": "Backend Engineer",
            "linkedin": "https://linkedin.com/in/candidate", "github": "https://github.com/candidate",
            "portfolio": "https://candidate.dev", "other_links": ["https://example.dev/profile"],
        }

    @patch("accounts.views.extract_profile_suggestions")
    def test_import_automatically_saves_valid_resume_details_in_one_click(self, extract):
        extract.return_value = self.suggestions
        response = self.client.post(self.import_url, follow=True)
        self.assertRedirects(response, reverse("profile"))
        extract.assert_called_once()
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.first_name, "New")
        self.assertEqual(self.user.last_name, "Candidate")
        self.assertEqual(self.user.email, "new@example.com")
        self.assertFalse(self.profile.email_verified)
        self.assertEqual(self.profile.phone_number, "+15551234567")
        self.assertEqual(self.profile.address, "Bengaluru, India")
        self.assertEqual(self.profile.headline, "Backend Engineer")
        self.assertEqual(self.profile.linkedin, "https://linkedin.com/in/candidate")
        self.assertEqual(self.profile.github, "https://github.com/candidate")
        self.assertEqual(self.profile.portfolio, "https://candidate.dev")
        self.assertEqual(self.profile.other_links, ["https://example.dev/profile"])
        self.assertContains(response, "Profile updated automatically from your resume")

    @patch("accounts.views.extract_profile_suggestions")
    def test_import_skips_colliding_email_and_invalid_urls_but_saves_other_fields(self, extract):
        User.objects.create_user(username="existing-other", email="taken@example.com")
        extract.return_value = {
            **self.suggestions,
            "email": "taken@example.com",
            "linkedin": "javascript:alert(1)",
            "other_links": ["file:///etc/passwd", "https://valid.dev"],
        }
        response = self.client.post(self.import_url, follow=True)
        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.email, "existing@example.com")
        self.assertEqual(self.profile.linkedin, "")
        self.assertEqual(self.profile.other_links, ["https://valid.dev"])
        self.assertEqual(self.profile.phone_number, "+15551234567")
        self.assertContains(response, "already used by another account")

    def test_heuristic_parser_extracts_indian_phone_and_ignores_tech_extensions(self):
        from applications.services.resume_ai import heuristic_parse_resume

        txt = (
            "Jane Doe\n"
            "Full Stack Developer\n"
            "jane.doe@gmail.com | +91 98765 43210 | Bengaluru, India\n"
            "linkedin.com/in/janedoe | github.com/janedoe\n"
            "https://janedoe.dev\n"
            "Skills: Node.js, React.js, Next.js, Express.js, Python, Django\n"
            "Projects\n"
            "Portfolio.pdf\n"
        )
        parsed = heuristic_parse_resume(txt)
        self.assertEqual(parsed.name, "Jane Doe")
        self.assertEqual(parsed.email, "jane.doe@gmail.com")
        self.assertEqual(parsed.phone, "+91 98765 43210")
        self.assertEqual(parsed.location, "Bengaluru, India")
        self.assertEqual(parsed.linkedin_url, "https://linkedin.com/in/janedoe")
        self.assertEqual(parsed.github_url, "https://github.com/janedoe")
        self.assertEqual(parsed.portfolio_url, "https://janedoe.dev")
        self.assertEqual(parsed.other_links, [])

    def test_only_explicitly_accepted_fields_are_saved_and_existing_values_can_be_replaced(self):
        post = {"first_name": "New", "last_name": "Candidate", "email": "new@example.com",
                "phone_number": "+15551234567", "address": "Bengaluru, India", "headline": "Backend Engineer",
                "linkedin": "https://linkedin.com/in/candidate", "github": "https://github.com/candidate",
                "portfolio": "https://candidate.dev", "other_links": "https://example.dev/profile",
                "accept_first_name": "1", "accept_phone_number": "1", "accept_linkedin": "1"}
        response = self.client.post(self.confirm_url, post)
        self.assertRedirects(response, reverse("profile"))
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.first_name, "New")
        self.assertEqual(self.user.email, "existing@example.com")
        self.assertEqual(self.profile.phone_number, "+15551234567")
        self.assertEqual(self.profile.address, "Existing City")
        self.assertEqual(self.profile.linkedin, "https://linkedin.com/in/candidate")
        self.assertEqual(self.profile.github, "")

    def test_malformed_phone_and_urls_are_rejected_before_any_updates(self):
        post = {"phone_number": "call-me", "linkedin": "javascript:alert(1)", "other_links": "file:///etc/passwd",
                "accept_phone_number": "1", "accept_linkedin": "1", "accept_other_links": "1"}
        response = self.client.post(self.confirm_url, post)
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone_number, "1112223333")
        self.assertEqual(self.profile.linkedin, "")
        self.assertEqual(self.user.first_name, "Existing")

    @patch("accounts.views.extract_profile_suggestions", side_effect=ValueError("parser error"))
    def test_parsing_failure_returns_to_manual_profile_editing(self, _extract):
        response = self.client.post(self.import_url, follow=True)
        self.assertRedirects(response, reverse("profile"))
        self.assertContains(response, "edit your profile manually")

    @patch("accounts.views.extract_profile_suggestions")
    def test_user_cannot_import_another_profiles_resume(self, extract):
        other_profile = self.other.profile
        other_profile.resume.save("other.pdf", SimpleUploadedFile("other.pdf", b"%PDF other"))
        extract.return_value = self.suggestions
        self.client.post(self.import_url)
        extract.assert_called_once()
        self.assertEqual(extract.call_args.args[0].name, self.profile.resume.name)
        other_profile.refresh_from_db()
        self.assertEqual(other_profile.phone_number, "")

    @patch("applications.services.resume_profile_import.extract_resume_text", return_value="resume text")
    @patch("applications.services.resume_profile_import.parse_resume")
    def test_extraction_validates_email_phone_and_urls_and_uses_existing_parser(self, parse, _extract_text):
        parse.return_value = SimpleNamespace(model_dump=lambda mode: {
            "name": "Ada Lovelace", "email": "not-an-email", "phone": "12345", "location": "London",
            "headline": "Engineer", "linkedin_url": "javascript:bad", "github_url": "github.com/ada",
            "portfolio_url": None, "personal_website": "https://ada.example", "other_links": ["https://research.example", "bad url"],
        })
        result = extract_profile_suggestions(SimpleUploadedFile("resume.docx", b"ignored"))
        self.assertEqual(result["first_name"], "Ada")
        self.assertEqual(result["last_name"], "Lovelace")
        self.assertEqual(result["email"], "")
        self.assertEqual(result["phone_number"], "")
        self.assertEqual(result["linkedin"], "")
        self.assertEqual(result["github"], "https://github.com/ada")
        self.assertEqual(result["portfolio"], "https://ada.example")
        self.assertEqual(result["other_links"], ["https://ada.example", "https://research.example"])

    def test_import_requires_authentication_and_missing_resume_offers_manual_upload(self):
        self.client.logout()
        response = self.client.post(self.import_url)
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.other)
        self.other.profile.resume = ""
        self.other.profile.save()
        response = self.client.post(self.import_url, follow=True)
        self.assertContains(response, "Upload a PDF or DOCX resume on your profile first.")

