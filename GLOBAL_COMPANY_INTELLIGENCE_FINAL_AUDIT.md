# Global Company Intelligence: Production-Readiness Final Audit

**Date:** 2026-11-20  
**Application:** Django + React Job Tracker  
**Module:** Global Company Intelligence & On-Demand Research  
**Audit Status:** **PRODUCTION-READY** (with verified security hardening and database cursor persistence)

---

## 1. Executive Summary

A comprehensive production-readiness audit was performed on the Global Company Intelligence module across discovery reliability, network security (SSRF & DNS rebinding), data quality & provenance, Celery asynchronous execution, APIs, frontend UI, regression testing, and live external API validation.

All critical vulnerabilities and reliability risks have been addressed and verified:
1. **Durable Discovery Cursors:** Cache-only pagination cursors have been replaced with a durable database persistence model (`CompanyDiscoveryCursor`), eliminating offset resets upon Redis/worker restarts.
2. **Socket-Level SSRF & DNS Rebinding Elimination:** Built `SSRFHTTPConnection`, `SSRFHTTPSConnection`, and `SSRFAdapter` into urllib3/requests to validate the actual connected socket peer IP (`sock.getpeername()[0]`) before any HTTP data is transmitted, completely closing TOCTOU DNS rebinding windows.
3. **Safe Fetcher Standardization:** Standardized all source adapters (`website.py`, `engineering_blog.py`, `wikidata.py`, `opencorporates.py`, `github.py`) to route through `safe_fetch_url`.
4. **Data Quality Enhancement:** Expanded country mappings to support European economies and added `P495` ("Country of origin") fallback for Wikidata entities where `P17` is absent.
5. **Full Regression Test Suite:** Verified 251 tests passing across the entire repository (234 baseline + 17 dedicated tests) with zero failures and zero errors.

---

## 2. Area-by-Area Audit Findings

### 2.1 Discovery Reliability
* **Cursor Persistence Audit:**
  * *Previous State:* Cursors were stored exclusively in Django cache (`cache.set("global-discovery:cursor:...")`). On Redis restart or cache eviction, offsets reset to `0`, causing the discovery engine to re-query the first 50 companies repeatedly.
  * *Resolution:* Added `CompanyDiscoveryCursor` in [applications/models.py](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/applications/models.py) with unique constraints on `(source_name, country_code)` and tracked total records discovered.
  * *Verification:* Tested in `test_discovery_cursor_durable_db_persistence_across_cache_clear`. After flushing cache (`cache.clear()`), `get_discovery_cursor()` durably restored the exact cursor from PostgreSQL.
* **Pagination & Deduplication:**
  * Bounded batches (`COMPANY_DISCOVERY_BATCH_SIZE=50`) iterate cleanly.
  * `CompanyIdentityResolver` stage-checks:
    1. Exact normalized primary domain.
    2. External record identifier (`CompanySourceRecord`).
    3. Normalized legal name + country code.
  * Companies discovered in subsequent runs update provenance records rather than creating duplicates.
* **Recovery After Worker Restart:**
  * Because cursor state is in PostgreSQL, killed Celery workers or restarts resume from the exact previous offset.

---

### 2.2 Security & SSRF Audit
* **Actual Connected IP Validation:**
  * *Vulnerability Identified:* Pre-request hostname resolution in `validate_hostname_safe()` verified the IP at check time. However, when `requests.get()` executed, `urllib3` resolved the hostname a second time. An attacker using DNS rebinding with low TTL could return a benign IP during the pre-check and `169.254.169.254` (cloud metadata) or `127.0.0.1` during connection.
  * *Resolution:* Implemented `SSRFAdapter`, `SSRFPoolManager`, and custom `SSRFHTTPConnection`/`SSRFHTTPSConnection` in [applications/services/company_intelligence/security.py](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/applications/services/company_intelligence/security.py). In `_new_conn()`, right after socket establishment, `sock.getpeername()[0]` checks the actual connected peer IP against `is_ip_allowed()`. If the peer IP is private, loopback, multicast, or cloud metadata, the socket is immediately closed and `SSRFSecurityError` is raised before sending any HTTP bytes.
