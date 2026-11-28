import datetime
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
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
        """Test that the Gowitek confirmation email from LinkedIn is classified and extracted correctly."""
        email = NormalizedEmail(
            message_id="msg_gowitek_001",
            thread_id="th_gowitek_001",
            sender="LinkedIn <jobs-noreply@linkedin.com>",
            sender_email="jobs-noreply@linkedin.com",
            sender_name="LinkedIn",
            subject="Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner",
            snippet="Your application was sent to Gowitek. Review your application details.",
            clean_text=(
                "Hi Candidate,\n\n"
                "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner.\n\n"
                "You applied using your LinkedIn profile.\n"
                "Best regards,\nLinkedIn Team"
            ),
            received_at=timezone.now(),
        )

        # 1. Rule-based classifier
        event_type, confidence, reason = RuleBasedClassifier.classify(email)
        self.assertIn(event_type, ("APPLICATION_SUBMITTED", "APPLICATION_CONFIRMATION"))
        self.assertGreaterEqual(confidence, 0.9)

        # 2. JobDataExtractor
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_job_related"])
        self.assertTrue(extracted["is_application_event"])
        self.assertIn(extracted["event_type"], ("APPLICATION_SUBMITTED", "APPLICATION_CONFIRMATION"))
        self.assertEqual(extracted["company_name"], "Gowitek")
        self.assertEqual(extracted["job_title"], "Agentic AI + Digital Transformation Partner")
        self.assertEqual(extracted["job_role"], "Agentic AI + Digital Transformation Partner")
        self.assertEqual(extracted["application_status"], "APPLIED")
        self.assertEqual(extracted["source"], "LinkedIn")
        self.assertIsNone(extracted["job_url"])

    def test_1_linkedin_application_confirmation(self):
        """Regression Test 1: LinkedIn application confirmation email."""
        email = NormalizedEmail(
            message_id="li_app_01",
            thread_id="th_li_01",
            sender="LinkedIn <jobs-noreply@linkedin.com>",
            sender_email="jobs-noreply@linkedin.com",
            sender_name="LinkedIn",
            subject="Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner",
            snippet="Your application was sent to Gowitek",
            clean_text="Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner",
            received_at=timezone.now(),
        )
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["company_name"], "Gowitek")
        self.assertEqual(extracted["job_title"], "Agentic AI + Digital Transformation Partner")
        self.assertEqual(extracted["source"], "LinkedIn")

    def test_2_indeed_application_confirmation(self):
        """Regression Test 2: Indeed application confirmation email."""
        email = NormalizedEmail(
            message_id="indeed_app_01",
            thread_id="th_indeed_01",
            sender="Indeed Applications <apply-confirmations@indeed.com>",
            sender_email="apply-confirmations@indeed.com",
            sender_name="Indeed Applications",
            subject="Application submitted: Senior Python Engineer at CloudScale",
            snippet="Thank you for applying. Your application was submitted to CloudScale.",
            clean_text="Your application has been submitted to CloudScale for Senior Python Engineer.",
            received_at=timezone.now(),
        )
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["company_name"], "CloudScale")
        self.assertEqual(extracted["job_title"], "Senior Python Engineer")
        self.assertEqual(extracted["source"], "Indeed")

    def test_3_naukri_application_confirmation(self):
        """Regression Test 3: Naukri application confirmation email."""
        email = NormalizedEmail(
            message_id="naukri_app_01",
            thread_id="th_naukri_01",
            sender="Naukri FastForward <alerts@naukri.com>",
            sender_email="alerts@naukri.com",
            sender_name="Naukri FastForward",
            subject="You successfully applied for InfoSys for Lead Cloud Architect",
            snippet="Your application for Lead Cloud Architect has been sent to InfoSys.",
            clean_text="We have received your application for InfoSys.",
            received_at=timezone.now(),
        )
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["company_name"], "InfoSys")
        self.assertEqual(extracted["job_title"], "Lead Cloud Architect")
        self.assertEqual(extracted["source"], "Naukri")

    def test_4_generic_company_application_confirmation(self):
        """Regression Test 4: Generic company direct application confirmation email."""
        email = NormalizedEmail(
            message_id="spotify_app_01",
            thread_id="th_spotify_01",
            sender="Spotify Careers <jobs@spotify.com>",
            sender_email="jobs@spotify.com",
            sender_name="Spotify Careers",
            subject="Thank you for applying to Spotify for Data Scientist",
            snippet="Thank you for your application to Spotify.",
            clean_text="We have received your application for Data Scientist at Spotify.",
            received_at=timezone.now(),
        )
        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["company_name"], "Spotify")
        self.assertEqual(extracted["job_title"], "Data Scientist")

    def test_5_interview_invitation(self):
        """Regression Test 5: Interview invitation email."""
        email = NormalizedEmail(
            message_id="interview_01",
            thread_id="th_interview_01",
            sender="talent@gowitek.com",
            sender_email="talent@gowitek.com",
            sender_name="Gowitek Talent Team",
            subject="Invitation to interview: Gowitek - Agentic AI + Digital Transformation Partner",
            snippet="We'd like to invite you to an interview.",
            clean_text="We were impressed by your resume and would like to schedule your interview.",
            received_at=timezone.now(),
        )
        event_type, conf, reason = RuleBasedClassifier.classify(email)
        self.assertEqual(event_type, "INTERVIEW_INVITATION")

        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["event_type"], "INTERVIEW_INVITATION")
        self.assertEqual(extracted["company_name"], "Gowitek")

    def test_6_rejection_notification(self):
        """Regression Test 6: Rejection notification email."""
        email = NormalizedEmail(
            message_id="rejection_01",
            thread_id="th_rejection_01",
            sender="talent@acmelabs.com",
            sender_email="talent@acmelabs.com",
            sender_name="Acme Labs Recruiting",
            subject="Update regarding your application at Acme Labs",
            snippet="Unfortunately, we will not be moving forward.",
            clean_text="Unfortunately, we have decided not to move forward with other candidates whose experience more closely matches.",
            received_at=timezone.now(),
        )
        event_type, conf, reason = RuleBasedClassifier.classify(email)
        self.assertEqual(event_type, "REJECTION")

        extracted = JobDataExtractor.extract(email)
        self.assertTrue(extracted["is_application_event"])
        self.assertEqual(extracted["event_type"], "REJECTION")
        self.assertEqual(extracted["company_name"], "Acme Labs")

    def test_7_promotional_recruitment_email(self):
        """Regression Test 7: Promotional recruitment job recommendation digest email."""
        email = NormalizedEmail(
            message_id="digest_01",
            thread_id="th_digest_01",
            sender="LinkedIn <jobalerts-noreply@linkedin.com>",
            sender_email="jobalerts-noreply@linkedin.com",
            sender_name="LinkedIn",
            subject="Weekly Job Digest: Top job picks for you",
            snippet="View all 15 new jobs based on your job search",
            clean_text="Based on your job search, see more jobs like this:\n1. AI Engineer at OpenAI\n2. Staff Architect at Stripe",
            received_at=timezone.now(),
        )
        event_type, conf, reason = RuleBasedClassifier.classify(email)
        self.assertEqual(event_type, "JOB_ALERT")

        extracted = JobDataExtractor.extract(email)
        self.assertFalse(extracted["is_application_event"])
        self.assertEqual(extracted["event_type"], "JOB_ALERT")

    def test_8_unrelated_linkedin_notification(self):
        """Regression Test 8: Unrelated LinkedIn social network notification."""
        email = NormalizedEmail(
            message_id="unrelated_01",
            thread_id="th_unrelated_01",
            sender="LinkedIn <updates-noreply@linkedin.com>",
            sender_email="updates-noreply@linkedin.com",
            sender_name="LinkedIn",
            subject="Alex Rivera and 3 others viewed your profile this week",
            snippet="See who viewed your profile on LinkedIn",
            clean_text="People are looking at your profile. Connect with them to expand your network.",
            received_at=timezone.now(),
        )
        event_type, conf, reason = RuleBasedClassifier.classify(email)
        self.assertEqual(event_type, "UNRELATED_NOTIFICATION")

        extracted = JobDataExtractor.extract(email)
        self.assertFalse(extracted["is_application_event"])
        self.assertEqual(extracted["event_type"], "UNRELATED_NOTIFICATION")

    def test_gowitek_end_to_end_pipeline_inserts_into_database(self):
        """Test full pipeline from Gmail fetch -> DB insertion for Gowitek email."""
        mock_raw_message = {
            "id": "gowitek_raw_123",
            "threadId": "gowitek_thread_123",
            "internalDate": str(int(timezone.now().timestamp() * 1000)),
            "snippet": "Your application was sent to Gowitek",
            "payload": {
                "headers": [
                    {"name": "From", "value": "LinkedIn <jobs-noreply@linkedin.com>"},
                    {"name": "To", "value": "applicant@example.com"},
                    {"name": "Subject", "value": "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner"},
                    {"name": "Date", "value": "Fri, 28 Nov 2026 10:00:00 +0000"},
                ],
                "mimeType": "text/plain",
                "body": {
                    "data": "WW91ciBhcHBsaWNhdGlvbiB3YXMgc2VudCB0byBHb3dpdGVrIHwgQWdlbnRpYyBBSSArIERpZ2l0YWwgVHJhbnNmb3JtYXRpb24gUGFydG5lci4="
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
        self.assertEqual(app.application_source, "LinkedIn")

        # Verify JobApplicationEmailEvent record
        event = JobApplicationEmailEvent.objects.filter(application=app).first()
        self.assertIsNotNone(event)
        self.assertIn(event.event_type, ("APPLICATION_SUBMITTED", "APPLICATION_CONFIRMATION"))
        self.assertEqual(event.detected_status, "Applied")

        # Verify ProcessedEmail record
        proc = ProcessedEmail.objects.get(provider_message_id="gowitek_raw_123")
        self.assertEqual(proc.processing_status, "processed")
        self.assertEqual(proc.detected_company, "Gowitek")
        self.assertEqual(proc.detected_role, "Agentic AI + Digital Transformation Partner")

    def test_duplicate_application_prevention(self):
        """Test that re-processing the same application confirmation attaches event without duplicating JobApplication."""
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
                    {"name": "From", "value": "jobs-noreply@linkedin.com"},
                    {"name": "To", "value": "applicant@example.com"},
                    {"name": "Subject", "value": "Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner"},
                ],
                "mimeType": "text/plain",
                "body": {
                    "data": "WW91ciBhcHBsaWNhdGlvbiB3YXMgc2VudCB0byBHb3dpdGVrLg=="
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
        self.assertEqual(JobApplicationEmailEvent.objects.filter(application=app).count(), 1)

    def test_retry_and_reprocess_ignored_email_view(self):
        """Test that an ignored email can be reprocessed via the retry view or bulk endpoint."""
        # Create an ignored email record
        ignored_proc = ProcessedEmail.objects.create(
            email_account=self.account,
            provider_message_id="msg_ignored_retry_01",
            sender="LinkedIn <jobs-noreply@linkedin.com>",
            subject="Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner",
            snippet="Your application was sent to Gowitek",
            processing_status="ignored",
            event_type="UNKNOWN",
            received_at=timezone.now(),
        )

        self.client.force_login(self.user)

        # Call single reprocess endpoint
        response = self.client.post(
            reverse("email_integration:reprocess_email", kwargs={"pk": ignored_proc.pk})
        )
        self.assertEqual(response.status_code, 302)

        # Reload ignored_proc
        ignored_proc.refresh_from_db()
        self.assertEqual(ignored_proc.processing_status, "processed")
        self.assertEqual(ignored_proc.detected_company, "Gowitek")

        # Verify JobApplication was created
        app = JobApplication.objects.filter(user=self.user, company="Gowitek").first()
        self.assertIsNotNone(app)
        self.assertEqual(app.role, "Agentic AI + Digital Transformation Partner")

        # Test bulk reprocess endpoint
        bulk_resp = self.client.post(reverse("email_integration:reprocess_all"))
        self.assertEqual(bulk_resp.status_code, 302)
