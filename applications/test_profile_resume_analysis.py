"""Analyzer regressions for private profile, upload, and application sources."""

import io
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from pypdf import PdfWriter

from accounts.models import Profile
from applications.models import JobApplication, ResumeAnalysis
from applications.services.resume_ai import ResumeAnalysisError
from applications.services.resume_extractor import ResumeExtractionError
from applications.storage import PrivateAnalysisStorage
from applications.tests import (
    _analysis_result,
    _docx_bytes,
    _https_client,
    _make_app,
    _text_pdf,
)


def _resume_upload(extension="pdf", text="Python and Django"):
    if extension == "docx":
        content = _docx_bytes(text).getvalue()
        content_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
    else:
        content = _text_pdf(text)
        content_type = "application/pdf"
    return SimpleUploadedFile(f"resume.{extension}", content, content_type)


@override_settings(GROQ_API_KEY=None)
class ProfileResumeAnalysisTestCase(TestCase):
    """All three file fields use disposable storage, including application reuse."""

    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory(
            prefix="profile-resume-analysis-"
        )
        self.addCleanup(temporary_directory.cleanup)
        self.storage_root = Path(temporary_directory.name)
        self.original_storages = {}
        self.profile_storage = self._patch_storage(Profile, "profile")
        self.analysis_storage = self._patch_storage(ResumeAnalysis, "analysis")
        self.application_storage = self._patch_storage(JobApplication, "application")
        self.user = User.objects.create_user(username="profile_analysis_owner")
        self.other_user = User.objects.create_user(username="profile_analysis_other")
        self.profile = Profile.objects.get(user=self.user)
        self.other_profile = Profile.objects.get(user=self.other_user)
        self.client = _https_client()
        self.client.force_login(self.user)
        self.description = "Looking for a Python engineer to build reliable backend services."
        self.submit_url = reverse("resume_analysis_submit")
        self.history_url = reverse("resume_analysis")
        self.pipeline_inputs = []
        self.pipeline_patch = patch(
            "applications.views.run_resume_analysis",
            autospec=True,
            side_effect=self._successful_pipeline,
        )
        self.run_analysis = self.pipeline_patch.start()
        self.addCleanup(self.pipeline_patch.stop)
        # Even an accidentally unmocked pipeline must never contact a provider.
        provider_patch = patch(
            "applications.services.resume_ai.Groq",
            side_effect=AssertionError("Regression tests must not call the AI provider."),
        )
        self.provider = provider_patch.start()
        self.addCleanup(provider_patch.stop)
        self.addCleanup(self.provider.assert_not_called)

    def _patch_storage(self, model, directory):
        storage = PrivateAnalysisStorage(location=self.storage_root / directory)
        field = model._meta.get_field("resume")
        self.original_storages[model] = field.storage
        storage_patch = patch.object(field, "storage", storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        # Real extraction can retain a FieldFile; close every handle before
        # TemporaryDirectory cleanup, including on Windows and assertion failure.
        original_open = storage.open

        def tracked_open(*args, **kwargs):
            handle = original_open(*args, **kwargs)
            self.addCleanup(handle.close)
            return handle

        open_patch = patch.object(storage, "open", side_effect=tracked_open)
        open_patch.start()
        self.addCleanup(open_patch.stop)
        return storage

    def _successful_pipeline(self, resume, description):
        with resume.open("rb") as source:
            self.pipeline_inputs.append((resume.name, source.read(), description))
        return _analysis_result()

    def _save_profile_resume(self, profile=None, extension="pdf", text="Owner Python"):
        profile = profile if profile is not None else self.profile
        upload = _resume_upload(extension, text)
        profile.resume.save(upload.name, upload, save=True)
        return profile.resume.name

    def _application_with_resume(self, user=None):
        application = _make_app(user if user is not None else self.user)
        application.resume.save("application.pdf", ContentFile(_text_pdf()), save=True)
        return application

    def _payload(self, source, **extra):
        data = {"resume_source": source, "job_description": self.description}
        if source == "upload":
            data["resume_file"] = _resume_upload()
        data.update(extra)
        return data

    def _stored_files(self):
        return {
            path.relative_to(self.storage_root).as_posix()
            for path in self.storage_root.rglob("*")
            if path.is_file()
        }

    def _completed_analysis(self, response):
        self.assertEqual(response.status_code, 302)
        analysis = ResumeAnalysis.objects.filter(user=self.user).latest("pk")
        self.assertRedirects(
            response,
            reverse("resume_analysis_detail", kwargs={"pk": analysis.pk}),
            fetch_redirect_response=False,
        )
        self.assertEqual(analysis.status, "completed")
        self.assertEqual(analysis.error_message, "")
        return analysis

    def _assert_rejected(self, response, field=None, profile_link=False):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        if field:
            self.assertIn(field, response.context["form"].errors)
        if profile_link:
            self.assertContains(response, f'href="{reverse("profile")}"')
        self.assertFalse(ResumeAnalysis.objects.exists())
        self.run_analysis.assert_not_called()


class ProfileResumeAnalysisSourceTest(ProfileResumeAnalysisTestCase):
    def test_profile_is_default_when_present_and_both_requested_labels_are_visible(self):
        self._save_profile_resume()
        response = self.client.get(self.history_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"]["resume_source"].value(), "profile")
        self.assertContains(response, "Use My Profile Resume")
        self.assertContains(response, "Upload a Different Resume")
        self.assertEqual(
            {value for value, label in response.context["form"].fields["resume_source"].choices},
            {"profile", "upload", "application"},
        )
        self.run_analysis.assert_not_called()

    def test_upload_is_default_without_a_profile_resume(self):
        response = self.client.get(self.history_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"]["resume_source"].value(), "upload")
        self.assertContains(response, "Use My Profile Resume")
        self.assertContains(response, "Upload a Different Resume")

    def test_profile_pdf_and_docx_are_referenced_without_copying(self):
        for extension in ("pdf", "docx"):
            with self.subTest(extension=extension):
                name = self._save_profile_resume(extension=extension)
                with self.profile.resume.open("rb") as source:
                    expected_content = source.read()
                original_files = self._stored_files()
                response = self.client.post(self.submit_url, self._payload("profile"))
                analysis = self._completed_analysis(response)
                self.assertEqual(analysis.source_profile_id, self.profile.pk)
                self.assertIsNone(analysis.source_application_id)
                self.assertFalse(analysis.resume)
                self.assertEqual(analysis.job_description, self.description)
                for field, expected in _analysis_result().items():
                    self.assertEqual(getattr(analysis, field), expected)
                self.assertEqual(self.pipeline_inputs[-1][0], name)
                self.assertEqual(self.pipeline_inputs[-1][1], expected_content)
                self.assertEqual(self._stored_files(), original_files)

    def test_manual_pdf_and_docx_use_private_analysis_storage(self):
        profile_name = self._save_profile_resume()
        for extension in ("pdf", "docx"):
            with self.subTest(extension=extension):
                upload = _resume_upload(extension, "Different candidate Python")
                expected_content = upload.read()
                upload.seek(0)
                response = self.client.post(
                    self.submit_url,
                    self._payload("upload", resume_file=upload),
                )
                analysis = self._completed_analysis(response)
                self.assertIsNone(analysis.source_profile_id)
                self.assertIsNone(analysis.source_application_id)
                self.assertTrue(analysis.resume)
                self.assertIs(analysis.resume.storage, self.analysis_storage)
                with analysis.resume.open("rb") as stored:
                    self.assertEqual(stored.read(), expected_content)
                self.assertEqual(self.pipeline_inputs[-1][1], expected_content)
                with self.assertRaises(ValueError):
                    _ = analysis.resume.url
                self.profile.refresh_from_db()
                self.assertEqual(self.profile.resume.name, profile_name)
                self.assertTrue(self.profile_storage.exists(profile_name))

    def test_profile_and_analysis_fields_use_private_storage_without_public_urls(self):
        for model in (Profile, ResumeAnalysis):
            with self.subTest(model=model.__name__):
                storage = self.original_storages[model]
                self.assertIsInstance(storage, PrivateAnalysisStorage)
                with self.assertRaises(ValueError):
                    storage.url("nonexistent-test-resume.pdf")

    def test_explicit_and_legacy_application_reuse_preserve_the_source_file(self):
        application = self._application_with_resume()
        self._save_profile_resume()
        original_files = self._stored_files()
        for explicit_source in (True, False):
            with self.subTest(explicit_source=explicit_source):
                data = {
                    "existing_application": application.pk,
                    "job_description": self.description,
                }
                if explicit_source:
                    data["resume_source"] = "application"
                analysis = self._completed_analysis(self.client.post(self.submit_url, data))
                self.assertEqual(analysis.source_application_id, application.pk)
                self.assertIsNone(analysis.source_profile_id)
                self.assertFalse(analysis.resume)
                self.assertEqual(self.pipeline_inputs[-1][0], application.resume.name)
                self.assertEqual(self._stored_files(), original_files)
                response = self.client.post(
                    reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})
                )
                self.assertRedirects(response, self.history_url, fetch_redirect_response=False)
                self.assertTrue(self.application_storage.exists(application.resume.name))

    def test_legacy_upload_does_not_infer_profile_even_when_profile_resume_exists(self):
        self._save_profile_resume()
        response = self.client.post(
            self.submit_url,
            {"resume_file": _resume_upload(), "job_description": self.description},
        )
        analysis = self._completed_analysis(response)
        self.assertTrue(analysis.resume)
        self.assertIsNone(analysis.source_profile_id)
        self.assertIsNone(analysis.source_application_id)

    def test_repeated_profile_analyses_never_create_duplicate_resume_files(self):
        name = self._save_profile_resume()
        original_files = self._stored_files()
        for _ in range(3):
            analysis = self._completed_analysis(
                self.client.post(self.submit_url, self._payload("profile"))
            )
            self.assertEqual(analysis.source_profile_id, self.profile.pk)
            self.assertFalse(analysis.resume)
            self.assertEqual(self._stored_files(), original_files)
        self.assertEqual(self.run_analysis.call_count, 3)
        self.assertEqual(ResumeAnalysis.objects.filter(user=self.user).count(), 3)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.resume.name, name)

    def test_processing_analysis_blocks_duplicate_submissions(self):
        self._save_profile_resume()
        processing = ResumeAnalysis.objects.create(
            user=self.user,
            source_profile=self.profile,
            job_description=self.description,
            status="processing",
        )
        original_files = self._stored_files()
        for source in ("profile", "upload"):
            with self.subTest(source=source):
                response = self.client.post(self.submit_url, self._payload(source))
                self.assertRedirects(response, self.history_url, fetch_redirect_response=False)
                self.assertEqual(
                    list(ResumeAnalysis.objects.values_list("pk", flat=True)),
                    [processing.pk],
                )
                self.assertEqual(self._stored_files(), original_files)
        self.run_analysis.assert_not_called()

    def test_another_users_processing_analysis_does_not_block_the_owner(self):
        self._save_profile_resume()
        ResumeAnalysis.objects.create(
            user=self.other_user, job_description=self.description, status="processing"
        )
        self._completed_analysis(self.client.post(self.submit_url, self._payload("profile")))
        self.run_analysis.assert_called_once()


