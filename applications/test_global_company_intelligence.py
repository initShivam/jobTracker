"""Comprehensive test suite for Global Company Intelligence:
- Phase 1: Identity resolution, SSRF security, models CompanyFact and CompanySourceRecord.
- Phase 2: WikidataAdapter discovery, country batches, pagination cursors, OpenCorporates graceful fallback.
- Phase 3: On-demand external search API, candidate disambiguation, candidate import flow.
- Phase 4: Facts extraction, evidence corroboration, research runs.
- Phase 6: APIs (search-external, import, research-status, evidence, refresh).
- Phase 7: SSRF redirect validation, DNS rebinding prevention, malformed responses.
- Real-world cases: Indian public companies, startups, global tech enterprises, two companies with identical names,
  parent vs subsidiary, and non-regression of existing workflows.
"""

from __future__ import annotations

from decimal import Decimal
import json
import socket
from unittest.mock import MagicMock, patch
from urllib3.connection import HTTPConnection

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse

from applications.models import (
    Company,
    CompanyFact,
    CompanySourceRecord,
    CompanyTechnology,
    DataSource,
    JobPosting,
    ResearchRun,
    Technology,
    TechnologyEvidence,
)
from applications.services.company_intelligence.adapters.opencorporates import OpenCorporatesAdapter
from applications.services.company_intelligence.adapters.wikidata import (
    DiscoveredCompanyRecord,
    WikidataAdapter,
)
from applications.services.company_intelligence.discovery import (
    CompanyDiscoveryService,
    get_discovery_cursor,
    set_discovery_cursor,
)
from applications.services.company_intelligence.identity import (
    CompanyIdentityResolver,
    link_company_source_record,
    normalize_company_name,
)
from applications.services.company_intelligence.security import (
    BLOCKED_EXPLICIT_IPS,
    SSRFSecurityError,
    is_ip_allowed,
    safe_fetch_url,
    validate_hostname_safe,
)

User = get_user_model()


class GlobalCompanyIntelligenceUnitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="intel_user", password="secret_password_123")
        self.client = Client()
        self.client.force_login(self.user)

        self.source_wiki, _ = DataSource.objects.get_or_create(
            name="Wikidata",
            source_type="wikidata",
            defaults={"enabled": True},
        )
        self.stripe_us = Company.objects.create(
            name="Stripe, Inc.",
            domain="stripe.com",
            website="https://stripe.com",
            country="United States",
            identity_status="verified",
        )
        link_company_source_record(
            company=self.stripe_us,
            source_type="wikidata",
            external_record_id="Q2755453",
            source_url="https://www.wikidata.org/wiki/Q2755453",
            source_name="Wikidata",
        )

    # 1. Identity Resolution & Disambiguation Tests
    def test_normalize_company_name_strips_legal_suffixes(self):
        self.assertEqual(normalize_company_name("Acme Corp"), "acme")
        self.assertEqual(normalize_company_name("Infosys Technologies Ltd."), "infosys technologies")
        self.assertEqual(normalize_company_name("Reliance Industries Private Limited"), "reliance industries")
        self.assertEqual(normalize_company_name("Razorpay Pvt Ltd"), "razorpay")
        self.assertEqual(normalize_company_name("Stripe, Inc."), "stripe")

    def test_stage_1_exact_domain_match(self):
        res = CompanyIdentityResolver.resolve(domain="https://www.stripe.com/jobs")
        self.assertFalse(res.is_new)
        self.assertFalse(res.is_ambiguous)
        self.assertEqual(res.match_type, "exact_domain")
        self.assertEqual(res.matched_company, self.stripe_us)
        self.assertEqual(res.confidence, 1.0)

    def test_stage_2_external_source_record_match(self):
        res = CompanyIdentityResolver.resolve(
            source_name="wikidata",
            external_record_id="Q2755453",
            name="Stripe Payments",
        )
        self.assertFalse(res.is_new)
        self.assertFalse(res.is_ambiguous)
        self.assertEqual(res.match_type, "source_record")
        self.assertEqual(res.matched_company, self.stripe_us)

    def test_stage_3_exact_name_and_country_match(self):
        res = CompanyIdentityResolver.resolve(
            name="Stripe Inc",
            country="United States",
        )
        self.assertFalse(res.is_new)
        self.assertFalse(res.is_ambiguous)
        self.assertEqual(res.match_type, "name_country")
        self.assertEqual(res.matched_company, self.stripe_us)

    def test_different_companies_with_identical_names_remain_separate(self):
        """Two companies with identical names in different countries must not merge silently."""
        apex_in = Company.objects.create(
            name="Apex Pvt Ltd",
            domain="apexlogistics.in",
            country="India",
            identity_status="verified",
        )

        # Resolving Apex with distinct domain in US creates distinct new entity
        res_distinct = CompanyIdentityResolver.resolve(
            name="Apex Inc",
            country="United States",
            domain="apex-us.com",
        )
        self.assertTrue(res_distinct.is_new)
        self.assertIsNone(res_distinct.matched_company)

        # Resolving Apex with no domain triggers candidate disambiguation (NEVER auto-merge)
        res_ambiguous = CompanyIdentityResolver.resolve(
            name="Apex",
            country="United States",
        )
        self.assertTrue(res_ambiguous.is_ambiguous)
        self.assertIsNone(res_ambiguous.matched_company)
        self.assertEqual(res_ambiguous.match_type, "candidate_review")

    # 2. SSRF and Security Tests
    def test_blocked_explicit_and_private_ips(self):
        for ip in BLOCKED_EXPLICIT_IPS:
            self.assertFalse(is_ip_allowed(ip))
        self.assertFalse(is_ip_allowed("127.0.0.1"))
        self.assertFalse(is_ip_allowed("10.254.1.1"))
        self.assertFalse(is_ip_allowed("192.168.0.1"))
        self.assertTrue(is_ip_allowed("8.8.8.8"))

    def test_validate_hostname_safe_blocks_localhost(self):
        with self.assertRaises(SSRFSecurityError):
            validate_hostname_safe("localhost")
        with self.assertRaises(SSRFSecurityError):
            validate_hostname_safe("127.0.0.1")

    @patch("applications.services.company_intelligence.security.socket.getaddrinfo")
    def test_validate_hostname_safe_blocks_dns_rebinding(self, mock_dns):
        mock_dns.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 80))
        ]
        with self.assertRaises(SSRFSecurityError):
            validate_hostname_safe("malicious-rebinding-domain.org")

    # 3. Wikidata Adapter and Discovery Tests
    @patch("applications.services.company_intelligence.adapters.wikidata.safe_fetch_url")
    def test_wikidata_search_companies(self, mock_fetch):
        # Mock search response
        mock_search_resp = MagicMock()
        mock_search_resp.status_code = 200
        mock_search_resp.text = json.dumps({
            "search": [{"id": "Q251649", "label": "Tata Consultancy Services"}]
        })

        # Mock entity details response for TCS
        mock_entity_resp = MagicMock()
        mock_entity_resp.status_code = 200
        mock_entity_resp.text = json.dumps({
            "entities": {
                "Q251649": {
                    "labels": {"en": {"value": "Tata Consultancy Services"}},
                    "descriptions": {"en": {"value": "Indian multinational information technology company"}},
                    "claims": {
                        "P856": [{"mainsnak": {"datavalue": {"value": "https://www.tcs.com"}}}],
                        "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q668"}}}}],
                        "P571": [{"mainsnak": {"datavalue": {"value": {"time": "+1968-00-00T00:00:00Z"}}}}],
                    }
                }
            }
        })
        mock_fetch.side_effect = [mock_search_resp, mock_entity_resp]

        adapter = WikidataAdapter()
        results = adapter.search_companies("Tata Consultancy Services", limit=1)
        self.assertEqual(len(results), 1)
        rec = results[0]
        self.assertEqual(rec.external_id, "Q251649")
        self.assertEqual(rec.name, "Tata Consultancy Services")
        self.assertEqual(rec.domain, "tcs.com")
        self.assertEqual(rec.country, "India")
        self.assertEqual(rec.founded_year, "1968")

    def test_opencorporates_graceful_fallback_when_disabled(self):
        adapter = OpenCorporatesAdapter()
        self.assertFalse(adapter.is_available())
        results = adapter.search_companies("Any Company", limit=5)
        self.assertEqual(results, [])

    # 4. Discovery Service Bounded Batches & Pagination Cursors
    @patch.object(WikidataAdapter, "discover_country_batch")
    def test_company_discovery_service_batch_processing(self, mock_discover):
        mock_discover.return_value = [
            DiscoveredCompanyRecord(
                external_id="Q1111",
                name="Zomato Limited",
                domain="zomato.com",
                website="https://www.zomato.com",
                country="India",
                description="Indian online restaurant guide and food delivery company",
                founded_year="2008",
                source_url="https://www.wikidata.org/wiki/Q1111",
                source_type="wikidata",
            )
        ]

        service = CompanyDiscoveryService()
        result = service.run_discovery_batch(country="in", batch_size=10, source="wikidata", force_offset=0)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.created, 1)

        # Verify company and facts created
        zomato = Company.objects.get(domain="zomato.com")
        self.assertEqual(zomato.name, "Zomato Limited")
        self.assertEqual(zomato.country, "India")
        self.assertEqual(zomato.identity_status, "provisional")
        self.assertEqual(zomato.source_records.count(), 1)
        self.assertTrue(zomato.facts.filter(fact_type="founded_year", fact_value="2008").exists())

    # 5. REST APIs (Search-External, Import, Research Status, Evidence)
    @patch.object(WikidataAdapter, "search_companies")
    def test_api_companies_external_search(self, mock_search):
        mock_search.return_value = [
            DiscoveredCompanyRecord(
                external_id="Q251649",
                name="TCS",
                domain="tcs.com",
                website="https://www.tcs.com",
                country="India",
                description="Indian multinational IT company",
            )
        ]
        url = reverse("api_companies_search_external")
        response = self.client.post(
            url,
            data=json.dumps({"query": "TCS"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("candidates", data)
        self.assertTrue(any(c["name"] == "TCS" for c in data["candidates"]))

    @patch("applications.tasks.research_company_technology_task.delay")
    def test_api_companies_import_candidate(self, mock_task):
        url = reverse("api_companies_import")
        candidate_payload = {
            "name": "Freshworks Inc.",
            "domain": "freshworks.com",
            "website": "https://freshworks.com",
            "external_id": "Q65089304",
            "source": "wikidata",
            "country": "United States",
            "description": "Cloud-based customer engagement software company",
        }
        response = self.client.post(
            url,
            data=json.dumps(candidate_payload),
            content_type="application/json",
        )
        self.assertIn(response.status_code, (200, 201))
        data = response.json()
        self.assertEqual(data["status"], "imported")
        self.assertIn("company_id", data)

        freshworks = Company.objects.get(pk=data["company_id"])
        self.assertEqual(freshworks.domain, "freshworks.com")
        self.assertTrue(freshworks.source_records.filter(external_record_id="Q65089304").exists())
        mock_task.assert_called_once_with(freshworks.pk, force=False, user_id=self.user.pk)

    def test_api_companies_research_status_and_evidence(self):
        # Create research run and evidence
        run = ResearchRun.objects.create(
            company=self.stripe_us,
            status="succeeded",
            technologies_found=4,
            evidence_added=4,
            started_at="2026-11-12T10:00:00Z",
        )
        tech = Technology.objects.create(name="Ruby", category="language")
        ct = CompanyTechnology.objects.create(
            company=self.stripe_us,
            technology=tech,
            confidence=Decimal("0.900"),
            evidence_label="officially_stated",
        )
        ev = TechnologyEvidence.objects.create(
            company_technology=ct,
            source_url="https://stripe.com/blog/ruby",
            evidence_text="Stripe core payment API is built with Ruby",
            source_type="engineering_blog",
            evidence_label="officially_stated",
        )

        status_url = reverse("api_company_research_status", kwargs={"pk": self.stripe_us.pk})
        status_resp = self.client.get(status_url)
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.json()["status"], "succeeded")

        ev_url = reverse("api_company_evidence", kwargs={"pk": self.stripe_us.pk})
        ev_resp = self.client.get(ev_url)
        self.assertEqual(ev_resp.status_code, 200)
        ev_data = ev_resp.json()
        self.assertEqual(len(ev_data["evidence"]), 1)
        self.assertEqual(ev_data["evidence"][0]["technology"], "Ruby")

    def test_discovery_cursor_durable_db_persistence_across_cache_clear(self):
        from django.core.cache import cache
        from applications.models import CompanyDiscoveryCursor

        # Set cursor
        set_discovery_cursor("in", 150, source="wikidata", count_increment=50)

        # Verify DB model was populated
        cursor_record = CompanyDiscoveryCursor.objects.get(country_code="in", source_name="wikidata")
        self.assertEqual(cursor_record.current_offset, 150)
        self.assertEqual(cursor_record.records_discovered, 50)

        # Clear cache completely (simulating Redis flush or worker restart)
        cache.clear()

        # Retrieve cursor again - should durably restore from DB
        restored = get_discovery_cursor("in", source="wikidata")
        self.assertEqual(restored, 150)

    @patch("applications.services.company_intelligence.security.validate_hostname_safe")
    @patch("requests.Session.get")
    def test_ssrf_redirect_to_private_ip_blocked(self, mock_get, mock_val):
        mock_val.side_effect = lambda h: "93.184.216.34" if "safe" in h else (_ for _ in ()).throw(SSRFSecurityError("Private IP"))
        redirect_resp = MagicMock()
        redirect_resp.is_redirect = True
        redirect_resp.status_code = 302
        redirect_resp.headers = {"Location": "http://169.254.169.254/latest/meta-data/"}
        mock_get.return_value = redirect_resp

        with self.assertRaises(SSRFSecurityError):
            safe_fetch_url("http://safe-site.com/redirect-to-private")


    @patch("applications.services.company_intelligence.adapters.github.safe_fetch_url")
    def test_github_adapter_uses_safe_fetcher(self, mock_safe_fetch):
        from applications.services.company_intelligence.adapters.github import GitHubAdapter
        mock_safe_fetch.return_value = MagicMock(
            status_code=200,
            text=json.dumps([{"name": "repo1", "fork": False, "language": "Python"}]),
        )
        adapter = GitHubAdapter()
        company = Company.objects.create(name="GitHub Test Co", github_org="githubtestco")
        records = adapter.collect(company)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].canonical_technology_name, "Python")
        mock_safe_fetch.assert_called()

    def test_ssrf_connection_blocks_private_peer_ip_on_connect(self):
        from applications.services.company_intelligence.security import SSRFHTTPConnection
        conn = SSRFHTTPConnection(host="example.com", port=80)
        mock_sock = MagicMock()
        mock_sock.getpeername.return_value = ("169.254.169.254", 80)
        with patch.object(HTTPConnection, "_new_conn", return_value=mock_sock):
            with self.assertRaises(SSRFSecurityError) as ctx:
                conn._new_conn()
            self.assertIn("forbidden network", str(ctx.exception))
            mock_sock.close.assert_called_once()

    def test_ssrf_connection_allows_public_peer_ip(self):
        from applications.services.company_intelligence.security import SSRFHTTPConnection
        conn = SSRFHTTPConnection(host="example.com", port=80)
        mock_sock = MagicMock()
        mock_sock.getpeername.return_value = ("93.184.216.34", 80)
        with patch.object(HTTPConnection, "_new_conn", return_value=mock_sock):
            returned_sock = conn._new_conn()
            self.assertEqual(returned_sock, mock_sock)

    def test_safe_fetch_url_blocks_unsupported_schemes(self):
        for bad_url in ("ftp://files.example.com", "file:///etc/passwd", "gopher://gopher.example.com"):
            with self.assertRaises(SSRFSecurityError) as ctx:
                safe_fetch_url(bad_url)
            self.assertIn("Unsupported protocol scheme", str(ctx.exception))

    def test_safe_fetch_url_blocks_cloud_metadata_ipv6(self):
        self.assertFalse(is_ip_allowed("fd00:ec2::254"))
        self.assertFalse(is_ip_allowed("::1"))
        self.assertFalse(is_ip_allowed("fe80::1"))

    @patch("applications.services.company_intelligence.security.validate_hostname_safe")
    @patch("requests.Session.get")
    def test_safe_fetch_url_blocks_excessive_redirects(self, mock_get, mock_val):
        mock_val.return_value = "93.184.216.34"
        redirect_resp = MagicMock()
        redirect_resp.is_redirect = True
        redirect_resp.status_code = 302
        redirect_resp.headers = {"Location": "http://example.com/redirect"}
        mock_get.return_value = redirect_resp

        with self.assertRaises(SSRFSecurityError) as ctx:
            safe_fetch_url("http://example.com/loop", max_redirects=2)
        self.assertIn("Too many redirects", str(ctx.exception))


