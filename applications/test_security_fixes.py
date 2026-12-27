"""Unit tests verifying security fixes for Open Redirect and Account Email Collision."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.forms import ProfileResumeReviewForm
from applications.models import JobPosting, SavedJob


class SecurityFixesTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            password="alice-password-123",
        )
        self.other_user = User.objects.create_user(
            username="bob",
            email="bob@example.com",
            password="bob-password-123",
        )
        self.client.force_login(self.user)
        self.posting = JobPosting.objects.create(
            title="Backend Engineer",
            company_name="Acme Corp",
            location="Remote",
            source_name="adzuna",
            is_active=True,
        )

    def test_job_save_blocks_external_open_redirect(self):
        """HTTP_REFERER targeting an external domain must be rejected and fall back safely."""
        save_url = reverse("api_job_save", kwargs={"pk": self.posting.pk})
        response = self.client.post(
            save_url,
            HTTP_ACCEPT="text/html",
            HTTP_REFERER="https://malicious-phishing-site.com/steal-creds",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("job_matches"))

    def test_job_save_permits_safe_internal_referer(self):
        """HTTP_REFERER targeting the same host must be followed."""
        save_url = reverse("api_job_save", kwargs={"pk": self.posting.pk})
        safe_referer = "http://testserver/job-matches/?page=2"
        response = self.client.post(
            save_url,
            HTTP_ACCEPT="text/html",
            HTTP_REFERER=safe_referer,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, safe_referer)

    def test_profile_resume_review_rejects_duplicate_email(self):
        """ProfileResumeReviewForm must reject an email already owned by another user."""
        profile = self.user.profile
        form = ProfileResumeReviewForm(
            data={"email": "bob@example.com"},  # Bob's email
            user=self.user,
            profile=profile,
            suggestions={"email": "bob@example.com"},
        )
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)
        self.assertIn("An account with this email already exists.", form.errors["email"][0])

    def test_profile_resume_review_allows_own_email(self):
        """ProfileResumeReviewForm must permit the user's existing email."""
        profile = self.user.profile
        form = ProfileResumeReviewForm(
            data={"email": "alice@example.com"},
            user=self.user,
            profile=profile,
            suggestions={"email": "alice@example.com"},
        )
        self.assertTrue(form.is_valid())

    def test_company_import_handles_broker_offline_gracefully(self):
        """When Redis/Celery is offline or raises, company import must succeed and return valid JSON."""
        from unittest.mock import patch
        import json

        import_url = reverse("api_companies_import")
        candidate_data = {
            "name": "Acme Innovations",
            "domain": "acmeinnovations.com",
            "country": "IN",
            "external_id": "Q999999",
            "source": "wikidata",
        }

        with patch(
            "applications.company_views.research_company_technology_task.delay",
            side_effect=Exception("Redis connection refused on localhost:6379"),
        ):
            response = self.client.post(
                import_url,
                data=json.dumps(candidate_data),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 201)
            data = response.json()
            self.assertEqual(data.get("status"), "imported")
            self.assertEqual(data.get("research_status"), "offline")
            self.assertIsNotNone(data.get("company_id"))

    def test_company_list_sets_csrf_cookie(self):
        """CompanyListView must ensure the CSRF cookie is set on GET requests."""
        response = self.client.get(reverse("company_list"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("csrftoken", response.cookies)

    def test_verification_token_invalidates_after_email_verified(self):
        """Email verification token must not remain reusable as a login link after verification."""
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        from accounts.tokens import email_verification_token_generator

        user = User.objects.create_user(
            username="verifyonce",
            email="verifyonce@example.com",
            password="StrongPassword123!",
            is_active=True,
        )
        token = email_verification_token_generator.make_token(user)
        uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
        verify_url = reverse("verify_email", kwargs={"uidb64": uidb64, "token": token})

        self.client.logout()
        first = self.client.get(verify_url, follow=False)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(first.url, reverse("dashboard"))

        # Token must now be invalidated so replaying it cannot log back in.
        self.client.logout()
        self.assertFalse(email_verification_token_generator.check_token(user, token))
        second = self.client.get(verify_url, follow=False)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(second.url, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_register_form_rejects_case_variant_duplicate_email(self):
        """RegisterForm must reject duplicate emails regardless of casing."""
        from accounts.forms import RegisterForm

        form = RegisterForm(data={
            "first_name": "Alice",
            "last_name": "Clone",
            "username": "alice_clone",
            "email": "ALICE@EXAMPLE.COM",
            "password1": "StrongPassword123!",
            "password2": "StrongPassword123!",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_ssrf_blocks_cgnat_and_ipv4_mapped_loopback(self):
        """SSRF IP filter must block RFC 6598 CGNAT and IPv4-mapped loopback/metadata."""
        from applications.services.company_intelligence.security import is_ip_allowed

        self.assertFalse(is_ip_allowed("100.64.0.1"))
        self.assertFalse(is_ip_allowed("100.127.255.254"))
        self.assertFalse(is_ip_allowed("::ffff:127.0.0.1"))
        self.assertFalse(is_ip_allowed("::ffff:169.254.169.254"))
        self.assertTrue(is_ip_allowed("8.8.8.8"))

    def test_job_data_extractor_rejects_javascript_url_and_unrelated_event(self):
        """Email AI validator must drop javascript: URLs and disable unrelated notifications."""
        from datetime import datetime, timezone
        from email_integration.services.email_normalizer import NormalizedEmail
        from email_integration.services.job_data_extractor import JobDataExtractor

        email = NormalizedEmail(
            message_id="m1",
            thread_id="t1",
            subject="Security alert",
            sender="noreply@example.com",
            sender_email="noreply@example.com",
            sender_name="Example",
            received_at=datetime.now(timezone.utc),
            snippet="snippet",
            clean_text="body",
        )
        sanitized = JobDataExtractor._validate_and_sanitize(
            {
                "event_type": "UNRELATED_NOTIFICATION",
                "is_application_event": True,
                "job_url": "javascript:alert(1)",
            },
            email,
        )
        self.assertFalse(sanitized["is_application_event"])
        self.assertIsNone(sanitized["job_url"])

    def test_api_company_import_rejects_non_dict_and_strips_unsafe_website(self):
        """Company import API must reject non-object JSON and strip javascript: websites."""
        import json
        from unittest.mock import patch
        from applications.models import Company

        bad = self.client.post(
            reverse("api_companies_import"),
            data=json.dumps(["not", "an", "object"]),
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)

        with patch(
            "applications.company_views.research_company_technology_task.delay",
            side_effect=Exception("offline"),
        ):
            res = self.client.post(
                reverse("api_companies_import"),
                data=json.dumps({
                    "name": "Safe Co",
                    "domain": "safeco.io",
                    "website": "javascript:alert(1)",
                    "external_id": "Q1234567",
                    "source": "wikidata",
                }),
                content_type="application/json",
            )
        self.assertEqual(res.status_code, 201)
        company = Company.objects.get(pk=res.json()["company_id"])
        self.assertEqual(company.website, "")

    def test_company_intel_rejects_invalid_company_id_and_non_dict(self):
        """CompanyIntel API must return 400 instead of 500 for non-integer company_id."""
        import json

        res = self.client.post(
            reverse("api_company_intel_list"),
            data=json.dumps({"company_id": "not-an-int"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 400)

    def test_generate_narrative_handles_none_score(self):
        """Fallback narrative must not crash when deterministic match score is None."""
        from applications.services.resume_ai import JobRequirements, ResumeData, generate_narrative

        narrative = generate_narrative(
            JobRequirements(),
            ResumeData(),
            {"score": None, "missing_skills": []},
        )
        self.assertIn("Insufficient information", narrative.final_verdict)
        self.assertTrue(len(narrative.improvement_suggestions) > 0)

    def test_job_application_form_rejects_renamed_html_pdf(self):
        """JobApplicationForm must reject a fake PDF with non-PDF bytes."""
        from datetime import date
        from django.core.files.uploadedfile import SimpleUploadedFile
        from applications.forms import JobApplicationForm

        fake_pdf = SimpleUploadedFile(
            "resume.pdf",
            b"<script>alert(1)</script>",
            content_type="text/html",
        )
        form = JobApplicationForm(
            data={
                "company": "Acme",
                "role": "Developer",
                "employment_type": "Full Time",
                "status": "Applied",
                "applied_date": date.today().isoformat(),
                "application_source": "LinkedIn",
            },
            files={"resume": fake_pdf},
        )
        self.assertFalse(form.is_valid())
        self.assertIn("resume", form.errors)

    def test_email_review_action_prevents_replay_and_bad_app_id(self):
        """EmailReviewActionView must reject replaying resolved items and non-int application_id."""
        from email_integration.models import EmailAccount, EmailReviewItem, ProcessedEmail

        account = EmailAccount.objects.create(
            user=self.user,
            email_address="alice@gmail.com",
            provider="gmail",
            encrypted_refresh_token="dummy",
        )
        proc = ProcessedEmail.objects.create(
            email_account=account,
            provider_message_id="msg-replay-1",
            sender="Recruiter <recruiter@example.com>",
            subject="Application received",
        )
        item = EmailReviewItem.objects.create(
            user=self.user,
            processed_email=proc,
            review_reason="ambiguous_application_match",
            extracted_data={"company_name": "Acme", "job_role": "Engineer"},
        )
        url = reverse("email_integration:review_action", kwargs={"pk": item.pk})

        # Non-int application_id returns redirect with error, not 500
        bad_merge = self.client.post(url, {"action": "merge_existing", "application_id": "abc"})
        self.assertEqual(bad_merge.status_code, 302)

        # Confirm once creates 1 application
        from applications.models import JobApplication
        self.client.post(url, {"action": "confirm_new"})
        self.assertEqual(JobApplication.objects.filter(user=self.user).count(), 1)
        app = JobApplication.objects.get(user=self.user)
        self.assertEqual(app.recruiter_email, "recruiter@example.com")

        # Replaying confirm_new must NOT create a duplicate application
        self.client.post(url, {"action": "confirm_new"})
        self.assertEqual(JobApplication.objects.filter(user=self.user).count(), 1)