class ProfileResumeAnalysisValidationTest(ProfileResumeAnalysisTestCase):
    def test_missing_profile_resume_is_rejected_with_profile_link(self):
        self._assert_rejected(
            self.client.post(self.submit_url, self._payload("profile")),
            profile_link=True,
        )
        self.assertEqual(self._stored_files(), set())

    def test_missing_profile_row_is_safe_on_get_and_post(self):
        self.profile.delete()
        response = self.client.get(self.history_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"]["resume_source"].value(), "upload")
        self._assert_rejected(
            self.client.post(self.submit_url, self._payload("profile")),
            profile_link=True,
        )

    def test_missing_profile_storage_file_is_rejected_without_exposing_its_path(self):
        name = self._save_profile_resume()
        private_path = self.profile_storage.path(name)
        self.profile_storage.delete(name)
        response = self.client.post(self.submit_url, self._payload("profile"))
        self._assert_rejected(response, profile_link=True)
        self.assertNotContains(response, private_path)
        self.assertNotContains(response, "FileNotFoundError")
        self.assertNotContains(response, "Traceback")

    def test_upload_requires_a_file_and_never_falls_back_to_profile(self):
        self._save_profile_resume()
        for data in (
            {"resume_source": "upload", "job_description": self.description},
            {"job_description": self.description},
        ):
            with self.subTest(data=data):
                self._assert_rejected(self.client.post(self.submit_url, data))

    def test_application_source_requires_a_selected_application_with_a_resume(self):
        self._save_profile_resume()
        application = _make_app(self.user)
        for application_id in (None, application.pk, application.pk + 10000):
            with self.subTest(application_id=application_id):
                data = self._payload("application")
                if application_id is not None:
                    data["existing_application"] = application_id
                self._assert_rejected(self.client.post(self.submit_url, data))

    def test_invalid_job_descriptions_are_rejected_for_profile_and_upload(self):
        self._save_profile_resume()
        original_files = self._stored_files()
        invalid_descriptions = {
            "missing": None,
            "empty": "",
            "whitespace": " \n\t " * 10,
            "too_short": "x" * 19,
            "too_short_after_normalizing": "Python" + " \n" * 20 + "job",
            "too_long": "x" * 20001,
        }
        for source in ("profile", "upload"):
            for case, description in invalid_descriptions.items():
                with self.subTest(source=source, case=case):
                    data = self._payload(source)
                    if description is None:
                        del data["job_description"]
                    else:
                        data["job_description"] = description
                    self._assert_rejected(
                        self.client.post(self.submit_url, data), field="job_description"
                    )
                    self.assertEqual(self._stored_files(), original_files)

    def test_job_description_boundaries_and_whitespace_normalization_are_preserved(self):
        self._save_profile_resume()
        for source in ("profile", "upload"):
            for description in ("x" * 20, "x" * 20000, "  Python\n\t engineer   building APIs.  "):
                with self.subTest(source=source, length=len(description)):
                    expected = " ".join(description.split())
                    response = self.client.post(
                        self.submit_url,
                        self._payload(source, job_description=description),
                    )
                    analysis = self._completed_analysis(response)
                    self.assertEqual(analysis.job_description, expected)
                    self.assertEqual(self.pipeline_inputs[-1][2], expected)

    def test_manual_upload_extension_signature_empty_and_size_validation(self):
        self._save_profile_resume()
        original_files = self._stored_files()
        cases = (
            ("resume.exe", b"MZ executable"),
            ("resume.doc", b"legacy Word document"),
            ("resume.pdf", b"renamed text file"),
            ("resume.docx", b"renamed text file"),
            ("empty.pdf", b""),
            ("large.pdf", b"%PDF" + b"x" * (5 * 1024 * 1024)),
        )
        for filename, content in cases:
            with self.subTest(filename=filename, size=len(content)):
                response = self.client.post(
                    self.submit_url,
                    self._payload(
                        "upload", resume_file=SimpleUploadedFile(filename, content)
                    ),
                )
                self._assert_rejected(response, field="resume_file")
                self.assertEqual(self._stored_files(), original_files)

    def test_unknown_sources_cannot_be_disguised_as_valid_uploads(self):
        self._save_profile_resume()
        original_files = self._stored_files()
        for source in (
            "unknown", "PROFILE", "profile,upload", "../other.pdf",
            "https://example.invalid/resume.pdf",
        ):
            with self.subTest(source=source):
                response = self.client.post(
                    self.submit_url,
                    self._payload(source, resume_file=_resume_upload()),
                )
                self._assert_rejected(response, field="resume_source")
                self.assertEqual(self._stored_files(), original_files)

    def test_mixed_and_mismatched_sources_are_rejected(self):
        self._save_profile_resume()
        application = self._application_with_resume()
        original_files = self._stored_files()
        cases = (
            ("profile", True, False),
            ("profile", False, True),
            ("profile", True, True),
            ("upload", True, True),
            ("upload", False, True),
            ("application", True, True),
            ("application", True, False),
            (None, True, True),
        )
        for source, uploaded, existing in cases:
            with self.subTest(source=source, uploaded=uploaded, existing=existing):
                data = {"job_description": self.description}
                if source is not None:
                    data["resume_source"] = source
                if uploaded:
                    data["resume_file"] = _resume_upload()
                if existing:
                    data["existing_application"] = application.pk
                self._assert_rejected(self.client.post(self.submit_url, data))
                self.assertEqual(self._stored_files(), original_files)

    def test_conflicting_repeated_source_parameters_are_rejected(self):
        self._save_profile_resume()
        for sources in (["upload", "profile"], ["profile", "upload"]):
            with self.subTest(sources=sources):
                data = self._payload("upload", resume_source=sources)
                self._assert_rejected(self.client.post(self.submit_url, data))


class ProfileResumeAnalysisAuthorizationTest(ProfileResumeAnalysisTestCase):
    def test_all_analyzer_endpoints_require_authentication(self):
        self._save_profile_resume()
        analysis = ResumeAnalysis.objects.create(
            user=self.user,
            source_profile=self.profile,
            job_description=self.description,
            status="completed",
        )
        anonymous = _https_client()
        detail_url = reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})
        delete_url = reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})
        requests = (
            ("get", self.history_url),
            ("get", self.submit_url),
            ("post", self.submit_url),
            ("get", detail_url),
            ("get", delete_url),
            ("post", delete_url),
            ("delete", delete_url),
        )
        original_files = self._stored_files()
        for method, url in requests:
            with self.subTest(method=method, url=url):
                if method == "post" and url == self.submit_url:
                    response = anonymous.post(url, self._payload("profile"))
                else:
                    response = getattr(anonymous, method)(url)
                self.assertRedirects(
                    response,
                    f'{reverse("login")}?next={url}',
                    fetch_redirect_response=False,
                )
                self.assertEqual(ResumeAnalysis.objects.count(), 1)
                self.assertTrue(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
                self.assertEqual(self._stored_files(), original_files)
        self.run_analysis.assert_not_called()

    def test_other_users_profile_and_upload_analyses_are_not_readable_or_deletable(self):
        self._save_profile_resume(self.other_profile, text="Other confidential resume")
        for source in ("profile", "upload"):
            with self.subTest(source=source):
                analysis = ResumeAnalysis.objects.create(
                    user=self.other_user,
                    source_profile=self.other_profile if source == "profile" else None,
                    job_description="Other user's confidential job description.",
                    status="completed",
                    **_analysis_result(),
                )
                if source == "upload":
                    analysis.resume.save("other.pdf", ContentFile(_text_pdf()), save=True)
                original_files = self._stored_files()
                detail_url = reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})
                delete_url = reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})
                for method, url in (
                    ("get", detail_url),
                    ("get", delete_url),
                    ("post", delete_url),
                    ("delete", delete_url),
                ):
                    with self.subTest(method=method, url=url):
                        response = getattr(self.client, method)(url)
                        self.assertEqual(response.status_code, 404)
                        self.assertNotContains(
                            response, analysis.job_description, status_code=404
                        )
                        self.assertTrue(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
                        self.assertEqual(self._stored_files(), original_files)

    def test_history_is_owner_scoped_on_get_and_invalid_submission(self):
        self._save_profile_resume()
        own_analysis = self._completed_analysis(
            self.client.post(self.submit_url, self._payload("profile"))
        )
        other_application = self._application_with_resume(self.other_user)
        other_application.company = "CONFIDENTIAL_OTHER_COMPANY"
        other_application.save(update_fields=["company"])
        other_analysis = ResumeAnalysis.objects.create(
            user=self.other_user,
            source_application=other_application,
            job_description="CONFIDENTIAL_OTHER_JOB_DESCRIPTION",
            status="completed",
            **_analysis_result(),
        )
        other_url = reverse("resume_analysis_detail", kwargs={"pk": other_analysis.pk})
        responses = (
            self.client.get(self.history_url, {"user": self.other_user.pk}),
            self.client.get(self.submit_url),
            self.client.post(self.submit_url, self._payload("profile", job_description="")),
        )
        for response in responses:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                {item.pk for item in response.context["analyses"]}, {own_analysis.pk}
            )
            self.assertContains(
                response, reverse("resume_analysis_detail", kwargs={"pk": own_analysis.pk})
            )
            self.assertNotContains(response, other_url)
            self.assertNotContains(response, "CONFIDENTIAL_OTHER_COMPANY")
            self.assertNotContains(response, "CONFIDENTIAL_OTHER_JOB_DESCRIPTION")
            self.assertNotIn(
                other_application,
                response.context["form"].fields["existing_application"].queryset,
            )
        self.run_analysis.assert_called_once()

    def test_another_users_application_id_is_rejected_for_explicit_and_legacy_sources(self):
        self._save_profile_resume()
        application = self._application_with_resume(self.other_user)
        original_files = self._stored_files()
        for source in ("application", "profile", "upload", None):
            with self.subTest(source=source):
                data = self._payload(source, existing_application=application.pk)
                if source is None:
                    del data["resume_source"]
                response = self.client.post(self.submit_url, data)
                self._assert_rejected(response, field="existing_application")
                self.assertEqual(self._stored_files(), original_files)

    def test_client_profile_ids_paths_and_urls_never_select_another_users_file(self):
        own_name = self._save_profile_resume(text="Owner-only Python evidence")
        other_name = self._save_profile_resume(
            self.other_profile, text="Other-user confidential evidence"
        )
        original_files = self._stored_files()
        malicious_fields = (
            {"profile_id": self.other_profile.pk},
            {"source_profile": self.other_profile.pk},
            {"source_profile_id": self.other_profile.pk},
            {"profile": self.other_profile.pk, "user": self.other_user.pk},
            {"user_id": self.other_user.pk},
            {"resume_path": self.profile_storage.path(other_name)},
            {"resume": other_name, "resume_file": other_name},
            {"resume_path": "../../private_media/other-user.pdf"},
            {"resume_url": "https://example.invalid/private/other-user.pdf"},
        )
        for extra in malicious_fields:
            with self.subTest(fields=extra):
                analysis = self._completed_analysis(
                    self.client.post(self.submit_url, self._payload("profile", **extra))
                )
                self.assertEqual(analysis.user_id, self.user.pk)
                self.assertEqual(analysis.source_profile_id, self.profile.pk)
                self.assertFalse(analysis.resume)
                self.assertEqual(self.pipeline_inputs[-1][0], own_name)
                self.assertIn(b"Owner-only Python evidence", self.pipeline_inputs[-1][1])
                self.assertNotIn(b"Other-user confidential", self.pipeline_inputs[-1][1])
                self.assertEqual(self._stored_files(), original_files)

    def test_client_profile_injection_cannot_supply_a_missing_own_resume(self):
        other_name = self._save_profile_resume(self.other_profile)
        data = self._payload(
            "profile",
            profile_id=self.other_profile.pk,
            source_profile=self.other_profile.pk,
            source_profile_id=self.other_profile.pk,
            resume_path=self.profile_storage.path(other_name),
            resume_url="https://example.invalid/other-user.pdf",
        )
        self._assert_rejected(
            self.client.post(self.submit_url, data), profile_link=True
        )
        self.profile.delete()
        self._assert_rejected(
            self.client.post(self.submit_url, data), profile_link=True
        )


