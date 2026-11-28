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