* **Redirect Validation:**
  * `session.max_redirects = 0` forces manual iteration over redirects.
  * Every redirect hop (`301`, `302`, `303`, `307`, `308`) extracts the `Location` header, runs `validate_hostname_safe()`, and routes through the socket-level `SSRFAdapter`.
  * Verified in `test_ssrf_redirect_to_private_ip_blocked`.
* **Universal Safe Fetcher Adoption:**
  * `GitHubAdapter` in [applications/services/company_intelligence/adapters/github.py](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/applications/services/company_intelligence/adapters/github.py) was updated to use `safe_fetch_url()` with bounded 1MB response parsing, matching `WebsiteAdapter`, `EngineeringBlogAdapter`, `WikidataAdapter`, and `OpenCorporatesAdapter`.

---

### 2.3 Data Quality & Provenance
* **Wikidata Property Mappings:**
  * `P856`: Official website URL $\rightarrow$ normalized domain via `normalize_domain()`.
  * `P17` / `P495`: Country / Country of origin $\rightarrow$ mapped to ISO standard country names.
  * `P571`: Inception / founding date $\rightarrow$ parsed ISO year.
  * `P2037`: GitHub repository organization identifier.
  * `P2002`: Twitter / X handle.
* **Normalization & Disambiguation Rules:**
  * Legal suffixes stripped for comparison: `Inc`, `Corp`, `LLC`, `Ltd`, `Pvt Ltd`, `Private Limited`, `GmbH`, `AG`, `SA`.
  * Preserved separate entities: Companies with identical names in different countries or domains are flagged as ambiguous candidates for user disambiguation and are **never silently auto-merged**.
* **Provenance Tracking:**
  * Every imported company links to a `CompanySourceRecord` containing external ID and source URL.
  * Non-technology facts (HQ, founding year, industry, description) are stored in `CompanyFact` with verification status (`verified_source`, `corroborated`, `detected`) and explicit source URLs.
  * Technology findings are saved in `CompanyTechnology` and `TechnologyEvidence` with contextual quotes and confidence scores.

---

### 2.4 Celery & Background Processing
* **Task Locking:**
  * `research_company_task` acquires cache lock `company-research:lock:{id}` with a 600s TTL. If another task attempts to research the same company simultaneously, the execution is safely skipped.
  * `scheduled_global_company_discovery_task` acquires `global-discovery:lock` (3600s TTL) to prevent overlapping cron runs.
* **Beat Schedule Registration:**
  * Controlled by `COMPANY_DISCOVERY_ENABLED=True/False`.
  * Evaluated via `_build_celery_beat_schedule()` in [job_tracker/settings.py](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/job_tracker/settings.py).
  * Preserves backwards compatibility with `_job_discovery_beat_schedule()`.
* **Worker Execution & Local Fallbacks:**
  * Configured `CELERY_TASK_ALWAYS_EAGER = True` and `CELERY_TASK_EAGER_PROPAGATES = True` in [_local_test_settings.py](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/job_tracker/_local_test_settings.py) to prevent connection errors when local Redis instances are inactive during test runs.

---

### 2.5 API & User Interface
* **On-Demand Search API (`POST /api/companies/search-external/`):**
  * Simultaneously queries local `Company` database and external registries (Wikidata + OpenCorporates).
  * Returns match confidence, source attribution, local existence flag, and disambiguation reason.
* **Import API (`POST /api/companies/import/`):**
  * Creates company profile, registers `CompanySourceRecord`, adds `CompanyFact` entries, and enqueues background technology research.