class ProfileResumeAnalysisLifecycleTest(ProfileResumeAnalysisTestCase):
    def test_owner_can_view_and_delete_profile_analysis_without_deleting_profile_resume(self):
        name = self._save_profile_resume()
        original_files = self._stored_files()
        analysis = self._completed_analysis(
            self.client.post(self.submit_url, self._payload("profile"))
        )
        detail_url = reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})
        delete_url = reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})
        detail = self.client.get(detail_url)
        self.assertContains(detail, "Overall Match Score")
        self.assertContains(detail, _analysis_result()["final_verdict"])
        self.assertNotContains(detail, self.profile_storage.path(name))
        confirmation = self.client.get(delete_url)
        self.assertEqual(confirmation.status_code, 200)
        self.assertTrue(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
        response = self.client.post(delete_url)
        self.assertRedirects(response, self.history_url, fetch_redirect_response=False)
        self.assertFalse(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.resume.name, name)
        self.assertTrue(self.profile_storage.exists(name))
        self.assertEqual(self._stored_files(), original_files)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertNotContains(self.client.get(self.history_url), detail_url)

    def test_deleting_manual_analysis_removes_only_its_private_upload(self):
        profile_name = self._save_profile_resume()
        analysis = self._completed_analysis(
            self.client.post(self.submit_url, self._payload("upload"))
        )
        upload_name = analysis.resume.name
        self.assertTrue(self.analysis_storage.exists(upload_name))
        response = self.client.post(
            reverse("resume_analysis_delete", kwargs={"pk": analysis.pk})
        )
        self.assertRedirects(response, self.history_url, fetch_redirect_response=False)
        self.assertFalse(ResumeAnalysis.objects.filter(pk=analysis.pk).exists())
        self.assertFalse(self.analysis_storage.exists(upload_name))
        self.assertTrue(self.profile_storage.exists(profile_name))

    def test_deleting_profile_sets_source_null_and_keeps_analysis_history_and_detail(self):
        self._save_profile_resume()
        analysis = self._completed_analysis(
            self.client.post(self.submit_url, self._payload("profile"))
        )
        self.profile.delete()
        analysis.refresh_from_db()
        self.assertIsNone(analysis.source_profile_id)
        self.assertEqual(analysis.status, "completed")
        self.assertFalse(analysis.resume)
        detail_url = reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})
        self.assertContains(self.client.get(detail_url), _analysis_result()["final_verdict"])
        self.assertContains(self.client.get(self.history_url), detail_url)


