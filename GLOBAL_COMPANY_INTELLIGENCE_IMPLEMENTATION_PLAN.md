# Global Company Intelligence — Implementation Plan
## Extending the Existing Job Tracker Company Intel Module (A + B)

**Status:** Proposed plan; not yet implemented.  
**Scope:** Global company discovery plus on-demand company research.  
**Core instruction:** Extend the existing Company Intel module. Do not rebuild it from scratch.

## 1. Objective

Expand Company Intel so it is not dependent on Job Tracker job postings to discover companies.

The system will support:

**A. Global Company Discovery**
- Discover companies from supported public and licensed data sources.
- Import records in controlled, paginated batches.
- Support Indian and international companies.
- Normalize and deduplicate company identities.
- Make imported companies searchable in the Company Intel directory.

**B. On-Demand Company Research**
- Let users search by company name, domain, or website.
- Return an existing local profile when a reliable match exists.
- Search approved external sources when no local match exists.
- Show candidate matches when identity is ambiguous; do not silently merge them.
- Let the user select/import a company and queue background research.
- Collect available company facts and technology signals with source evidence.
- Show missing, stale, and unavailable information honestly.

The target is broad and improving coverage, not a promise to contain every company in the world.

## 2. Existing Functionality to Preserve

The current implementation already includes:
- `Company`, `Technology`, `CompanyTechnology`, `TechnologyEvidence`, `DataSource`, and `ResearchRun` models.
- Technology catalog, aliases, normalization, deduplication, and confidence scoring.
- Adapters for job descriptions, GitHub repositories, official websites, and engineering blogs.
- Company directory and company detail pages.
- Company research and refresh endpoints.
- Celery research and stale-refresh tasks.
- Existing Job Tracker job/company relationships.

First audit the repository, migrations, APIs, tasks, templates, and tests. Reuse these components. Do not create duplicate models or a parallel research pipeline.

The previous project report says Wappalyzer, BuiltWith, and StackShare adapters were researched but not implemented, and recurring Celery Beat scheduling still needs activation. Treat these as pending.

## 3. User Workflows

### Global directory
1. A scheduled discovery task queries an enabled source.
2. The adapter fetches a bounded, paginated batch.
3. Records are validated and normalized.
4. Identity resolution matches records to existing companies.
5. New companies are created as provisional; matched companies are enriched.
6. Source provenance and import results are stored.
7. Companies become searchable in `/companies/`.
8. Eligible companies can be queued for enrichment.

### On-demand search
1. User searches by company name, domain, or website.
2. Search the local database first.
3. If a reliable match exists, show its profile and research status.
4. If not, query enabled external discovery sources.
5. If several candidates look similar, ask the user to select the correct one.
6. Create a provisional record only when identity confidence is sufficient.
7. Queue research with Celery and return a research status.
8. Display partial results even if one provider fails.
9. Allow refresh of stale or incomplete information.

### Company profile sections
- Overview and company description
- Website, domain, headquarters, country, and locations
- Industry, products, and services
- Technology stack by category
- Public repositories and engineering articles
- Careers page and related vacancies
- Evidence/source links and confidence
- Last researched date and research history

Do not fabricate missing facts. Use labels such as `Not found`, `Not publicly available`, and `Not yet researched`.

## 4. Data Sources and Collection Methods

| Source | Purpose | Method | Limitation |
|---|---|---|---|
| Wikidata | Broad global company discovery and public facts | Query Service/API | Community-maintained; coverage varies |
| OpenCorporates | Legal entity and registration-related information | Official API, subject to access/licensing | Coverage and fields vary by jurisdiction and plan |
| Official company websites | Description, products, services, locations, careers links | HTTP fetch and structured/HTML extraction | Self-reported information; automated access may be restricted |
| GitHub | Public repositories, languages, topics, dependencies | GitHub REST API | Public repositories do not prove the entire internal stack |
| Engineering blogs | Engineering practices and technology mentions | RSS/Atom, sitemap, article parsing | Articles may be old or describe limited use cases |
| Existing Job Tracker postings | Hiring demand and required/preferred skills | Existing database records | Hiring requirements are not the full production stack |
| Greenhouse, Lever, Ashby | Careers pages and vacancies | Existing adapters and permitted public board endpoints | Only configured/public boards are covered |
| Wappalyzer, BuiltWith, StackShare | Additional technology signals | Approved APIs or permitted methods | Check commercial access, quotas, terms, and costs first |