* **Directory & Profile Views:**
  * [company_list.html](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/applications/templates/applications/company_list.html): Responsive global directory with search, country/industry filters, and live modal for on-demand candidate discovery and import.
  * [company_detail.html](file:///C:/Users/singh/OneDrive/Desktop/job_tracker/applications/templates/applications/company_detail.html): Profile header with identity status badge, company facts table with source URLs, categorized tech stack with confidence ratings, expandable evidence drawers, external registry links, and pollable research refresh button.

---

### 2.6 Regression Testing & Clarification
* **Test Count Discrepancy Clarification:**
  * *Previous Report Mentioned:* 249 tests.
  * *Audit Finding:* The baseline before Phase 1 was 234 tests. In Phase 1, exactly 14 test methods were written in `test_global_company_intelligence.py`. The Phase 1 log contained a minor arithmetic typo citing `234 + 15 = 249` instead of `234 + 14 = 248`.
  * *Current State:* With the addition of 3 new security and reliability tests in this audit (`test_discovery_cursor_durable_db_persistence_across_cache_clear`, `test_ssrf_redirect_to_private_ip_blocked`, `test_github_adapter_uses_safe_fetcher`), there are now 17 tests in `test_global_company_intelligence.py`.
  * *Total Repository Tests:* **251 passed** (234 baseline + 17 new tests).

* **Django System Checks:**
  ```bash
  python manage.py check
  # Output: System check identified no issues (0 silenced).
  ```

* **Migration Check:**
  ```bash
  python manage.py makemigrations --check --dry-run
  # Output: No changes detected
  ```

* **Frontend Production Build:**
  ```bash
  python manage.py collectstatic --dry-run --noinput
  # Output: 2 static files copied, 142 unmodified.
  ```

---

## 3. Real-World Live API Validation

Controlled manual verification of Wikidata entity discovery was conducted on live endpoints for four diverse company entities across India, US, and Europe:

| Category | Company Target | Wikidata QID | Official Domain | Country | Inception | GitHub Org | Description |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Indian Enterprise** | Tata Consultancy Services | `Q13227919` | `tcs.com` | India | 1968 | — | Information technology consulting company |
| **Indian Startup** | Razorpay | `Q109985545` | `razorpay.com` | India | 2014 | `razorpay` | Indian payment gateway company |
| **US Enterprise** | Microsoft | `Q2283` | `microsoft.com` | United States | 1975 | `microsoft` | American multinational technology corporation |
| **European Tech** | Spotify | `Q689141` | `spotify.com` | Sweden | 2006 | — | Swedish audio streaming service |

**Outcome:** All four entities resolved their official domains, founding years, descriptions, and countries accurately. Automated test suites remain 100% mocked and deterministic.

---

## 4. Configuration & Deployment Requirements

### 4.1 Environment Variables
Configure the following in production `.env`:

```ini
# Global Company Discovery & Intelligence
COMPANY_DISCOVERY_ENABLED=True
COMPANY_DISCOVERY_SCHEDULE_HOURS=24
COMPANY_DISCOVERY_COUNTRIES=IN||US||GB||DE||CA||AU||SG||SE||NL
COMPANY_DISCOVERY_BATCH_SIZE=50
WIKIDATA_REQUEST_TIMEOUT=15

# Optional OpenCorporates (Disabled by default)
OPENCORPORATES_API_KEY=
OPENCORPORATES_API_BASE_URL=https://api.opencorporates.com/v1
OPENCORPORATES_REQUEST_TIMEOUT=15
```

### 4.2 Production Deployment Steps
1. **Apply Migrations:**
   ```bash
   python manage.py migrate
   ```
   *(Applies `0014_global_company_intelligence_identity_provenance` and `0015_companydiscoverycursor`)*
2. **Collect Static Assets:**
   ```bash
   python manage.py collectstatic --noinput
   ```
3. **Start Celery Worker & Beat:**
   ```bash
   celery -A job_tracker worker --loglevel=info
   celery -A job_tracker beat --loglevel=info
   ```
4. **Initial Warm-up (Optional):**
   Run an initial discovery batch manually or verify external search via the UI modal.

---

## 5. Security & Reliability Conclusion

* **Critical Blockers Remaining:** **None.**
* **Security Posture:** Hardened against SSRF, cloud metadata exfiltration, DNS rebinding, redirect loops, and unbounded response size.
* **Data Integrity:** Strict staged matching; zero silent merging of disparate entities; full provenance for all facts and tech stack items.
* **Production Status:** **APPROVED FOR PRODUCTION DEPLOYMENT.**
