import io
import tempfile
import zipfile
from unittest.mock import patch

from django import forms
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from applications.storage import PrivateAnalysisStorage

from .forms import ProfileForm
from .models import Profile


PDF_CONTENT = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
MAX_RESUME_SIZE = 5 * 1024 * 1024


def resume_upload(name="resume.pdf", content=None):
    if content is None:
        if name.lower().endswith(".docx"):
            output = io.BytesIO()
            with zipfile.ZipFile(output, "w") as document:
                document.writestr(
                    "[Content_Types].xml",
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Override PartName="/word/document.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.'
                    'wordprocessingml.document.main+xml"/></Types>',
                )
                document.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                    'wordprocessingml/2006/main"><w:body><w:p><w:r>'
                    '<w:t>Candidate resume</w:t></w:r></w:p></w:body></w:document>',
                )
            content = output.getvalue()
        else:
            content = PDF_CONTENT
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


@override_settings(
    SECURE_SSL_REDIRECT=False,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class ProfileResumeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="resume-owner")
        cls.other_user = User.objects.create_user(username="other-resume-owner")

    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory(prefix="profile-resume-tests-")
        self.addCleanup(temporary_directory.cleanup)
        self.storage = PrivateAnalysisStorage(location=temporary_directory.name)
        storage_patch = patch.object(Profile._meta.get_field("resume"), "storage", self.storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        self.client.force_login(self.user)
        self.profile_url = reverse("profile")
        self.download_url = reverse("profile_resume_download")

    def profile(self):
        return Profile.objects.get(user=self.user)

    def save_resume(self, user=None, name="resume.pdf", content=None):
        profile = Profile.objects.get(user=user or self.user)
        profile.resume.save(name, resume_upload(name, content))
        return profile

    def assert_download(self, response, content, filename):
        try:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "application/octet-stream")
            self.assertEqual(
                response["Content-Disposition"], f'attachment; filename="{filename}"'
            )
            self.assertEqual(b"".join(response.streaming_content), content)
        finally:
            response.close()

    def test_resume_is_optional(self):
        response = self.client.get(self.profile_url)
        self.assertContains(response, "No resume uploaded yet.")
        self.assertNotContains(response, f'href="{self.download_url}"')
        response = self.client.post(self.profile_url, {"bio": "Updated profile"})
        self.assertRedirects(response, self.profile_url)
        self.assertFalse(self.profile().resume)
        self.assertEqual(self.profile().bio, "Updated profile")

    def test_upload_pdf_and_docx_then_download_identical_bytes(self):
        for filename in ("candidate.pdf", "candidate.docx"):
            with self.subTest(filename=filename):
                upload = resume_upload(filename)
                content = upload.read()
                upload.seek(0)
                response = self.client.post(
                    self.profile_url,
                    {"resume": upload, "phone_number": "1234567890", "bio": "Candidate"},
                )
                self.assertRedirects(response, self.profile_url)
                profile = self.profile()
                self.assertTrue(profile.resume.name.startswith("profile_resumes/"))
                self.assertEqual(profile.resume_filename, filename)
                self.assertEqual(profile.phone_number, "1234567890")
                self.assertEqual(profile.bio, "Candidate")
                self.assertFalse(Profile.objects.get(user=self.other_user).resume)
                self.assert_download(self.client.get(self.download_url), content, filename)

    def test_resume_at_five_megabyte_limit_is_accepted(self):
        content = PDF_CONTENT + b" " * (MAX_RESUME_SIZE - len(PDF_CONTENT))
        response = self.client.post(self.profile_url, {"resume": resume_upload(content=content)})
        self.assertRedirects(response, self.profile_url)
        self.assertEqual(self.profile().resume.size, MAX_RESUME_SIZE)

    def test_replacement_keeps_profile_photo_and_updates_download(self):
        original = self.save_resume()
        original.profile_picture = "profile_pictures/current.jpg"
        original.save(update_fields=["profile_picture"])
        replacement = PDF_CONTENT + b"updated resume"
        response = self.client.post(
            self.profile_url,
            {"resume": resume_upload("replacement.pdf", replacement)},
        )
        self.assertRedirects(response, self.profile_url)
        self.assertEqual(self.profile().profile_picture.name, "profile_pictures/current.jpg")
        self.assertNotEqual(self.profile().resume.name, original.resume.name)
        self.assert_download(
            self.client.get(self.download_url), replacement, "replacement.pdf"
        )

    def test_invalid_uploads_show_errors_and_preserve_current_resume(self):
        original = self.save_resume()
        invalid_uploads = (
            ("resume.txt", PDF_CONTENT),
            ("resume.doc", b"legacy Word document"),
            ("resume.pdf", b"not a PDF"),
            ("resume.docx", b"not a DOCX"),
            ("resume.pdf", PDF_CONTENT + b" " * (MAX_RESUME_SIZE + 1 - len(PDF_CONTENT))),
            ("resume.pdf", b""),
        )
        for filename, content in invalid_uploads:
            with self.subTest(filename=filename, size=len(content)):
                response = self.client.post(
                    self.profile_url, {"resume": resume_upload(filename, content)}
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("resume", response.context["form"].errors)
                for error in response.context["form"].errors["resume"]:
                    self.assertContains(response, escape(error))
                self.assertContains(response, original.resume_filename)
                self.assertEqual(self.profile().resume.name, original.resume.name)

    def test_unreadable_upload_is_a_form_error(self):
        upload = resume_upload()
        with patch.object(upload.file, "read", side_effect=OSError("Unreadable upload")):
            form = ProfileForm(data={}, files={"resume": upload}, instance=self.profile())
            self.assertFalse(form.is_valid())
        self.assertIn("resume", form.errors)

    def test_form_uses_shared_validation_error(self):
        with patch(
            "accounts.forms.validate_resume_upload",
            side_effect=forms.ValidationError("Shared resume validation failed."),
        ) as validator:
            response = self.client.post(self.profile_url, {"resume": resume_upload()})
        validator.assert_called_once()
        self.assertContains(response, "Shared resume validation failed.")
        self.assertFalse(self.profile().resume)

    def test_edit_without_upload_preserves_resume_without_reopening_it(self):
        original = self.save_resume()
        with patch.object(self.storage, "open", side_effect=OSError("Unavailable storage")):
            response = self.client.post(
                self.profile_url,
                {
                    "phone_number": "1234567890",
                    "date_of_birth": "1990-01-02",
                    "address": "New address",
                    "linkedin": "https://linkedin.com/in/candidate",
                    "github": "https://github.com/candidate",
                    "portfolio": "https://example.com/",
                    "bio": "Updated bio",
                },
            )
            self.assertRedirects(response, self.profile_url)
        profile = self.profile()
        self.assertEqual(profile.resume.name, original.resume.name)
        self.assertEqual(profile.phone_number, "1234567890")
        self.assertEqual(str(profile.date_of_birth), "1990-01-02")
        self.assertEqual(profile.address, "New address")
        self.assertEqual(profile.linkedin, "https://linkedin.com/in/candidate")
        self.assertEqual(profile.github, "https://github.com/candidate")
        self.assertEqual(profile.portfolio, "https://example.com/")
        self.assertEqual(profile.bio, "Updated bio")

    def test_invalid_other_field_does_not_display_unsaved_replacement(self):
        original = self.save_resume()
        response = self.client.post(
            self.profile_url,
            {"phone_number": "x" * 16, "resume": resume_upload("replacement.pdf")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("phone_number", response.context["form"].errors)
        self.assertContains(response, f"Current resume: {original.resume_filename}")
        self.assertNotContains(response, "Current resume: replacement.pdf")
        self.assertEqual(self.profile().resume.name, original.resume.name)

    def test_profile_and_widget_never_request_a_public_resume_url(self):
        profile = self.save_resume()
        with self.assertRaises(ValueError):
            _ = profile.resume.url
        with patch.object(self.storage, "url", side_effect=AssertionError("Public URL accessed")):
            response = self.client.get(self.profile_url)
            field_html = str(ProfileForm(instance=profile)["resume"])
        self.assertContains(response, f'href="{self.download_url}"')
        self.assertContains(response, profile.resume_filename)
        self.assertNotContains(response, profile.resume.name)
        self.assertNotContains(response, "/media/profile_resumes/")
        self.assertNotIn(profile.resume.name, field_html)
        self.assertIn('type="file"', field_html)

    def test_current_filename_is_basename_only_and_html_escaped(self):
        Profile.objects.filter(user=self.user).update(
            resume='profile_resumes/private-folder/<candidate&"name>.pdf'
        )
        response = self.client.get(self.profile_url)
        self.assertContains(response, escape('<candidate&"name>.pdf'))
        self.assertNotContains(response, "private-folder")
        self.assertNotContains(response, '<candidate&"name>.pdf')
        profile = self.profile()
        profile.resume.name = "profile_resumes\\private-folder\\candidate.pdf"
        self.assertEqual(profile.resume_filename, "candidate.pdf")

    def test_download_and_upload_require_authentication(self):
        original = self.save_resume()
        self.client.logout()
        response = self.client.get(self.download_url)
        self.assertRedirects(
            response, f"{reverse('login')}?next={self.download_url}", fetch_redirect_response=False
        )
        response = self.client.post(self.profile_url, {"resume": resume_upload("new.pdf")})
        self.assertRedirects(
            response, f"{reverse('login')}?next={self.profile_url}", fetch_redirect_response=False
        )
        self.assertEqual(self.profile().resume.name, original.resume.name)

    def test_download_ignores_client_ids_and_paths_and_returns_only_own_resume(self):
        self.save_resume(name="owner.pdf")
        other = self.save_resume(self.other_user, name="other.pdf", content=PDF_CONTENT + b"other")
        response = self.client.get(
            self.download_url,
            {
                "id": other.pk,
                "pk": other.pk,
                "profile_id": other.pk,
                "user_id": self.other_user.pk,
                "path": other.resume.name,
                "resume": other.resume.name,
            },
        )
        self.assert_download(response, PDF_CONTENT, "owner.pdf")
        self.client.force_login(User.objects.get(pk=self.other_user.pk))
        self.assert_download(
            self.client.get(self.download_url), PDF_CONTENT + b"other", "other.pdf"
        )

    def test_upload_ignores_client_owner_ids(self):
        other = self.save_resume(self.other_user, name="other.pdf")
        response = self.client.post(
            self.profile_url,
            {"resume": resume_upload(), "user": self.other_user.pk, "profile_id": other.pk},
        )
        self.assertRedirects(response, self.profile_url)
        self.assertTrue(self.profile().resume)
        other.refresh_from_db()
        self.assertEqual(other.resume_filename, "other.pdf")

    def test_no_resume_cannot_download_another_users_resume(self):
        other = self.save_resume(self.other_user)
        response = self.client.get(
            self.download_url, {"profile_id": other.pk, "path": other.resume.name}
        )
        self.assertEqual(response.status_code, 404)

    def test_missing_profile_or_file_returns_404(self):
        self.assertEqual(self.client.get(self.download_url).status_code, 404)
        profile = self.save_resume()
        self.storage.delete(profile.resume.name)
        self.assertEqual(self.client.get(self.download_url).status_code, 404)
        profile.delete()
        self.assertEqual(self.client.get(self.download_url).status_code, 404)

    def test_unreadable_or_unsafe_file_returns_404(self):
        self.save_resume()
        for error in (PermissionError("Private path"), OSError("Unavailable"), ValueError("Closed")):
            with self.subTest(error=type(error).__name__):
                with patch.object(self.storage, "open", side_effect=error):
                    response = self.client.get(self.download_url)
                self.assertEqual(response.status_code, 404)
                self.assertNotContains(response, str(error), status_code=404)
        Profile.objects.filter(user=self.user).update(resume="../outside.pdf")
        self.assertEqual(self.client.get(self.download_url).status_code, 404)