Keep **discovery sources** (find companies) distinct from **enrichment sources** (add company facts). A source may do both, but its capabilities must be explicit.

Prefer official APIs and structured feeds. Scrape only where permitted by terms, robots instructions, and applicable law. Respect quotas, attribution, and rate limits. Do not bypass authentication, paywalls, CAPTCHAs, or access controls. Paid providers must be optional, not required for core operation.

## 5. Data Model and Persistence

Audit the current schema before adding anything.

### Reuse existing models
Reuse `Company`, `Technology`, `CompanyTechnology`, `TechnologyEvidence`, `DataSource`, and `ResearchRun`, plus existing job models.

### Potential additions only if missing

**CompanySourceRecord**
- Company and DataSource references
- External source record ID
- Source URL
- Safely normalized source payload
- First-seen and last-seen timestamps
- Unique constraint on source + external record ID

Purpose: retain the source identity that contributed to a company record and prevent repeated imports.

**CompanyFact** (or extend a suitable existing evidence model)
- Company reference
- Fact type: industry, founded date, headquarters, employee range, product, description, etc.
- Normalized and original values
- Evidence/source reference
- Confidence and verification status
- Observed-at and last-checked timestamps

Purpose: store general company facts separately from technology relationships.

**CompanyResearchJob** is optional. If `ResearchRun` already supports trigger type, status, task ID, timestamps, and errors, extend it instead.

Review Company fields for canonical/normalized name, primary domain, website, country, headquarters, industry, logo URL/source, GitHub organization, careers URL, identity status, first-discovered date, and last-enriched date. Add only missing fields. Unknown values must remain nullable.

Add indexes and constraints for normalized name, domain, country, identity status, and source-record identity. Handle parent companies, subsidiaries, brands, and legal entities carefully.

## 6. Company Identity Resolution

Incorrect merges can corrupt company and job data. Use staged matching:

1. Exact normalized domain.
2. Exact external source identifier.
3. Exact normalized name plus country/region.
4. Fuzzy name matching only to suggest candidates for review.

Rules:
- Never auto-merge solely on similar names.
- Treat subsidiaries, brands, and legal entities as potentially distinct.
- Preserve aliases and former names when evidence supports them.
- Keep original source IDs and URLs.
- Log merge decisions and provide an administrative correction path.
- Preserve existing protection against assigning job aggregator domains as employer domains.

## 7. Adapter Architecture

Use a consistent adapter contract where appropriate:
- `discover_companies(query_or_cursor, limit)`
- `fetch_company_record(external_id)`
- `enrich_company(company)`
- `normalize_record(raw_record)`
- `health_check()`

Adapters may implement only the capabilities they support. Each result should include source ID, external record ID, source URL, retrieval time, supported fields, normalized values, warnings/errors, and pagination cursor.

Recommended order:
1. Wikidata discovery adapter.
2. OpenCorporates adapter after API access, cost, and licensing review.
3. Official website company-facts enrichment.
4. Extend existing GitHub and engineering-blog adapters.
5. Reuse ATS/job adapters for careers and job evidence.
6. Evaluate Wappalyzer, BuiltWith, and StackShare only after reviewing access and cost.

A provider outage must not stop other adapters from succeeding.

## 8. Research Pipeline

```text
Global Discovery / User Search
              |
              v
         Source Adapter
              |
              v
       Validate Raw Result
              |
              v
     Company Identity Resolution
              |
       +------+------+
       |             |
   Ambiguous      Reliable match
       |             |
 Candidate Review    |
       +------+------+
              |
              v
       Create / Update Company
              |
              v
       Queue Enrichment Tasks
              |
      +-------+--------+---------+
      |       |        |         |
   Website  GitHub  Engineering  Jobs/ATS
                     Blog
      +-------+--------+---------+
              |
              v
     Extract Facts and Technologies
              |
              v
       Normalize and Deduplicate
              |
              v
       Attach Evidence/Provenance
              |
              v
       Score and Set Status
              |
              v
        Persist Safely
              |
              v
       Update UI and Run Status
```

