# Job Discovery Implementation Decisions

This log records repository findings and implementation decisions for the
multi-source job discovery and resume matching plan. Update it alongside each
material implementation step so changes can be reviewed independently.

## 2026-10-31 — Step 1: Repository audit and baseline

### Existing implementation found

- Django already owns the pipeline. `JobPosting`, `JobPostingSource`,
  `JobProviderSync`, `JobPreference`, `CandidateResumeSnapshot`, and
  `JobRecommendation` cover normalized listings, source attribution, sync
  history, user preferences, structured resume evidence, and explainable
  scores.
- Provider adapters already exist for Greenhouse, Lever, Ashby, Adzuna,
  Jooble, plus a development-only fixture. The official ATS adapters only
  query explicitly configured board/site identifiers. LinkedIn and Indeed
  have no unauthorized scraper.
- Sync already bounds provider requests, isolates provider failures, retries
  transient errors, deduplicates on source ID/canonical URL/exact normalized
  content, preserves original URLs, and expires provider listings only after
  a complete successful cycle.
- Celery tasks and Beat scheduling already exist. Automation is controlled by
  `JOB_DISCOVERY_ENABLED`; the default schedule is 24 hours.
- Resume evidence and deterministic, versioned recommendations already use
  the user's own profile resume. Unknown evidence is surfaced separately from
  missing skills. The authenticated Job Matches page and JSON APIs already
  display scores, explanations, source, freshness, filters, saves, and links
  back to the original application page.

### Baseline evidence

- `python manage.py check_job_discovery_providers` reported automation enabled
  with Greenhouse and Adzuna configured, but Lever and Ashby missing board
  identifiers. Its recent sync-history query failed because the configured
  database was unavailable. Configuration presence does not prove that keys
  or boards work.
- `python manage.py test --settings=job_tracker._local_test_settings` passed
  all 218 tests. Django reported deployment warnings for process-local cache
  locking and local filesystem resume storage.
- The requested live provider sync and PostgreSQL-to-interface trace remain
  unverified because the configured database cannot be read. No live vacancy
  or sync result is claimed by this audit.

### Decision

Extend the existing pipeline rather than introduce replacement models,
providers, scraping, matching, or UI. The actionable code gap found in this
pass is that saving preferences does not trigger a recommendation rebuild.
Implement a user-scoped background refresh after preference changes. Keep
provider enablement, board identifiers, and schedule interval deployment
owned; do not guess credentials or company boards.

### Deployment follow-up (not a code blocker)

- Configure Redis-backed shared cache for worker/web locks and durable private
  resume storage before relying on production automation.
- Confirm provider credentials, permissions, quotas, and database availability
  with the deployment owner before claiming live ingestion.

## 2026-10-31 — Step 2: Preference-change refresh

Implemented a targeted Celery task and enqueue it after both the HTML and JSON
preference save endpoints. This keeps scoring off the request path and uses
the existing resume snapshot and recommendation service. The task is
user-scoped and idempotently updates recommendation rows; stale resume
snapshots are refreshed as needed, and unavailable profile evidence is logged
and reported as skipped without using another user's data. A failure to
enqueue is logged but does not undo a successfully saved preference.

Verification for this step: the focused discovery/matching run passed 73 tests;
the final full repository run passed all 219 tests. The Django checks continue
to report the existing production cache and resume-storage warnings listed
above. A live sync remains unverified because the configured database was not
available during the audit; configure/fix that service before attempting an
end-to-end provider write.

## 2026-10-31 — Follow-up: live environment connectivity

- An approved outbound PostgreSQL check now succeeds. Django introspection
  finds `applications_jobposting`, `applications_jobpostingsource`,
  `applications_jobpreference`, `applications_jobprovidersync`, and
  `applications_jobrecommendation`.
- Runtime config uses PostgreSQL over TLS, but Django's cache and Celery broker
  both point to Redis on localhost. Redis refused the connection. No Redis
  server/CLI or running Docker daemon is available in this environment, and no
  Celery/Redis processes are running. `DEBUG=True` is configured.
- The first bounded Greenhouse sync attempt stopped while acquiring the
  required Redis lock; it made no provider request and no database writes.
- Resume uploads still use `FileSystemStorage`; durable storage credentials
  and a service endpoint are not configured. Do not substitute invented
  Redis/storage endpoints or credentials.

Decision: keep the shared Redis lock as the normal sync path. For one isolated
manual verification only, use the existing `JOB_DISCOVERY_USE_LOCAL_CACHE`
development opt-in (valid because DEBUG is true) to permit the bounded sync;
this does not configure production reliability and must not be used by workers
or Beat. Redis/Celery and durable resume storage remain deployment blockers.

## 2026-10-31 — Steps 2–4: Provider, recommendation, API, and UI trace

- Greenhouse returned an HTTP error for its configured board; no listing was
  persisted from that attempt.
- A first multi-market Adzuna run was stopped after it ran too long. It left
  Adzuna postings and source rows in PostgreSQL but produced no complete
  command summary or `JobProviderSync` audit row, so it is not counted as the
  successful sync below.
