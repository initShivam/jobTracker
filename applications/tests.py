import datetime
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from applications.models import JobApplication


class MultiUserDataIsolationTest(TestCase):
    def setUp(self):
        self.client_a = Client(
            headers={"x-forwarded-proto": "https"},
            SERVER_NAME="testserver"
        )
        self.client_b = Client(
            headers={"x-forwarded-proto": "https"},
            SERVER_NAME="testserver"
        )

        self.user_a = User.objects.create_user(
            username="alice",
            email="alice@example.com",
            password="AlicePassword123!"
        )
        self.user_b = User.objects.create_user(
            username="bob",
            email="bob@example.com",
            password="BobPassword123!"
        )

        self.app_a = JobApplication.objects.create(
            user=self.user_a,
            company="Acme Corp",
            role="Backend Engineer",
            status="Applied",
            applied_date=datetime.date.today(),
            application_source="LinkedIn"
        )

    def test_unauthenticated_access_redirects_to_login(self):
        client = Client(
            headers={"x-forwarded-proto": "https"},
            SERVER_NAME="testserver"
        )
        response = client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

        response = client.get(reverse("application_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_user_cannot_see_other_user_applications_in_list(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.get(reverse("application_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Acme Corp")
        self.assertNotContains(response, "Backend Engineer")

    def test_user_cannot_view_other_user_application_detail(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.get(
            reverse("application_detail", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 404)

    def test_user_cannot_update_other_user_application(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.post(
            reverse("application_update", kwargs={"pk": self.app_a.pk}),
            data={
                "company": "Hacked Corp",
                "role": "Malicious Role",
                "status": "Applied",
                "applied_date": datetime.date.today(),
                "application_source": "LinkedIn"
            }
        )
        self.assertEqual(response.status_code, 404)
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.company, "Acme Corp")

    def test_user_cannot_delete_other_user_application(self):
        self.client_b.login(username="bob", password="BobPassword123!")
        response = self.client_b.post(
            reverse("application_delete", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(JobApplication.objects.filter(pk=self.app_a.pk).exists())

    def test_user_can_access_own_application(self):
        self.client_a.login(username="alice", password="AlicePassword123!")
        response = self.client_a.get(
            reverse("application_detail", kwargs={"pk": self.app_a.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Acme Corp")
