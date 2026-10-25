# JobHunt Integration Audit

Audit date: 2026-10-25

This audit compares the Django Job Tracker with the source tree at
`PWP_jobhunt-main/PWP_jobhunt-main`. The source tree is inspected as a temporary
reference only; integrated runtime code must not import from or resolve files
inside that tree.

## Project structures

### Job Tracker

- Django project: `job_tracker/`; Django app: `applications/`; accounts and
  resume profile app: `accounts/`.
- PostgreSQL is the production database configured through `DATABASE_URL`;
  `_local_test_settings.py` uses an isolated SQLite database for tests.
- Provider-neutral discovery contracts and the synchronization pipeline live
  under `applications/services/job_discovery/`.
- Celery app and tasks are `job_tracker/celery.py` and
  `applications/tasks.py`; Beat is configured in `job_tracker/settings.py`.
- Job sync and board verification commands are under
  `applications/management/commands/`.
- Authenticated Job Matches pages and JSON endpoints are implemented in
  `applications/job_views.py`, routed by `applications/urls.py`, and rendered
  by `applications/templates/applications/job_matches.html` plus
  `static/js/job-matches.js`.

### JobHunt source

- Standalone Python CLI package: `jobhunt/` with entry point `__main__.py` and
  orchestration in `cli.py`.
- Public ATS parser and HTTP fetch code: `fetch.py`.
- Deterministic title/location/age filter: `prefilter.py`.
- LLM client abstraction and two-stage screening/drafting: `providers.py` and
  `llm.py`.
- HTML email digest and SMTP delivery: `digest.py` and `mailer.py`.
- JSON seen/application store and CSV export: `store.py`.
- YAML provider list and filter configuration: `companies.yaml` and
  `config.yaml`; sample candidate profile: `profile.example.json`.
- Fixtures and mocked parser/LLM tests: `mock.py` and `tests/`.

## Feature comparison

| Capability | Job Tracker today | JobHunt source | Integration decision |
|---|---|---|---|
| Public ATS jobs | Greenhouse, Lever, Ashby, Adzuna, and Jooble adapters | Greenhouse, Lever, Ashby parsers | Reuse the existing adapters; they already normalize into the Django contract and have provider-specific error handling. |
| Job persistence | `JobPosting` and `JobPostingSource` tables | `seen.json` | Keep the relational models. Do not add a second store. |
| Stable IDs/deduplication | Provider-scoped IDs, canonical URLs, exact-content fallback, source attribution | `provider:slug:id` string and seen-key lookup | Keep the existing multi-layer upsert and source association logic. |
| Freshness and deactivation | Provider audit rows; stale expiration only after complete sync | Date filter and locally tracked seen rows | Keep provider-scoped audited expiration; incomplete cycles must not expire listings. |
| Job filtering | Optional deployment-wide fetch prefilter and user-owned preferences | YAML title/location/date prefilter | Keep the two existing layers. Do not copy JobHunt's narrow example filters as defaults. |
| Resume analysis | Private profile resume, structured snapshots, existing resume parser and AI service | Separate profile JSON produced from resume by an LLM | Reuse the private Django resume flow and cached evidence snapshots. |
| Match scores | Existing deterministic, evidence-aware matcher with confidence, required/preferred skills, experience, education, projects, and explanation | LLM score from 0-10 plus free-text reason; keyword stub for demos | Keep the existing matcher. It avoids a second incompatible score and works without an LLM. |
| In-app results | Authenticated Job Matches page, filtering, pagination, save, detail and JSON APIs | HTML email digest only | Keep the in-app page as the primary result surface. Email digest is not required. |
| Applied-job tracking | Existing application CRUD and saved-job records | JSON `applied` flag and CSV export | Keep the existing application tracker; no parallel tracking table or CSV pipeline. |
| Scheduling | Celery Beat, scheduled global sync, bounded recommendation rebuild task, lock and manual refresh command | User-run CLI only | Keep Celery and management commands. Repair partial-sync recommendation queueing. |
| Provider configuration | Environment variables for explicitly selected providers and board names | YAML company slugs | Keep server-side environment configuration. Use board examples only as opt-in guidance; never enable unverified sample slugs by default. |
| Email | Existing Django email settings; no discovery digest flow | Optional SMTP digest with draft content | Do not integrate the standalone mailer. In-app recommendations remain authoritative. |
| AI service | Existing optional resume/job requirement AI; deterministic fallback | Multiple LLM vendor clients for screening and application drafting | Do not add a parallel LLM stack or draft generator. Basic matching remains independent of AI availability. |

## Existing functionality and health

The main project already contains a complete provider-neutral path:

1. Celery Beat calls `applications.tasks.scheduled_job_sync`.
2. `sync_global_postings()` calls each explicitly configured adapter once per
   application cycle.
3. Provider responses become `JobRecord` values; normalization, deduplication,
   persistence, and provider audit recording use the existing Django models.
4. Fully successful provider cycles perform scoped expiration. Failed and
   partial cycles preserve stored listings.
5. Recommendation rebuilding reuses private resume snapshots, saved
   preferences, and the deterministic matcher.
6. The authenticated Job Matches page and endpoints read database records and
   are user-scoped. Fixture records are explicitly marked as demo data.

JobHunt's public ATS parsers overlap with existing adapters. The existing
adapters offer more integrated features, including timeout and HTTP status
classification, query/location handling, canonical application URLs, and
database-backed freshness. JobHunt's fetcher instead catches every exception,
returns an empty list, and can make a failed board look like a quiet board.