- A narrowed single-query Adzuna run (`India`, `Python Developer`, one page,
  six-second timeout, no retries) completed: `succeeded`, 3 fetched, 0
  created, 3 updated, 0 rejected. This confirms a live provider response and
  idempotent persistence for existing records.
- For an existing profile with a ready resume snapshot, the targeted
  recommendation task completed with 34 recommendations, 18 attributed to
  Adzuna. A scored posting received 60/100 (algorithm score, not hiring odds),
  with Pandas, SQL, and NumPy evidenced and REST APIs and Excel not evidenced.
- The authenticated recommendations API returned HTTP 200 and included that
  posting, the same source URL, score, and freshness fields. The filtered Job
  Matches page returned HTTP 200 and rendered the job and decoded original
  application link.
- The example listing was published 2026-10-08 and observed again
  2026-10-31. The API reported it active, with no provider expiration date and
  `employer_status_verified=false`; UI freshness therefore means last seen in
  the source, not independent confirmation by the employer.
- The direct task invocation verifies matching and persistence, not Celery
  queue consumption. Redis refused localhost connections, no worker/Beat
  processes were running, and Docker's daemon was unavailable. Preference
  enqueue is covered by repository tests, but real queued execution remains
  blocked by Redis.
- A further one-query Adzuna rerun again succeeded (3 fetched, 0 created,
  3 updated). PostgreSQL, API, and rendered-card checks passed for the scored
  listing. A direct HTTP request to its provider-supplied Adzuna URL returned
  **403** without redirecting. The URL is preserved and clickable in the UI,
  but a working application destination has not been established here.
- A fresh PostgreSQL query after that rerun found 3 Adzuna postings, 3
  corresponding Adzuna source rows, all active and last observed within the
  run window.

### Production configuration boundary

The process currently selects Redis cache/broker URLs pointed at localhost,
but no Redis service is running here. Resume storage is `FileSystemStorage`;
`django-storages` and all S3/R2 endpoint/bucket credentials are absent. A
shared Redis endpoint and durable private object-storage account must be
provided by the deployment owner. No endpoint, credentials, or bucket was
invented or written into configuration.

Decision after link verification: keep discovery on Adzuna only and do not
expand provider coverage. Persistence, matching, API, and UI checks pass, but
application-link acceptance remains open until the source URL resolves in an
authorized browser/user environment.

## 2026-10-31 — Follow-up reliability audit

- Redis server/CLI are absent. The configured Redis broker/cache still target
  localhost. Docker CLI is installed, but the Docker daemon/service is absent;
  WSL is unavailable. No Celery worker or Beat process is running.
- The local stale policy is 72 hours (`JOB_DISCOVERY_STALE_AFTER_HOURS`). The
  scheduled expiration task uses the latest successful provider sync and
  does not expire jobs after a failed/partial run. Existing tests cover both
  expiration after successful sync and preservation after a later failure.
- The one-provider management command writes postings but does not add a
  `JobProviderSync` audit row or run expiration; the global scheduled pipeline
  is the path that records sync history and applies provider-scoped expiration.
- Resume storage is still `FileSystemStorage`. `django-storages[s3]` is listed
  in `requirements.txt`, but is not installed in this runtime; no S3/R2
  endpoint, bucket, or credentials are configured. Do not point private
  resumes at an unavailable backend.
- Playwright, Selenium, and an installed browser automation runtime are not
  present. An HTTP request to the Adzuna link returned 403; this remains an
  unresolved sample-link check, not a claim that the application destination
  works.

Decision: do not expand provider coverage. First obtain a usable Redis runtime,
run a worker-backed task, verify application links in a real browser, and
provide durable private-storage configuration. Stale expiration logic exists
and the new boundary test validates its 72-hour cutoff.

The added regression tests now verify the strict 72-hour stale cutoff and a
single synthetic-provider flow through ingestion, repeat-sync deduplication,
recommendation calculation, preference-triggered enqueue, task execution,
authenticated API response, and rendered Job Matches page. These tests pass
under Django's isolated SQLite/locmem configuration. The preference-triggered
Celery task executes through `CELERY_TASK_ALWAYS_EAGER=True`; this validates
task wiring and behavior but does not prove a Redis worker consumed it.

Verification update: the full suite now passes 221 tests. A Windows-native
Redis-compatible development server was found in the package catalog, but
installation did not complete: the MSI process remained running without a
registered package/service, and Windows denied access to stop that protected
installer process. No real Redis broker or Celery worker is available yet.
Edge/Chrome headless attempts returned no page content in this execution
environment; the web fetch tool also could not open the signed Adzuna
click-through URL. The earlier direct HTTP check returned 403. Link success
therefore remains unverified; do not bypass the provider response or claim it
works.


## 2026-11-12 — Global Company Intelligence: Phase 1 (Identity, Provenance & SSRF Security)

