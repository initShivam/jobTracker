from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Resume


class ResumeBuilderTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="resume-owner", password="test-pass")
        self.other = user_model.objects.create_user(username="other-owner", password="test-pass")
        self.client.force_login(self.user)

    def test_user_can_save_and_edit_structured_resume(self):
        response = self.client.post(reverse("resume_builder_new"), {
            "title": "Backend Engineer",
            "target_role": "Backend Engineer",
            "template": "ats_classic",
            "status": "draft",
            "content": '{"summary":"Python developer","skills":["Python"]}',
        })
        resume = Resume.objects.get(user=self.user)
        self.assertRedirects(response, reverse("resume_builder_edit", args=[resume.pk]))
        self.assertEqual(resume.content["skills"], ["Python"])

    def test_resume_editor_rejects_invalid_json(self):
        response = self.client.post(reverse("resume_builder_new"), {
            "title": "Bad", "template": "ats_classic", "status": "draft", "content": "{invalid",
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Resume.objects.exists())

    def test_resume_cannot_be_viewed_or_deleted_by_another_user(self):
        resume = Resume.objects.create(user=self.other, title="Private")
        self.assertEqual(self.client.get(reverse("resume_builder_edit", args=[resume.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("resume_builder_delete", args=[resume.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("resume_builder_preview", args=[resume.pk])).status_code, 404)

    def test_template_switch_preserves_resume_content(self):
        resume = Resume.objects.create(user=self.user, title="Switchable", content={"skills": ["Python"]})
        response = self.client.post(reverse("resume_builder_edit", args=[resume.pk]), {
            "title": resume.title, "target_role": "Developer", "template": "technical", "status": "draft",
            "resume_data": '{"skills":["Python"]}',
        })
        resume.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(resume.template, "technical")
        self.assertEqual(resume.content, {"skills": ["Python"]})

    def test_dashboard_wizard_and_preview_render(self):
        self.assertEqual(self.client.get(reverse("resume_builder")).status_code, 200)
        self.assertEqual(self.client.get(reverse("resume_builder_new")).status_code, 200)
        resume = Resume.objects.create(user=self.user, title="Preview", content={"personal": {"name": "Candidate"}})
        preview = self.client.get(reverse("resume_builder_preview", args=[resume.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Candidate")

    def test_import_page_accepts_owner_context(self):
        response = self.client.get(reverse("resume_builder_import"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Import a resume")