class ProfileResumeAnalysisFailureTest(ProfileResumeAnalysisTestCase):
    def test_safe_ai_and_extraction_errors_are_persisted_for_both_sources(self):
        name = self._save_profile_resume()
        errors = (
            ResumeAnalysisError("The AI provider timed out. Please try again."),
            ResumeExtractionError("This PDF is encrypted. Upload an unlocked PDF to continue."),
        )
        for source in ("profile", "upload"):
            for error in errors:
                with self.subTest(source=source, error=type(error).__name__):
                    self.run_analysis.side_effect = error
                    before_count = ResumeAnalysis.objects.count()
                    response = self.client.post(self.submit_url, self._payload(source))
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(ResumeAnalysis.objects.count(), before_count + 1)
                    analysis = ResumeAnalysis.objects.latest("pk")
                    self.assertEqual(analysis.status, "failed")
                    self.assertEqual(analysis.error_message, str(error))
                    self.assertIsNone(analysis.match_score)
                    self.assertEqual(analysis.parsed_resume, {})
                    self.assertEqual(bool(analysis.resume), source == "upload")
                    self.assertEqual(
                        analysis.source_profile_id,
                        self.profile.pk if source == "profile" else None,
                    )
                    detail_url = reverse("resume_analysis_detail", kwargs={"pk": analysis.pk})
                    self.assertRedirects(response, detail_url, fetch_redirect_response=False)
                    self.assertContains(self.client.get(detail_url), str(error))
                    self.assertContains(self.client.get(self.history_url), detail_url)
                    self.assertTrue(self.profile_storage.exists(name))

    def test_unexpected_errors_do_not_expose_internal_details_for_either_source(self):
        name = self._save_profile_resume()
        private_message = f"secret-provider-token raw resume text {self.profile_storage.path(name)}"
        self.run_analysis.side_effect = RuntimeError(private_message)
        for source in ("profile", "upload"):
            with self.subTest(source=source):
                response = self.client.post(self.submit_url, self._payload(source))
                self.assertEqual(response.status_code, 302)
                analysis = ResumeAnalysis.objects.latest("pk")
                self.assertEqual(analysis.status, "failed")
                self.assertTrue(analysis.error_message)
                self.assertNotIn(private_message, analysis.error_message)
                detail = self.client.get(response.url)
                self.assertContains(detail, analysis.error_message)
                for secret in ("secret-provider-token", "raw resume text", "RuntimeError", "Traceback"):
                    self.assertNotContains(detail, secret)
                self.assertNotContains(detail, self.profile_storage.path(name))

    def test_real_extraction_failures_are_safe_and_do_not_reach_ai(self):
        self.pipeline_patch.stop()
        scanned = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.write(scanned)
        cases = (
            ("scanned.pdf", scanned.getvalue(), "No readable text"),
            ("corrupt.docx", b"PK but not a document archive", "corrupt or unreadable"),
        )
        with patch("applications.services.resume_pipeline.get_groq_client") as ai_boundary:
            for source in ("profile", "upload"):
                for filename, content, expected_error in cases:
                    with self.subTest(source=source, filename=filename):
                        data = self._payload(source)
                        if source == "profile":
                            self.profile.resume.save(filename, ContentFile(content), save=True)
                        else:
                            data["resume_file"] = SimpleUploadedFile(filename, content)
                        response = self.client.post(self.submit_url, data)
                        self.assertEqual(response.status_code, 302)
                        analysis = ResumeAnalysis.objects.latest("pk")
                        self.assertEqual(analysis.status, "failed")
                        self.assertIn(expected_error, analysis.error_message)
                        detail = self.client.get(response.url)
                        self.assertContains(detail, expected_error)
                        self.assertNotContains(detail, "unexpected server error")
                        self.assertNotContains(detail, "Traceback")
            ai_boundary.assert_not_called()