The source project's examples are not production provider configuration.
Board names can change, and the source comments label its company entries as
examples that need verification. The main app should continue to use only
deployment-owner-configured boards and its read-only board verification
command.

An operational configuration gap exists in the current loaded environment:
`JOB_DISCOVERY_ENABLED` is true, but no provider is configured. In that state
Beat can enqueue the task, but the task reports a configuration failure and
cannot discover vacancies. This is a missing deployment setting, not a reason
to enable unverified boards in application defaults.

An application integration gap was found in the scheduler: it queued the
recommendation rebuild only when at least one provider completed fully. A
partial provider run can still have saved valid vacancies, so those listings
could wait until a later successful cycle before becoming recommendations.
The implementation plan repairs this and adds a regression test.

## Reuse without changes

- `JobPosting`, `JobPostingSource`, `JobProviderSync`, `JobRecommendation`,
  `JobPreference`, and `SavedJob` models and existing migrations.
- `JobSourceAdapter`, `JobRecord`, and `ProviderPage` contracts.
- Greenhouse, Lever, Ashby, Adzuna, and Jooble adapters.
- `normalize.py`, `deduplicate.py`, provider audit, and safe stale expiration.
- Existing resume parsing/storage/snapshot logic and the deterministic
  `matching.py`, `requirements.py`, and `ranking.py` services.
- Authenticated Job Matches views, APIs, templates, JavaScript, preference
  forms, and application tracker.
- Celery app, task framework, sync lock, recommendation batching, and
  `sync_job_postings` management command.

## Adapt or repair

- Queue recommendation rebuilding after a partial cycle whenever the cycle
  persisted/fetched jobs, while retaining provider-specific status and safe
  expiration rules.
- Add a JobHunt-to-Job-Tracker crosswalk for operators, environment setup,
  real-provider activation, testing, and the no-live-provider limitation.
- Ensure source attribution covers every supported provider, including Ashby,
  in the existing Job Matches result and detail views.
- Keep board slug lists opt-in and require operator verification; do not copy
  example company YAML directly into active settings.

## Do not integrate

- `seen.json` and the standalone application tracker: duplicate persistent
  state that would diverge from Django applications and saved jobs.
- The CLI's email-first orchestration and HTML email templates: redundant with
  Celery tasks and the requested in-app Job Matches experience.
- JobHunt's keyword scoring stub: explicitly described by its source as a
  development-only stand-in, and less reliable than the existing evidence
  matcher.
- JobHunt's LLM screening and application-drafting stack: duplicates the
  existing scoring and resume analysis paths, would add cost and credentials,
  and is not needed for discovery or in-app recommendations.
- The source sample profile and mock job payloads as production data. Fixtures
  remain test-only and demo records remain clearly labelled.
- Unrelated CLI features, CSV export, and standalone SMTP implementation.

## Compatibility and dependencies

- Main adapters already use `requests`, whose package is present in the main
  requirements. Main settings already read each provider's board/API
  configuration from environment variables.
- The source CLI uses PyYAML, requests, and optional Anthropic. The integrated
  pipeline does not need a new package: it uses existing settings, adapters,
  models, and tasks.
- JobHunt's provider ID prefix (`ATS:board:id`) is compatible in concept with
  the existing board-scoped `source_job_id`; no migration is needed.
- The source is synchronous and standalone; importing its modules would pull
  in a second orchestration/configuration model. Adapt concepts, not package
  imports.
- Runtime code and tests must not use the source directory as an import path
  or data location. The audit itself may name the reference directory.

## Files changed in this integration pass

Modified:

- `applications/tasks.py` — enqueue recommendations after partial syncs when
  valid job data was obtained, and report partial-only cycles accurately.
- `applications/services/job_discovery/sync.py` — retry temporary provider
  errors with bounded exponential backoff.
- `applications/test_automatic_job_discovery.py` — assert recommendations
  queue after partial job persistence and exercise the existing provider,
  lock, and sync paths.
- `applications/test_job_matching.py` — verify source attribution on the
  existing Job Matches page and detail view, plus the prefilled application
  tracker handoff.
- `applications/job_views.py` and `applications/views.py` — build a bounded,
  prefilled URL to the existing application create form from a match detail.
- `applications/templates/applications/job_matches.html` and
  `applications/templates/applications/job_match_detail.html` — show Ashby
  source attribution through the existing UI.
- `AUTOMATIC_JOB_DISCOVERY.md` and `JOB_DISCOVERY_PROVIDER_NOTES.md` — document
  board setup, the source-project crosswalk, partial-cycle behavior, and
  verification limits.
- `.env.example` and `job_tracker/settings.py` — configure bounded provider
  retry count and backoff.

New:

- `docs/jobhunt_integration_audit.md` — this audit, plan, and reuse rationale.

No new model, database table, provider implementation, API endpoint, frontend
page, dependency, or migration is planned unless verification reveals an
actual missing capability.

## Integration plan

1. Preserve the audit before changing implementation.
2. Repair scheduler recommendation queueing for useful partial sync results
   and add bounded backoff for temporary provider errors; keep stale expiration
   limited to complete provider cycles.
3. Finish provider attribution and the existing application-tracker handoff.
4. Update setup docs and environment examples without activating sample boards
   or requiring email/LLM services.
5. Run discovery/matching tests, broader project tests where the environment
   allows, Django checks, migration drift checks, compilation, and Celery task
   registration checks.
6. Search the main project for source-tree path references, inspect final
   configuration and imports, and report whether manual deletion of the
   temporary source directory is safe.
