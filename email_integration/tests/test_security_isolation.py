from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from email_integration.models import EmailAccount, EmailReviewItem, ProcessedEmail
from email_integration.services.token_manager import encrypt_token


class SecurityIsolationTests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(username="alice", password="passwordAlice123!")
        self.user_b = User.objects.create_user(username="bob", password="passwordBob123!")

        self.account_a = EmailAccount.objects.create(
            user=self.user_a,
            email_address="alice.secret@gmail.com",
            encrypted_refresh_token=encrypt_token("alice-super-secret-token"),
            is_active=True,
        )
        self.account_b = EmailAccount.objects.create(
            user=self.user_b,
            email_address="bob.confidential@gmail.com",
            encrypted_refresh_token=encrypt_token("bob-super-secret-token"),
            is_active=True,
        )

        self.email_b = ProcessedEmail.objects.create(
            email_account=self.account_b,
            provider_message_id="msg_bob_private",
            subject="Bob's Private Job Offer",
            sender="hiring@topcompany.com",
            event_type="OFFER",
        )

        self.review_b = EmailReviewItem.objects.create(
            user=self.user_b,
            processed_email=self.email_b,
            review_reason="ambiguous_application_match",
            extracted_data={"company_name": "BobSecretCorp"},
        )

    def test_user_a_cannot_see_user_b_account_or_emails(self):
        self.client.login(username="alice", password="passwordAlice123!")
        response = self.client.get(reverse("email_integration:dashboard"))
        self.assertEqual(response.status_code, 200)

        content = response.content.decode("utf-8")
        # Alice should see her own email address
        self.assertIn("alice.secret@gmail.com", content)
        # Alice MUST NOT see Bob's account or emails
        self.assertNotIn("bob.confidential@gmail.com", content)
        self.assertNotIn("Bob's Private Job Offer", content)
        # Raw tokens must NEVER appear in HTML
        self.assertNotIn("alice-super-secret-token", content)
        self.assertNotIn("bob-super-secret-token", content)

    def test_user_a_cannot_dismiss_or_action_user_b_review_item(self):
        self.client.login(username="alice", password="passwordAlice123!")
        # Attempting to post to Bob's review item should 404
        response = self.client.post(
            reverse("email_integration:review_action", kwargs={"pk": self.review_b.pk}),
            data={"action": "dismiss"},
        )
        self.assertEqual(response.status_code, 404)
        self.review_b.refresh_from_db()
        self.assertEqual(self.review_b.resolution_status, "pending")

    def test_sync_now_requires_authenticated_owner(self):
        # Unauthenticated request redirects to login
        self.client.logout()
        response = self.client.post(reverse("email_integration:sync_now"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)
