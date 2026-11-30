"""Tests for Company Technology Intelligence — dictionary, normalization, confidence, adapters, pipeline, and API."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, Client
from django.urls import reverse

from applications.models import (
    Company,
    CompanyTechnology,
    JobPosting,
    ResearchRun,
    Technology,
    TechnologyEvidence,
)
from applications.services.company_intelligence.adapters.job_description import JobDescriptionAdapter
from applications.services.company_intelligence.base import EvidenceRecord
from applications.services.company_intelligence.confidence import calculate_technology_confidence
from applications.services.company_intelligence.deduplicate import aggregate_and_deduplicate
from applications.services.company_intelligence.normalize import (
    extract_technologies_from_text,
    normalize_domain,
    normalize_technology_name,
)
from applications.services.company_intelligence.pipeline import (
    get_or_create_company_from_job,
    is_company_stale,
    research_company,
)
from applications.services.company_intelligence.tech_dictionary import lookup_technology


class TechDictionaryAndNormalizeTests(TestCase):
    def test_lookup_canonical_and_aliases(self):
        py_entry = lookup_technology("py")
        self.assertIsNotNone(py_entry)
        self.assertEqual(py_entry.name, "Python")
        self.assertEqual(py_entry.category, "language")

        k8s_entry = lookup_technology("k8s")
        self.assertIsNotNone(k8s_entry)
        self.assertEqual(k8s_entry.name, "Kubernetes")
        self.assertEqual(k8s_entry.category, "devops")

        go_entry = lookup_technology("golang")
        self.assertIsNotNone(go_entry)
        self.assertEqual(go_entry.name, "Go")

        self.assertIsNone(lookup_technology("nonexistent_random_tech_xyz"))

    def test_normalize_domain(self):
        self.assertEqual(normalize_domain("https://www.example.com/careers"), "example.com")
        self.assertEqual(normalize_domain("http://sub.domain.org:8080/path"), "sub.domain.org")
        self.assertEqual(normalize_domain("stripe.com"), "stripe.com")

    def test_normalize_technology_name(self):
        canon, cat = normalize_technology_name("fastapi")
        self.assertEqual(canon, "FastAPI")
        self.assertEqual(cat, "backend")

        canon, cat = normalize_technology_name("my_custom_tool")
        self.assertEqual(canon, "My_Custom_Tool")
        self.assertEqual(cat, "other")

    def test_extract_technologies_from_text(self):
        text = "Our payments platform uses Go services, Kafka for event streaming, and PostgreSQL for transactional storage."
        extracted = extract_technologies_from_text(text)
        names = {item[0] for item in extracted}
        self.assertIn("Go", names)
        self.assertIn("Apache Kafka", names)
        self.assertIn("PostgreSQL", names)


class ConfidenceScoringTests(TestCase):
    def test_base_confidence_by_label(self):
        ev_stated = [
            EvidenceRecord(
                source_url="https://blog.example.com/arch",
                evidence_text="We use Go",
                source_type="engineering_blog",
                evidence_label="officially_stated",
                raw_technology_name="Go",
            )
        ]
        score, label, status = calculate_technology_confidence(ev_stated)
        self.assertGreaterEqual(score, Decimal("0.80"))
        self.assertEqual(label, "officially_stated")
        self.assertEqual(status, "active")

    def test_corroboration_boost(self):
        ev_single = [
            EvidenceRecord(
                source_url="https://github.com/example/repo",
                evidence_text="Repo in Python",
                source_type="github_api",
                evidence_label="repository_derived",
                raw_technology_name="Python",
            )
        ]
        score_single, _, _ = calculate_technology_confidence(ev_single)

        ev_multiple = ev_single + [
            EvidenceRecord(
                source_url="https://example.com/careers/1",
                evidence_text="Python required",
                source_type="job_description",
                evidence_label="job_derived",
                raw_technology_name="Python",
            )
        ]
        score_multi, _, _ = calculate_technology_confidence(ev_multiple)
        self.assertGreater(score_multi, score_single)


class DeduplicationAndAggregationTests(TestCase):
    def test_deduplicate_merges_records(self):
        records = [
            EvidenceRecord(
                source_url="https://example.com/job1",
                evidence_text="Needs Docker",
                source_type="job_description",
                evidence_label="job_derived",
                raw_technology_name="docker",
            ),
            EvidenceRecord(
                source_url="https://example.com/job1",  # duplicate url + text
                evidence_text="Needs Docker",
                source_type="job_description",
                evidence_label="job_derived",
                raw_technology_name="docker",
            ),
            EvidenceRecord(
                source_url="https://github.com/org/infra",
                evidence_text="Dockerfile present",
                source_type="github_api",
                evidence_label="repository_derived",
                raw_technology_name="Docker",
            ),
        ]
        aggregated = aggregate_and_deduplicate(records)
        self.assertEqual(len(aggregated), 1)
        self.assertEqual(aggregated[0].technology_name, "Docker")
        self.assertEqual(aggregated[0].category, "devops")
        self.assertEqual(len(aggregated[0].evidence_list), 2)


class PipelineAndAdapterTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name="Acme Corp",
            domain="acme.com",
            website="https://acme.com",
        )

    def test_job_description_adapter(self):
        JobPosting.objects.create(
            company_name="Acme Corp",
            title="Senior Backend Engineer",
            description="We build our core services in Go, Kafka, and PostgreSQL. Experience with Docker and AWS is a plus.",
            canonical_url="https://acme.com/jobs/101",
            original_url="https://acme.com/jobs/101",
            source_name="Company Site",
            description_fingerprint="fp101",
            is_active=True,
        )
        adapter = JobDescriptionAdapter()
        evidence = adapter.collect(self.company)
        tech_names = {e.canonical_technology_name for e in evidence}
        self.assertIn("Go", tech_names)
        self.assertIn("Apache Kafka", tech_names)
        self.assertIn("PostgreSQL", tech_names)
        self.assertIn("Docker", tech_names)
        self.assertIn("AWS", tech_names)

    def test_pipeline_research_company(self):
        JobPosting.objects.create(
            company_name="Acme Corp",
            title="Frontend Specialist",
            description="Proficient in TypeScript, React, and Tailwind CSS.",
            canonical_url="https://acme.com/jobs/202",
            original_url="https://acme.com/jobs/202",
            source_name="Company Site",
            description_fingerprint="fp202",
            is_active=True,
        )

        result = research_company(self.company, adapters=[JobDescriptionAdapter()])
        self.assertEqual(result["status"], "succeeded")
        self.assertGreater(result["technologies_found"], 0)

        self.company.refresh_from_db()
        self.assertIsNotNone(self.company.last_researched_at)
        self.assertFalse(is_company_stale(self.company))

        # Check models created
        comp_techs = CompanyTechnology.objects.filter(company=self.company)
        self.assertGreater(comp_techs.count(), 0)
        self.assertTrue(TechnologyEvidence.objects.filter(company_technology__company=self.company).exists())
        self.assertTrue(ResearchRun.objects.filter(company=self.company, status="succeeded").exists())

    def test_get_or_create_company_from_job(self):
        posting = JobPosting.objects.create(
            company_name="Stripe Inc",
            title="Staff Engineer",
            description="Build Stripe infrastructure in Ruby and Go.",
            canonical_url="https://stripe.com/jobs/303",
            original_url="https://stripe.com/jobs/303",
            source_name="Stripe Careers",
            description_fingerprint="fp303",
            is_active=True,
        )
        company = get_or_create_company_from_job(posting)
        self.assertEqual(company.domain, "stripe.com")
        self.assertEqual(company.name, "Stripe Inc")


class CompanyViewsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="testuser", password="password123")
        self.client = Client()
        self.client.login(username="testuser", password="password123")
        self.company = Company.objects.create(
            name="Globex Corp",
            domain="globex.com",
            website="https://globex.com",
        )

    def test_company_list_view(self):
        response = self.client.get(reverse("company_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Globex Corp")

    def test_company_list_city_filter(self):
        Company.objects.create(
            name="Zeta Technologies",
            domain="zetatech.in",
            country="India",
            headquarters="Bengaluru, Karnataka",
            industry="Information Technology",
        )
        Company.objects.create(
            name="Tata Motors",
            domain="tatamotors.com",
            country="India",
            headquarters="Mumbai, Maharashtra",
            industry="Automotive",
        )

        # Filter by Bengaluru
        res_blr = self.client.get(reverse("company_list"), {"city": "Bengaluru"})
        self.assertEqual(res_blr.status_code, 200)
        self.assertContains(res_blr, "Zeta Technologies")
        self.assertNotContains(res_blr, "Tata Motors")

        # Filter by alias "Bangalore" -> should match "Bengaluru"
        res_alias = self.client.get(reverse("company_list"), {"city": "Bangalore"})
        self.assertEqual(res_alias.status_code, 200)
        self.assertContains(res_alias, "Zeta Technologies")
        self.assertNotContains(res_alias, "Tata Motors")

        # Filter by city + industry
        res_both = self.client.get(reverse("company_list"), {"city": "Bengaluru", "industry": "Information Technology"})
        self.assertEqual(res_both.status_code, 200)
        self.assertContains(res_both, "Zeta Technologies")

        # Filter by city + mismatching industry
        res_mismatch = self.client.get(reverse("company_list"), {"city": "Bengaluru", "industry": "Automotive"})
        self.assertEqual(res_mismatch.status_code, 200)
        self.assertNotContains(res_mismatch, "Zeta Technologies")

    def test_api_company_list_city_filter(self):
        Company.objects.create(
            name="Wipro",
            domain="wipro.com",
            country="India",
            headquarters="Bengaluru, Karnataka",
            industry="Information Technology",
        )
        response = self.client.get(reverse("api_companies"), {"city": "Bengaluru"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        names = [c["name"] for c in data["results"]]
        self.assertIn("Wipro", names)

    def test_company_detail_view(self):
        response = self.client.get(reverse("company_detail", kwargs={"pk": self.company.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Globex Corp")

    def test_api_company_refresh(self):
        response = self.client.post(reverse("api_company_refresh", kwargs={"pk": self.company.pk}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("technologies_found", data)
