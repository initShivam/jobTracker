# Intelligent Job Matching Engine audit

## Baseline

- Project: Django 5.2.7 job application tracker.
- Baseline command: `python manage.py test --settings=job_tracker._local_test_settings --noinput`
- Baseline result before this feature: **117 tests passed**.
- No Celery, Redis, scheduled task, or existing saved-job/discovery model was present.
- Existing profile resumes are private PDF/DOCX files; the Resume Analyzer already has bounded extraction, structured Pydantic evidence, and deterministic skill/experience/education matching.

## Reused components

- `applications.services.resume_extractor` reads the saved profile resume without exposing a public URL.
- `applications.services.resume_ai.parse_resume` provides structured resume evidence when the configured AI provider is available.
- `applications.services.resume_matching` supplies canonical skill aliases and false-positive protection such as Java versus JavaScript.
- Existing `LoginRequiredMixin`, owner-scoped querysets, private storage, and CSRF patterns are used for Job Matches.

## Implemented architecture

- `JobPosting`, `JobPostingSource`, and `JobSkillRequirement` store normalized permitted listings and attribution.
- `JobPreference` stores explicit roles, locations, countries, work mode, scope, experience, salary, employment, and excluded-term preferences.
- `CandidateResumeSnapshot` caches structured evidence for the current saved profile resume.
- `JobRecommendation` stores versioned score breakdowns and explanations; `SavedJob` stores private bookmarks.
- Provider adapters implement a common contract. Adzuna and Jooble are credential-gated; Greenhouse, Lever, and Ashby are explicitly board/site-gated; development fixtures are clearly labeled and never presented as live data.
- Synchronization is manual and bounded through the UI refresh action or `sync_job_postings` management command. No external request occurs on a page view.
- `verify_job_board` is a separate, read-only board verification command. It verifies an explicitly supplied public ATS URL and never writes job rows or assumes Greenhouse offers universal company discovery.
- The optional deterministic `filtering.py` gate reuses the reference project's title/location/freshness pattern before persistence, but remains disabled by default; recommendation filtering remains in `ranking.py`.
- Matching is deterministic: required skills 50%, preferred skills 15%, experience 15%, project evidence 10%, and education 10%. Unknown evidence is unverified rather than silently treated as a failure.

## Provider state and compliance

Current implementation includes:

- Adzuna adapter: implemented and mocked in tests; no credentialed live call was made because no server-side credentials are configured.
- Greenhouse adapter: implemented against the public Job Board GET endpoint, mocked in tests, and read-only smoke-verified on October 24, 2026 against the explicit public Stripe example board; it still requires explicit permitted board-token and employer-name configuration.
- Jooble adapter: implemented against the documented regional REST API and mocked in tests; no credentialed live call was made because no key or quota approval is configured.
- Lever adapter: implemented against the documented public XML postings feed, mocked in tests, and read-only smoke-verified on October 24, 2026 against the explicit public Voleon example site; it still requires explicit permitted public site and employer-name configuration.
- Ashby adapter: implemented against the public job-board response, mocked in tests, and read-only smoke-verified on October 24, 2026 against the explicit public OpenAI example board; it requires explicit permitted board-name and employer-name configuration and drops unpublished (`isListed: false`) records.
- Demo fixture adapter: implemented for local development and tests, explicitly labelled as demo data.

Adzuna references checked for this implementation:

- API search documentation: <https://developer.adzuna.com/docs/search>
- API overview: <https://developer.adzuna.com/overview>
- Terms of service: <https://developer.adzuna.com/docs/terms_of_service>

The Adzuna terms permit personal job search and require attribution/linking. Commercial or ongoing product use may require written permission or a licence. The application preserves the original URL, displays source attribution, keeps credentials server-side, and does not auto-apply.

## Known blockers and operational notes

- A live Adzuna account, quota, and licence/permission decision are deployment-owner responsibilities; no credentials are committed or configured here.
- Jooble keys are regional and the documented free REST API quota is finite; configure country/key and regional base URL deliberately rather than reusing one key across countries.
- Greenhouse board tokens and Lever site names are intentionally not guessed or bundled; the deployment owner must identify permitted employer boards.
- Ashby board names are intentionally not guessed or bundled; use `verify_job_board` with an explicit public board URL before adding them to server configuration.
- Celery/Redis automation is now implemented but remains opt-in through `JOB_DISCOVERY_ENABLED`. `scheduled_job_sync` calls the global sync service once per configured provider, then queues bounded recommendation rebuilding. It does not fetch once per user.
- `JobProviderSync` records provider status and counts. Stale expiration is provider-scoped and occurs only after a complete successful provider cycle; failed or partial runs do not expire listings.
- Existing local filesystem resume storage remains the default development backend and a production gap until a durable backend is configured.
- Optional durable private resume storage is supported through the Django storage abstraction and `django-storages`; production must configure a durable backend before enabling background matching.
- Email notifications remain intentionally unimplemented because the repository has SMTP settings but no notification preferences or delivery-tracking subsystem.