### Delivered scope:
1. **Schema and Migration:**
   - Extended `Company` model with discovery and identity fields: `country`, `headquarters`, `industry`, `identity_status` (`provisional`/`verified`/`disputed`), `provisional_source`, and `first_discovered_at`. Added database indexes on `name`, `country`, and `identity_status`.
   - Created `CompanySourceRecord` to retain external identifiers (Wikidata QID, OpenCorporates identifier) and prevent duplicate imports, with a unique constraint on `(data_source, external_record_id)`.
   - Created `CompanyFact` to store general company facts (headquarters, founded year, employee count, products/services) with attributable sources, confidence ratings, and verification status (`verified_source`, `corroborated`, `detected`, `unverified`, `stale`, `conflicting`).
   - Extended `DATA_SOURCE_TYPE_CHOICES` to include `wikidata` and `opencorporates`.
   - Generated and applied migration `0014_global_company_intelligence_identity_provenance`.

2. **Identity Resolution (`identity.py`):**
   - Implemented `CompanyIdentityResolver` providing staged resolution:
     1. Exact normalized primary domain match.
     2. Exact external source identifier match (via `CompanySourceRecord`).
     3. Exact normalized legal name + country match.
     4. Ambiguity detection and candidate generation.
   - Enforced rule: Identical or similar company names across different countries or without verified domains are flagged as ambiguous for review and **never silently auto-merged**.

3. **SSRF and Safe HTTP Fetching (`security.py`):**
   - Created `safe_fetch_url()` utility and `validate_hostname_safe()`.
   - Explicitly blocks:
     - Cloud metadata endpoints (`169.254.169.254`, `169.254.169.253`, `100.100.100.200`, `fd00:ec2::254`).
     - Loopback, private subnets (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), link-local, multicast, and reserved IPv4/IPv6 ranges.
     - DNS rebinding by re-validating the resolved IP on every connection and on each HTTP redirect hop.
     - Enforces HTTP/HTTPS protocol whitelist, connection timeouts, redirect limits, and bounded 1MB stream reading.
   - Integrated SSRF protection into `WebsiteAdapter` and `EngineeringBlogAdapter`.

4. **Testing and Verification:**
   - Added unit and integration test suite in `test_global_company_intelligence.py` covering duplicate prevention, name disambiguation across countries, SSRF blocking, redirect checks, and model constraints.
   - All 249 tests pass (`234` baseline + `15` new tests).

## 2026-11-20 — Global Company Intelligence: Phases 2–6 (Discovery Engine, On-Demand Search, Celery Tasks, UI)

### Delivered scope:
1. **Global Company Discovery Engine (`wikidata.py`, `opencorporates.py`, `discovery.py`):**
   - Implemented `WikidataAdapter`: SPARQL country discovery, MediaWiki API search, entity claim extraction (`P856` official website, `P17` country, `P159` headquarters, `P452` industry, `P571` inception, `P2002` Twitter/X, `P2037` GitHub repo).
   - Implemented `OpenCorporatesAdapter`: Optional secondary provider, gracefully disabled when credentials are not supplied.
   - Implemented `CompanyDiscoveryService`: Manages bounded batch execution (`COMPANY_DISCOVERY_BATCH_SIZE`), country iterations (`COMPANY_DISCOVERY_COUNTRIES`), persistent cursor caching to avoid re-querying discovered companies, deduplication via `CompanyIdentityResolver`, and automatic provenance tracking (`CompanySourceRecord` and `CompanyFact`).
   - Recorded auditable `ResearchRun` execution records with discovery counts.

2. **On-Demand Search and Disambiguation API (`company_views.py`):**
   - `POST /api/companies/search-external/`: Simultaneous federated search across local `Company` records and external providers (`WikidataAdapter` and `OpenCorporatesAdapter`). Generates candidates with match reasons, confidence scores, and local existence flags without auto-merging.
   - `POST /api/companies/import/`: Disambiguated user candidate selection. Imports company details, creates `CompanySourceRecord` and `CompanyFact` entries, and enqueues deep technology research.
   - `POST /api/companies/<pk>/research/`: Asynchronously enqueues Celery background research for existing profiles.
   - `GET /api/companies/<pk>/research-status/`: Pollable execution status endpoint returning run stage, status, start/end timestamps, and error messages.
   - `GET /api/companies/<pk>/evidence/`: Deep provenance endpoint returning structured technology stack, facts, confidence ratings, and attributable source URLs.

3. **Background Processing & Celery Beat Scheduling (`tasks.py`, `settings.py`):**
   - Added task concurrency locking (`company-research:lock:{id}`) in `research_company_task` to prevent race conditions and duplicate concurrent runs.
   - Implemented `scheduled_global_company_discovery_task` to run periodic bounded discovery.
   - Configured `_build_celery_beat_schedule()` with `COMPANY_DISCOVERY_ENABLED`, default interval of 24 hours, and bounded country batches.

4. **Web UI Templates (`company_list.html`, `company_detail.html`):**
   - `company_list.html`: Responsive global directory view featuring country, industry, and identity status filters, plus an interactive "Search Global Registry" modal for live candidate lookup, disambiguation, and one-click import with research triggering.
   - `company_detail.html`: Displays company profile information, facts, verification tags, categorized technology intelligence cards with confidence badges, expandable evidence drawers with source URLs, external registry links, research run history, and linked job postings.