Use Celery for long-running tasks. API views should enqueue research and return status instead of performing multi-source crawling synchronously. Use bounded retries and exponential backoff for transient failures. Make persistence idempotent and atomic.

## 9. Evidence and Verification

A confidence score is not proof of truth. Preserve:
- Source name/type and URL
- Exact excerpt or structured source field
- Retrieval date and publication date, if available
- Extraction method
- Confidence score and scoring inputs
- Verification status

Suggested evidence labels:
- `officially_stated`
- `repository_derived`
- `job_derived`
- `website_detected`
- `third_party_reported`
- `community_reported`

Suggested statuses:
- `verified_source`: directly supported by an attributable source; not independently audited.
- `corroborated`: supported by multiple independent source types.
- `detected`: observed through automated detection.
- `unverified`: evidence is weak or insufficient.
- `stale`: evidence exceeds its freshness window.
- `conflicting`: sources disagree and require review.

Do not count syndicated copies of the same article as independent corroboration. For employee counts, revenue, founding dates, and other changing facts, retain source and observation date; use ranges when sources only support ranges.

## 10. API and UI

Audit existing endpoints first and preserve current routes where possible.

Potential endpoints:
- `GET /api/companies/` — local directory search and pagination.
- `GET /api/companies/<id>/` — company profile.
- `POST /api/companies/search-external/` — search enabled discovery sources.
- `POST /api/companies/import/` — import a selected candidate.
- `POST /api/companies/<id>/research/` — queue on-demand research.
- `POST /api/companies/<id>/refresh/` — refresh stale or selected data.
- `GET /api/companies/<id>/research-status/` — task status/progress.
- `GET /api/companies/<id>/evidence/` — paginated evidence.

UI requirements:
- Search by name/domain; paginate results.
- Filter by country, industry, source, research status, and technology category where data exists.
- Show provisional/verified identity status.
- Show external candidate source and match reason.
- Separate company facts from technology signals.
- Show source type, evidence link, observation date, confidence, and freshness.
- Label website-detected technologies as website signals.
- Provide refresh controls and clear queued/running/partial/failed states.

## 11. Coverage, Scheduling, and Cost

Do not crawl the whole internet or import millions of records in one task.

- Start with bounded country/region batches.
- Use pagination and persistent source cursors.
- Deduplicate before scheduling enrichment.
- Set per-source budgets and concurrency limits.
- Cache responses where permitted.
- Prioritize user-requested companies.
- Enrich the rest gradually in background batches.
- Track source coverage so `not found` is distinct from `not checked`.
- Measure coverage by source, country, and successfully resolved records.

Suggested rollout: India first, then major international markets, then additional regions based on source coverage and demand.

Activate Celery Beat only after task locking, rate limits, retries, and monitoring are in place. Define source-specific freshness windows.

## 12. Security and Reliability

- Validate and normalize user-supplied URLs.
- Protect fetchers against SSRF: block localhost, private, link-local, reserved, and cloud metadata IP ranges; re-check redirects and DNS resolution.
- Allow only HTTP/HTTPS.
- Apply strict timeouts, response-size limits, content-type checks, and redirect limits.
- Never execute downloaded scripts or binaries.
- Sanitize NUL bytes and malformed text before database writes.
- Keep secrets out of logs.
- Respect provider terms and rate limits.
- Add authorization and abuse controls to external search/research endpoints.
- Provider failures must not erase previously successful data.
- Preserve existing decompression, size-limit, and NUL-sanitization fixes.

## 13. Monitoring and Admin

Track:
- Companies discovered per source/country
- New versus matched records
- Ambiguous matches and manual resolutions
- Research jobs queued/succeeded/partial/failed
- Evidence added per source
- API errors and rate limits
- Average research duration
- Stale profile count
- Provider quota/cost

