import base64
from unittest.mock import MagicMock, patch
from django.contrib.auth.models import User
from django.test import TestCase
from applications.models import JobApplication
from email_integration.models import (
    EmailAccount,
    JobApplicationEmailEvent,
    ProcessedEmail,
)
from email_integration.services.email_sync import EmailSyncService
from email_integration.services.token_manager import encrypt_token


class EmailSyncRobustnessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="sync_tester", password="password123!")
        self.account = EmailAccount.objects.create(
            user=self.user,
            email_address="sync_tester@gmail.com",
            encrypted_refresh_token=encrypt_token("mock-refresh-token"),
            is_active=True,
            sync_cursor="",
        )

    def _make_gmail_message(
        self,
        msg_id: str,
        thread_id: str,
        subject: str,
        body: str,
        sender: str = "jobs@company.com",
        headers: list = None,
        extra_parts: list = None,
    ):
        base_headers = [
            {"name": "Subject", "value": subject},
            {"name": "From", "value": sender},
            {"name": "Date", "value": "Thu, 28 Nov 2026 10:00:00 +0000"},
        ]
        if headers:
            base_headers.extend(headers)

        parts = [
            {
                "mimeType": "text/plain",
                "body": {
                    "data": base64.urlsafe_b64encode(body.encode("utf-8")).decode("utf-8")
                },
            }
        ]
        if extra_parts:
            parts.extend(extra_parts)

        return {
            "id": msg_id,
            "threadId": thread_id,
            "snippet": subject[:200],
            "internalDate": "1700000000000",
            "payload": {
                "headers": base_headers,
                "parts": parts,
            },
        }

    @patch("email_integration.services.email_sync.GmailClient")
    def test_1_normal_email_synchronization(self, mock_client_cls):
        """Test standard normal application confirmation email."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        raw_msg = self._make_gmail_message(
            msg_id="normal_msg_1",
            thread_id="normal_th_1",
            subject="Your application to Datadog for Backend Engineer was submitted",
            body="Thank you for applying to Datadog for Backend Engineer.",
            sender="Datadog Recruiting <recruiting@datadoghq.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "normal_msg_1", "threadId": "normal_th_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1001"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["applications_created"], 1)

        app = JobApplication.objects.get(user=self.user, company="Datadog")
        self.assertEqual(app.status, "Applied")
        self.assertEqual(app.role, "Backend Engineer")

        self.account.refresh_from_db()
        self.assertEqual(self.account.sync_cursor, "1001")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_2_very_long_email_subject(self, mock_client_cls):
        """Test email with subject exceeding 500 characters is preserved and succeeds without error."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        long_prefix = "RE: " * 50
        long_subject = f"Your application was sent to Stripe | Staff Infrastructure Engineer {long_prefix}" + ("X" * 600)
        self.assertGreater(len(long_subject), 700)

        raw_msg = self._make_gmail_message(
            msg_id="long_subj_msg_1",
            thread_id="long_subj_th_1",
            subject=long_subject,
            body="Your application to Stripe for Staff Infrastructure Engineer has been submitted.",
            sender="Stripe Careers <jobs@stripe.com>",
        )

        mock_client.list_messages.return_value = ([{"id": "long_subj_msg_1", "threadId": "long_subj_th_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1002"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")

        proc = ProcessedEmail.objects.get(provider_message_id="long_subj_msg_1")
        self.assertEqual(proc.subject, long_subject)
        self.assertEqual(proc.detected_company, "Stripe")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_3_long_email_identifiers_and_tracking_url(self, mock_client_cls):
        """Test long message IDs, thread IDs, and job URLs (>250 chars) succeed without VARCHAR(200) error."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        long_msg_id = "msg_" + ("a" * 200)
        long_th_id = "th_" + ("b" * 200)
        long_job_url = "https://www.linkedin.com/jobs/view/99999999/?" + ("token=" + "x" * 400)
        self.assertGreater(len(long_job_url), 400)

        raw_msg = self._make_gmail_message(
            msg_id=long_msg_id,
            thread_id=long_th_id,
            subject="Your application was sent to Figma | Lead Distributed Systems Architect",
            body=f"Thank you for applying. Review the posting: {long_job_url}",
            sender="Figma Hiring <hiring@figma.com>",
        )

        mock_client.list_messages.return_value = ([{"id": long_msg_id, "threadId": long_th_id}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1003"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["applications_created"], 1)

        app = JobApplication.objects.get(user=self.user, company="Figma")
        self.assertEqual(app.job_link, long_job_url[:1000])

        proc = ProcessedEmail.objects.get(provider_message_id=long_msg_id[:255])
        self.assertEqual(proc.provider_thread_id, long_th_id[:255])

    @patch("email_integration.services.email_sync.GmailClient")
    def test_4_email_with_attachments(self, mock_client_cls):
        """Test multipart email containing attachment metadata and parts."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        attachment_part = {
            "mimeType": "application/pdf",
            "filename": "Interview_Preparation_Guide_And_Coding_Standards_2026_Final_Candidate_Copy.pdf",
            "body": {
                "attachmentId": "ANGjdJ82...long_id",
                "size": 2048576,
            },
        }

        raw_msg = self._make_gmail_message(
            msg_id="msg_attach_1",
            thread_id="th_attach_1",
            subject="Your application to Uber for Senior Mobile Engineer was submitted",
            body="We have received your application. See attached guide.",
            sender="Uber Recruitment <talent@uber.com>",
            extra_parts=[attachment_part],
        )

        mock_client.list_messages.return_value = ([{"id": "msg_attach_1", "threadId": "th_attach_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1004"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["applications_created"], 1)

        app = JobApplication.objects.get(user=self.user, company="Uber")
        self.assertEqual(app.status, "Applied")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_5_unusual_headers(self, mock_client_cls):
        """Test emails with unusually long From headers, malformed dates, and custom headers."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        long_sender = '"Global Engineering Talent Acquisition & Leadership Recruitment Team - Americas Region" <recruitment-updates-noreply-long-domain-name@subdomain.corporate.global.com>'
        unusual_headers = [
            {"name": "X-Job-Tracking-ID", "value": "12345678901234567890"},
            {"name": "Reply-To", "value": "recruiter-reply@company.com"},
            {"name": "Date", "value": "Invalid-Date-Format-Here"},
        ]

        raw_msg = self._make_gmail_message(
            msg_id="msg_unusual_hdrs_1",
            thread_id="th_unusual_hdrs_1",
            subject="Your application was sent to Atlassian | Principal Cloud Architect",
            body="Thank you for applying to Atlassian.",
            sender=long_sender,
            headers=unusual_headers,
        )

        mock_client.list_messages.return_value = ([{"id": "msg_unusual_hdrs_1", "threadId": "th_unusual_hdrs_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1005"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")

        proc = ProcessedEmail.objects.get(provider_message_id="msg_unusual_hdrs_1")
        self.assertEqual(proc.sender, long_sender[:500])
        self.assertIsNotNone(proc.received_at)

    @patch("email_integration.services.email_sync.GmailClient")
    def test_6_multiple_emails_with_individual_failure_continuation(self, mock_client_cls):
        """Test multiple emails synced together where one failure does not abort other valid emails."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        valid_msg_1 = self._make_gmail_message(
            msg_id="multi_1",
            thread_id="multi_th_1",
            subject="Your application to Spotify for Audio Engineer was submitted",
            body="Thank you for applying to Spotify.",
            sender="Spotify <jobs@spotify.com>",
        )

        broken_msg = {
            "id": "multi_2_broken",
            "threadId": "multi_th_2",
            "snippet": "Corrupted message payload",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Corrupted Message Subject"},
                    {"name": "From", "value": "error@example.com"},
                ]
            },
        }

        valid_msg_3 = self._make_gmail_message(
            msg_id="multi_3",
            thread_id="multi_th_3",
            subject="Your application to Adobe for UX Designer was submitted",
            body="Thank you for applying to Adobe.",
            sender="Adobe <jobs@adobe.com>",
        )

        mock_client.list_messages.return_value = (
            [
                {"id": "multi_1", "threadId": "multi_th_1"},
                {"id": "multi_2_broken", "threadId": "multi_th_2"},
                {"id": "multi_3", "threadId": "multi_th_3"},
            ],
            None,
            3,
        )

        def mock_get(msg_id):
            if msg_id == "multi_1":
                return valid_msg_1
            elif msg_id == "multi_2_broken":
                return broken_msg
            elif msg_id == "multi_3":
                return valid_msg_3
            return {}

        mock_client.get_message.side_effect = mock_get
        mock_client.get_profile.return_value = {"historyId": "1006"}

        original_process = EmailSyncService._process_single_message

        def side_effect_process(email_account, raw_msg, stats):
            if raw_msg.get("id") == "multi_2_broken":
                raise ValueError("Simulated unhandled processing exception on message 2")
            return original_process(email_account=email_account, raw_msg=raw_msg, stats=stats)

        with patch.object(EmailSyncService, "_process_single_message", side_effect=side_effect_process):
            stats = EmailSyncService.sync_account(self.account)

        # Verify sync marked partial and continued processing
        self.assertEqual(stats["status"], "partial")
        self.assertEqual(stats["messages_checked"], 3)
        self.assertEqual(stats["messages_processed"], 2)
        self.assertEqual(stats["failed"], 1)

        # Both valid applications were created
        self.assertTrue(JobApplication.objects.filter(user=self.user, company="Spotify").exists())
        self.assertTrue(JobApplication.objects.filter(user=self.user, company="Adobe").exists())

        # Failed email recorded as failed without stalling
        failed_proc = ProcessedEmail.objects.get(provider_message_id="multi_2_broken")
        self.assertEqual(failed_proc.processing_status, "failed")

        # Checkpoint cursor was preserved
        self.account.refresh_from_db()
        self.assertEqual(self.account.sync_cursor, "1006")
        self.assertEqual(self.account.last_sync_status, "partial")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_7_previously_imported_emails_deduplication(self, mock_client_cls):
        """Test previously imported emails are deduplicated and not re-imported."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        ProcessedEmail.objects.create(
            email_account=self.account,
            provider_message_id="msg_existing_1",
            provider_thread_id="th_existing_1",
            subject="Your application to Oracle was submitted",
            processing_status="processed",
        )

        raw_msg = self._make_gmail_message(
            msg_id="msg_existing_1",
            thread_id="th_existing_1",
            subject="Your application to Oracle was submitted",
            body="Thank you for applying to Oracle.",
        )

        mock_client.list_messages.return_value = ([{"id": "msg_existing_1", "threadId": "th_existing_1"}], None, 1)
        mock_client.get_message.return_value = raw_msg
        mock_client.get_profile.return_value = {"historyId": "1007"}

        stats = EmailSyncService.sync_account(self.account)
        self.assertEqual(stats["status"], "success")
        self.assertEqual(stats["messages_processed"], 0)
        self.assertEqual(stats["applications_created"], 0)
        self.assertEqual(JobApplication.objects.filter(user=self.user, company="Oracle").count(), 0)

    @patch("email_integration.services.email_sync.GmailClient")
    def test_8_transient_token_error_keeps_account_active(self, mock_client_cls):
        """Transient network/TokenError during refresh must not deactivate the Gmail connection."""
        from email_integration.services.token_manager import TokenError

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.list_messages.side_effect = TokenError("Temporary network error")

        result = EmailSyncService.sync_account(self.account)
        self.assertEqual(result["status"], "failed")

        self.account.refresh_from_db()
        self.assertTrue(self.account.is_active)
        self.assertEqual(self.account.last_sync_status, "failed")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_9_truncated_history_sync_holds_cursor_until_all_processed(self, mock_client_cls):
        """History sync must not advance sync_cursor past unprocessed messages beyond max_messages."""
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        self.account.sync_cursor = "2000"
        self.account.save(update_fields=["sync_cursor"])

        history = [
            {
                "messagesAdded": [
                    {"message": {"id": f"hist_msg_{i}", "threadId": f"th_{i}"}}
                    for i in range(3)
                ]
            }
        ]
        mock_client.list_history.return_value = (history, None, "2099")
        mock_client.get_profile.return_value = {"historyId": "2099"}
        mock_client.get_message.side_effect = lambda mid: self._make_gmail_message(
            msg_id=mid,
            thread_id=f"th_{mid}",
            subject="Newsletter weekly digest",
            body="Unsubscribe from these marketing emails",
        )

        # First run capped at max_messages=2 leaves 1 unprocessed message -> cursor must NOT advance
        stats1 = EmailSyncService.sync_account(self.account, max_messages=2)
        self.assertEqual(stats1["messages_processed"], 2)
        self.account.refresh_from_db()
        self.assertEqual(self.account.sync_cursor, "2000")

        # Second run processes the remaining 1 message -> cursor now advances to 2099
        stats2 = EmailSyncService.sync_account(self.account, max_messages=2)
        self.assertEqual(stats2["messages_processed"], 1)
        self.account.refresh_from_db()
        self.assertEqual(self.account.sync_cursor, "2099")

    @patch("email_integration.services.email_sync.GmailClient")
    def test_10_reprocess_does_not_duplicate_pending_review_items(self, mock_client_cls):
        """Reprocessing an email that requires review must not create duplicate pending EmailReviewItems."""
        from email_integration.models import EmailReviewItem

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_client.get_message.side_effect = Exception("offline")

        proc = ProcessedEmail.objects.create(
            email_account=self.account,
            provider_message_id="msg_review_dup",
            subject="Invitation to interview at MysteryCorp",
            snippet="We would like to invite you to an interview.",
            processing_status="failed",
        )

        EmailSyncService.reprocess_processed_email(proc)
        EmailSyncService.reprocess_processed_email(proc)
        self.assertEqual(
            EmailReviewItem.objects.filter(
                user=self.user,
                processed_email=proc,
                resolution_status="pending",
            ).count(),
            1,
        )

    def test_11_dashboard_review_inputs_render_empty_string_for_none(self):
        """Review Queue hidden inputs must render '' instead of literal 'None'."""
        from django.urls import reverse
        from email_integration.models import EmailReviewItem

        proc = ProcessedEmail.objects.create(
            email_account=self.account,
            provider_message_id="msg_none_input",
            subject="Interview invitation",
            processing_status="review_required",
        )
        EmailReviewItem.objects.create(
            user=self.user,
            processed_email=proc,
            review_reason="status_update_without_matching_application",
            extracted_data={"company_name": None, "job_role": None},
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("email_integration:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="company_name" value=""')
        self.assertContains(response, 'name="job_role" value=""')
        self.assertNotContains(response, 'name="company_name" value="None"')

