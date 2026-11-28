import datetime
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from applications.models import JobApplication
from email_integration.models import (
    EmailAccount,
    JobApplicationEmailEvent,
    ProcessedEmail,
)
from email_integration.services.email_classifier import RuleBasedClassifier
from email_integration.services.email_normalizer import EmailNormalizer, NormalizedEmail
from email_integration.services.email_sync import EmailSyncService
from email_integration.services.job_data_extractor import JobDataExtractor
from email_integration.services.token_manager import encrypt_token

User = get_user_model()


class ApplicationConfirmationPipelineTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="testapplicant",
            email="applicant@example.com",
            password="testpassword123",
        )
        self.account = EmailAccount.objects.create(
            user=self.user,
            email_address="applicant@example.com",
            provider="google",
            encrypted_refresh_token=encrypt_token("mock-refresh-token"),
            is_active=True,
        )

    def test_gowitek_email_classification_and_extraction(self):
        """Test that the Gowitek confirmation email is classified and extracted correctly."""
        email = NormalizedEmail(
            message_id="msg_gowitek_001",
            thread_id="th_gowitek_001",
            sender="Gowitek Careers <jobs@gowitek.com>",
            sender_email="jobs@gowitek.com",
            sender_name="Gowitek Careers",
            subject="Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner",
            snippet="Thank you for applying. We have received your application for the Agentic AI + Digital Transformation Partner position.",
            clean_text=(
                "Hi Applicant,\n\n"
                "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner.\n"
                "Review your application and job details here: https://www.linkedin.com/jobs/view/4102938471/\n\n"
                "Best regards,\nGowitek Hiring Team"
            ),
            received_at=timezone.now(),
        )

        # 1. Rule-based classifier
        event_type, confidence, reason = RuleBasedClassifier.classify(email)
        self.assertEqual(event_type, "APPLICATION_CONFIRMATION")
        self.assertGreaterEqual(confidence, 0.9)

        # 2. JobDataExtractor
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_job_related"])
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["event_type"], "APPLICATION_CONFIRMATION")
        self.assertEqual(extracted["company_name"], "Gowitek")
        self.assertEqual(extracted["job_role"], "Agentic AI + Digital Transformation Partner")
        self.assertEqual(extracted["job_url"], "https://www.linkedin.com/jobs/view/4102938471/")

    def test_diverse_confirmation_formats_extraction(self):
        """Test recognition and extraction of diverse application confirmation subjects."""
        test_cases = [
            {
                "subject": "Application submitted: Senior Backend Engineer at Stripe",
                "clean_text": "Thank you for submitting your application for Senior Backend Engineer at Stripe.",
                "expected_company": "Stripe",
                "expected_role": "Senior Backend Engineer",
            },
            {
                "subject": "Successfully applied to Datadog for Solutions Architect",
                "clean_text": "You have successfully applied to Datadog for the Solutions Architect role.",
                "expected_company": "Datadog",
                "expected_role": "Solutions Architect",
            },
            {
                "subject": "We have received your application for Full Stack Developer at Figma",
                "clean_text": "We have received your application. The hiring team is reviewing your profile.",
                "expected_company": "Figma",
                "expected_role": "Full Stack Developer",
            },
        ]

        for tc in test_cases:
            with self.subTest(subject=tc["subject"]):
                email = NormalizedEmail(
                    message_id="msg_test",
                    thread_id="th_test",
                    sender="recruiting@example.com",
                    sender_email="recruiting@example.com",
                    sender_name="Recruiter",
                    subject=tc["subject"],
                    snippet=tc["clean_text"][:100],
                    clean_text=tc["clean_text"],
                    received_at=timezone.now(),
                )
                extracted = JobDataExtractor.extract(email)
                self.assertTrue(extracted["is_application_event"])
                self.assertEqual(extracted["event_type"], "APPLICATION_CONFIRMATION")
                self.assertEqual(extracted["company_name"], tc["expected_company"])
                self.assertEqual(extracted["job_role"], tc["expected_role"])

    def test_gowitek_end_to_end_pipeline_inserts_into_database(self):
        """Test full pipeline from Gmail fetch -> DB insertion for Gowitek email."""
        mock_raw_message = {
            "id": "gowitek_raw_123",
            "threadId": "gowitek_thread_123",
            "internalDate": str(int(timezone.now().timestamp() * 1000)),
            "snippet": "Your application was sent to Gowitek",
            "payload": {
                "headers": [
                    {"name": "From", "value": "Gowitek Team <talent@gowitek.com>"},
                    {"name": "To", "value": "applicant@example.com"},
                    {"name": "Subject", "value": "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner"},
                    {"name": "Date", "value": "Fri, 28 Nov 2026 10:00:00 +0000"},
                ],
                "mimeType": "text/plain",
                "body": {
                    "data": "WW91ciBhcHBsaWNhdGlvbiB3YXMgc2VudCB0byBHb3dpdGVrIHwgQWdlbnRpYyBBSSArIERpZ2l0YWwgVHJhbnNmb3JtYXRpb24gUGFydG5lci4gVmlldzogaHR0cHM6Ly93d3cubGlua2VkaW4uY29tL2pvYnMvdmlldy80MTAyOTM4NDcxLw=="
                },
            },
        }

        with patch("email_integration.services.email_sync.GmailClient") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value = mock_client
            mock_client.list_messages.return_value = ([{"id": "gowitek_raw_123", "threadId": "gowitek_thread_123"}], None, 1)
            mock_client.get_message.return_value = mock_raw_message

            stats = EmailSyncService.sync_account(self.account, max_messages=10)

        self.assertEqual(stats["applications_created"], 1)
        self.assertEqual(stats["messages_processed"], 1)

        # Verify application in database
        app = JobApplication.objects.filter(user=self.user, company="Gowitek").first()
        self.assertIsNotNone(app)
        self.assertEqual(app.company, "Gowitek")
        self.assertEqual(app.role, "Agentic AI + Digital Transformation Partner")
        self.assertEqual(app.status, "Applied")
        self.assertEqual(app.job_link, "https://www.linkedin.com/jobs/view/4102938471/")
        self.assertEqual(app.recruiter_email, "talent@gowitek.com")

        # Verify JobApplicationEmailEvent record
        event = JobApplicationEmailEvent.objects.filter(application=app).first()
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, "APPLICATION_CONFIRMATION")
        self.assertEqual(event.detected_status, "Applied")

        # Verify ProcessedEmail record
        proc = ProcessedEmail.objects.get(provider_message_id="gowitek_raw_123")
        self.assertEqual(proc.processing_status, "processed")
        self.assertEqual(proc.detected_company, "Gowitek")
        self.assertEqual(proc.detected_role, "Agentic AI + Digital Transformation Partner")

    def test_duplicate_application_prevention(self):
        """Test that re-processing the same application confirmation attaches event without duplicating JobApplication."""
        # Pre-create an application for Gowitek
        app = JobApplication.objects.create(
            user=self.user,
            company="Gowitek",
            role="Agentic AI + Digital Transformation Partner",
            status="Applied",
            applied_date=timezone.now().date(),
        )

        mock_raw_message = {
            "id": "gowitek_raw_456",
            "threadId": "gowitek_thread_456",
            "internalDate": str(int(timezone.now().timestamp() * 1000)),
            "snippet": "Your application was sent to Gowitek",
            "payload": {
                "headers": [
                    {"name": "From", "value": "talent@gowitek.com"},
                    {"name": "To", "value": "applicant@example.com"},
                    {"name": "Subject", "value": "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner"},
                ],
                "mimeType": "text/plain",
                "body": {
                    "data": "WW91ciBhcHBsaWNhdGlvbiB3YXMgc2VudCB0byBHb3dpdGVrLiBodHRwczovL2xpbmtlZGluLmNvbS9qb2JzL3ZpZXcvNDEwMjkzODQ3MS8="
                },
            },
        }

        with patch("email_integration.services.email_sync.GmailClient") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value = mock_client
            mock_client.list_messages.return_value = ([{"id": "gowitek_raw_456", "threadId": "gowitek_thread_456"}], None, 1)
            mock_client.get_message.return_value = mock_raw_message

            stats = EmailSyncService.sync_account(self.account, max_messages=10)

        # Did NOT create a duplicate JobApplication
        self.assertEqual(stats["applications_created"], 0)
        self.assertEqual(stats["updates_detected"], 1)
        self.assertEqual(JobApplication.objects.filter(user=self.user, company="Gowitek").count(), 1)

        # Attached event to the pre-existing application
        self.assertEqual(JobApplicationEmailEvent.objects.filter(application=app).count(), 1)

    def test_ignored_email_diagnostic_logging(self):
        """Test that ignored emails record an explicit diagnostic reason in processing_error."""
        mock_newsletter = {
            "id": "newsletter_001",
            "threadId": "newsletter_th_001",
            "internalDate": str(int(timezone.now().timestamp() * 1000)),
            "snippet": "Check out our weekly job digest",
            "payload": {
                "headers": [
                    {"name": "From", "value": "alerts@jobboard.com"},
                    {"name": "To", "value": "applicant@example.com"},
                    {"name": "Subject", "value": "Weekly Job Digest: 10 new jobs you may be interested in"},
                ],
                "mimeType": "text/plain",
                "body": {"data": "SGVyZSBhcmUgam9icyB5b3UgbWF5IGJlIGludGVyZXN0ZWQgaW4="},
            },
        }

        with patch("email_integration.services.email_sync.GmailClient") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value = mock_client
            mock_client.list_messages.return_value = ([{"id": "newsletter_001", "threadId": "newsletter_th_001"}], None, 1)
            mock_client.get_message.return_value = mock_newsletter

            stats = EmailSyncService.sync_account(self.account, max_messages=10)

        self.assertEqual(stats["ignored"], 1)
        proc = ProcessedEmail.objects.get(provider_message_id="newsletter_001")
        self.assertEqual(proc.processing_status, "ignored")
        self.assertIn("Ignored: Identified as job alert recommendation digest", proc.processing_error)
