import base64
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from django.contrib.auth.models import User
from django.test import TestCase
from applications.models import JobApplication
from email_integration.models import (
    EmailAccount,
    EmailReviewItem,
    JobApplicationEmailEvent,
    ProcessedEmail,
)
from email_integration.services.application_matcher import ApplicationMatcher
from email_integration.services.email_normalizer import NormalizedEmail
from email_integration.services.email_sync import EmailSyncService
from email_integration.services.status_mapper import StatusMapper
from email_integration.services.token_manager import encrypt_token


class SyncAndMatchingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="syncuser", password="password123!")
        self.account = EmailAccount.objects.create(
            user=self.user,
            email_address="syncuser@gmail.com",
            encrypted_refresh_token=encrypt_token("mock-refresh-token"),
            is_active=True,
        )

    def _make_gmail_message(self, msg_id: str, thread_id: str, subject: str, body: str, sender: str = "jobs@company.com"):
        return {
            "id": msg_id,
            "threadId": thread_id,
            "snippet": subject,
            "internalDate": "1700000000000",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": subject},
                    {"name": "From", "value": sender},
                    {"name": "Date", "value": "Thu, 28 Nov 2026 10:00:00 +0000"},
                ],
                "parts": [
                    {
                        "mimeType": "text/plain",
                        "body": {
                            "data": base64.urlsafe_b64encode(body.encode("utf-8")).decode("utf-8")
                        },
                    }
                ],
            },
        }

    @patch("email_integration.services.email_sync.GmailClient")
    def test_confirmation_email_creates_application_and_event(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        raw_msg = self._make_gmail_message(
            msg_id="msg_app_1",
            thread_id="th_app_1",
            subject="Your application to Microsoft for Python Developer was submitted",
            body="Thank you for applying to Microsoft for Python Developer. Your application was received.",
            sender="Microsoft Careers <careers@microsoft.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "msg_app_1", "threadId": "th_app_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "9999"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["applications_created"], 1)

        # Check JobApplication created
        app = JobApplication.objects.get(user=self.user, company="Microsoft")
        self.assertEqual(app.status, "Applied")
        self.assertIn("Python", app.role)

        # Check ProcessedEmail
        proc = ProcessedEmail.objects.get(email_account=self.account, provider_message_id="msg_app_1")
        self.assertEqual(proc.processing_status, "processed")

        # Check JobApplicationEmailEvent
        event = JobApplicationEmailEvent.objects.get(application=app)
        self.assertEqual(event.event_type, "APPLICATION_CONFIRMATION")
        self.assertEqual(event.detected_status, "Applied")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_idempotent_duplicate_message_does_not_duplicate_application(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        raw_msg = self._make_gmail_message(
            msg_id="msg_dup_1",
            thread_id="th_dup_1",
            subject="Thank you for applying to Netflix for Senior Engineer",
            body="Thank you for applying to Netflix for Senior Engineer. Your application was received.",
            sender="Netflix Talent <talent@netflix.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "msg_dup_1", "threadId": "th_dup_1"}], None, 1)
        mock_client.list_history.return_value = ([], None, "10002")
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "10001"}

        # Run 1
        stats1 = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats1["applications_created"], 1)
        self.assertEqual(JobApplication.objects.filter(user=self.user, company="Netflix").count(), 1)

        # Run 2 with the same message
        stats2 = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats2["applications_created"], 0)
        self.assertEqual(JobApplication.objects.filter(user=self.user, company="Netflix").count(), 1)
        self.assertEqual(JobApplicationEmailEvent.objects.filter(application__company="Netflix").count(), 1)

    @patch("email_integration.services.email_sync.GmailClient")
    def test_followup_interview_matches_existing_application_and_updates_status(self, mock_client_cls):
        # Existing application
        app = JobApplication.objects.create(
            user=self.user,
            company="Amazon",
            role="SDE II",
            status="Applied",
            applied_date=datetime.now(timezone.utc).date(),
        )

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        raw_msg = self._make_gmail_message(
            msg_id="msg_amz_int",
            thread_id="th_amz_1",
            subject="Invitation to interview with Amazon for SDE II",
            body="We would like to invite you to an interview with Amazon for the SDE II position.",
            sender="Amazon Recruiting <recruiting@amazon.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "msg_amz_int", "threadId": "th_amz_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "10002"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["updates_detected"], 1)

        app.refresh_from_db()
        self.assertEqual(app.status, "Interview")
        self.assertTrue(JobApplicationEmailEvent.objects.filter(application=app, event_type="INTERVIEW_INVITATION").exists())

    def test_status_mapper_does_not_downgrade_out_of_order_status(self):
        # Out of order timestamp
        can_update, reason = StatusMapper.should_update_status(
            current_status="Offer",
            new_status="Applied",
            event_timestamp=datetime.now(timezone.utc) - timedelta(days=5),
            last_event_timestamp=datetime.now(timezone.utc),
        )
        self.assertFalse(can_update)
        self.assertIn("older", reason.lower())

        # Hierarchy downgrade attempt
        can_downgrade, reason2 = StatusMapper.should_update_status(
            current_status="Offer",
            new_status="Applied",
        )
        self.assertFalse(can_downgrade)
        self.assertIn("downgrade", reason2.lower())

    def test_status_mapper_allows_rejection_from_any_active_status(self):
        can_update, reason = StatusMapper.should_update_status(
            current_status="Interview",
            new_status="Rejected",
        )
        self.assertTrue(can_update)

    @patch("email_integration.services.email_sync.GmailClient")
    def test_ambiguous_company_match_queues_review_item(self, mock_client_cls):
        # User applied for two separate roles at Apple
        app1 = JobApplication.objects.create(
            user=self.user,
            company="Apple",
            role="iOS Engineer",
            status="Applied",
            applied_date=datetime.now(timezone.utc).date(),
        )
        app2 = JobApplication.objects.create(
            user=self.user,
            company="Apple",
            role="macOS CoreOS Engineer",
            status="Applied",
            applied_date=datetime.now(timezone.utc).date(),
        )

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        # Email mentions Apple without clearly specifying which role
        raw_msg = self._make_gmail_message(
            msg_id="msg_apple_ambiguous",
            thread_id="th_new_thread_99",
            subject="Update from Apple Recruiting",
            body="We would like to invite you to an interview at Apple. Please reply with your availability.",
            sender="Apple Recruiting <recruiter@apple.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "msg_apple_ambiguous", "threadId": "th_new_thread_99"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "10003"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["reviews_queued"], 1)

        # Confirm EmailReviewItem created
        self.assertTrue(EmailReviewItem.objects.filter(user=self.user, review_reason="ambiguous_application_match").exists())