Admin controls should support source enable/disable, per-source limits, failed-run inspection, ambiguous-match review, identity correction, and manual refresh/retry. Never expose credentials or sensitive raw payloads in the UI.

## 14. Testing and Acceptance Criteria

Unit tests:
- Name/domain normalization
- Source record validation and pagination
- Identity matching and ambiguous candidates
- Duplicate prevention
- Adapter parsing
- Evidence and confidence calculations
- NUL/malformed text sanitization
- SSRF and redirect protections

Integration tests:
- Import a new company from a discovery source.
- Match an external record to an existing company.
- Search a company locally.
- Search externally when local result is missing.
- Create a provisional company and queue research.
- Run multiple enrichment adapters.
- Preserve successful results when one adapter fails.
- Refresh stale data without duplicate evidence.
- Preserve existing job/company relationships.

End-to-end cases:
- Indian public company
- Indian startup
- International enterprise
- Company with public GitHub organization
- Company without public GitHub organization
- Company with limited public information
- Two companies with similar names
- Parent company and subsidiary

Definition of done:
- Existing Company Intel and Job Tracker workflows still pass.
- Users can search local and supported external sources.
- Users can import a company without a job posting.
- Research runs asynchronously and reports accurate status.
- Company facts and technology signals retain evidence.
- Ambiguous identities are not silently merged.
- Provider failures do not corrupt existing data.
- Pagination, quotas, and rate limits are respected.
- Migrations, Django checks, and relevant tests pass.
- Documentation states actual source coverage and limitations.

## 15. Phased Delivery

### Phase 0 — Audit and baseline
Inspect existing models, migrations, adapters, tasks, APIs, templates, and tests. Run the current test suite. List reusable components and genuine gaps.

**Deliverable:** Audit notes and minimal-change checklist.

### Phase 1 — Identity and provenance
Add only missing identity fields and source-record tracking. Implement safe matching, ambiguity handling, indexes, constraints, migrations, and tests.

**Deliverable:** Reliable canonical company records.

### Phase 2 — Global discovery
Implement bounded Wikidata discovery with pagination. Add OpenCorporates only after access, cost, and licensing checks. Add country/region batch configuration and import audit logs.

**Deliverable:** Searchable global discovery records with measurable source coverage.

### Phase 3 — On-demand search/import
Implement external search, candidate selection, company import, provisional record creation, and asynchronous research.

**Deliverable:** Research any supported company without requiring a job posting.

### Phase 4 — Profile enrichment
Add evidence-backed general company facts. Extend website parsing. Reuse/improve GitHub and engineering-blog adapters. Reuse ATS/job data. Add other providers only when approved and useful.

**Deliverable:** Enriched profiles with source provenance.

### Phase 5 — Scheduling and refresh
Activate Celery Beat with freshness windows, quotas, backoff, locking, and retry limits. Prioritize user-requested companies.

**Deliverable:** Controlled automated refresh.

### Phase 6 — Validation and production readiness
Test representative Indian and international companies. Manually review extracted facts and evidence. Measure coverage, false matches, errors, latency, and cost.

**Deliverable:** Production-readiness report and documented limitations.

## 16. Required Coding-Agent Workflow

Before editing:
1. Read the existing Company Intel implementation and its technical report.
2. Inspect actual repository files; do not assume model fields or paths.
3. Run tests and record the baseline.
4. Produce a short audit of reusable components and actual gaps.

During implementation:
- Work phase by phase.
- Preserve working features, routes, adapters, and confidence/evidence logic.
- Do not add paid API dependencies without explicit configuration and graceful fallback.
- Do not fabricate company facts or evidence.
- Add tests with each change.
- Update implementation notes and environment-variable documentation.

After each phase:
- Run targeted tests, full relevant tests, Django checks, and migration checks.
- Report changed files, migrations, tests, source limitations, and manual setup.
- Do not claim a provider is integrated until a real API call or representative fixture test demonstrates that its adapter works.

**Final outcome:** A searchable global company directory that discovers companies from supported sources and researches user-requested companies on demand, while maintaining identity quality, source transparency, evidence, and compatibility with the existing Job Tracker.