class ProfileResumeAnalysisPipelineTest(ProfileResumeAnalysisTestCase):
    def test_profile_and_manual_sources_use_real_extraction_parsing_and_scoring(self):
        """Only the AI SDK client boundary is mocked in this request-to-history flow."""
        self.pipeline_patch.stop()
        self._save_profile_resume(extension="docx", text="Owner Python and Django evidence")
        original_files = self._stored_files()
        for source, extension in (("profile", "docx"), ("upload", "pdf"), ("upload", "docx")):
            with self.subTest(source=source, extension=extension):
                provider_client = Mock()
                provider_client.chat.completions.create.side_effect = [
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))
                        ]
                    )
                    for result in (
                        {"role": "Engineer", "required_skills": ["Python", "Django"]},
                        {"name": "Owner", "skills": ["python", "django"]},
                        {
                            "final_verdict": "Python and Django are evidenced.",
                            "improvement_suggestions": ["Add measurable project outcomes."],
                        },
                    )
                ]
                data = self._payload(source)
                if source == "upload":
                    data["resume_file"] = _resume_upload(
                        extension, "Owner Python and Django evidence"
                    )
                with patch(
                    "applications.services.resume_pipeline.get_groq_client",
                    return_value=provider_client,
                ) as ai_boundary:
                    response = self.client.post(self.submit_url, data)
                analysis = self._completed_analysis(response)
                ai_boundary.assert_called_once_with()
                self.assertEqual(provider_client.chat.completions.create.call_count, 3)
                resume_request = provider_client.chat.completions.create.call_args_list[1]
                self.assertIn(
                    "Owner Python and Django evidence",
                    resume_request.kwargs["messages"][1]["content"],
                )
                self.assertEqual(analysis.parsed_resume["skills"], ["python", "django"])
                self.assertEqual(analysis.parsed_job["required_skills"], ["Python", "Django"])
                self.assertEqual(analysis.match_score, 100)
                self.assertEqual(analysis.matching_skills, ["Python", "Django"])
                self.assertEqual(analysis.missing_skills, [])
                self.assertEqual(
                    analysis.final_verdict,
                    "The evidence-based match score is 100.00 out of 100, indicating "
                    "strong evidence of alignment. All stated required skills were "
                    "evidenced in the structured resume data.",
                )
                self.assertEqual(
                    analysis.improvement_suggestions, ["Add measurable project outcomes."]
                )
                self.assertContains(self.client.get(response.url), analysis.final_verdict)
                self.assertContains(self.client.get(self.history_url), response.url)
                if source == "profile":
                    self.assertFalse(analysis.resume)
                    self.assertEqual(analysis.source_profile_id, self.profile.pk)
                    self.assertEqual(self._stored_files(), original_files)
                else:
                    self.assertTrue(analysis.resume)
                    self.assertIsNone(analysis.source_profile_id)
