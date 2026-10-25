# Job discovery provider notes

## Adzuna

- Adapter: `applications/services/job_discovery/adapters/adzuna.py`
- Provider setting: `JOB_DISCOVERY_PROVIDER=adzuna`
- Credentials: `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` (server environment only)
- Documentation: <https://developer.adzuna.com/docs/search>
- Terms: <https://developer.adzuna.com/docs/terms_of_service>
- Access and response shape checked 2026-10-23 against the provider overview and search documentation: an `app_id` and `app_key` are required, the search endpoint is paginated, and responses include a `results` list with a redirect URL, title, company, location, description, dates, and optional salary fields.
- Access limits: the provider says free keys are intended for evaluation and account-specific limits can change. The application bounds pages, page size, request timeout, and retries temporary errors with a configured backoff; it does not make a request on page view.
- Permitted use checked 2026-10-23: personal job search, publishing Adzuna listings, personal/academic research, and evaluation are described in the API terms. Commercial or ongoing product use may require a written licence after the stated trial period. Deployment owner approval is required before enabling this source for ongoing production use.
- Attribution: the terms require the displayed phrase “Adzuna” to be linked to <https://www.adzuna.co.uk/> (and specify a minimum displayed label size for ads). The Job Matches card uses a prominent linked Adzuna source label and retains the source link/original redirect destination.
- Caching and retention: the documentation reviewed does not state a general cache/retention window. The application stores normalized records for manual and scheduled matching; confirm provider permission and retention requirements with Adzuna before production or commercial use.
- Request policy: bounded pages, configured timeout, no request on page view, and safe handling for timeout/rate-limit/auth failures. No automatic application submission is performed.
- State: adapter, normalization, deduplication, and mocked HTTP tests are implemented; **no live credentials or live API call were used in development validation**. The provider is not claimed as live in this repository.

## Greenhouse

- Adapter: `applications/services/job_discovery/adapters/greenhouse.py`
- Configuration: `GREENHOUSE_BOARD_TOKENS=board_token:Employer name,...` (server environment only)
- Documentation checked 2026-10-24: Greenhouse's public Job Board API exposes unauthenticated GET job-board data, including `content=true` descriptions and `absolute_url` links. The adapter uses only `GET /v1/boards/{board_token}/jobs?content=true` and never calls the application-submission endpoint.
- Permission boundary: only board tokens explicitly supplied by the deployment owner are queried. No board discovery or scraping is performed.
- State: mocked adapter tests plus a read-only live verification smoke on October 24, 2026 against the explicit public Stripe example board (`stripe`). That example smoke does not validate any deployment's board configuration or credentials.

## Jooble

- Adapter: `applications/services/job_discovery/adapters/jooble.py`
- Configuration: `JOOBLE_API_KEY` with `JOOBLE_API_COUNTRY`, or `JOOBLE_API_KEYS=country:key,...`; use `JOOBLE_API_BASE_URLS=country:https://regional.jooble.../api,...` when querying multiple regional domains (server environment only)
- Documentation checked 2026-10-24: Jooble documents `POST https://jooble.org/api/{api_key}`, the JSON search body, the `jobs` response shape, country-specific keys, and a 500-request lifetime free-plan limit. The adapter requires a key for the requested country and bounds page size and timeout.
- State: mocked adapter tests only; no Jooble key, quota approval, or credentialed live request was available.
- Multi-country behavior: Jooble needs a key for each requested country. Missing-key markets are reported and skipped while sync continues with configured markets. At least one `JOB_DISCOVERY_SYNC_ROLES` query is required because Jooble searches by keyword.

## Lever

- Adapter: `applications/services/job_discovery/adapters/lever.py`
- Configuration: `LEVER_SITE_NAMES=site_name:Employer name,...` (server environment only)
- Documentation checked 2026-10-24: Lever documents the public XML job-posting feed for customer boards. The adapter uses only `GET https://api.lever.co/v0/postings/{site}?mode=xml`, preserves the documented `apply_url`, and does not use authenticated candidate or application APIs.
- Permission boundary: only site names explicitly supplied by the deployment owner are queried.
- State: mocked adapter tests plus a read-only live verification smoke on October 24, 2026 against the explicit public Voleon example site (`voleon`), which responded with zero published postings. That does not validate any deployment's site configuration.

## Ashby

- Adapter: `applications/services/job_discovery/adapters/ashby.py`
- Configuration: `ASHBY_JOB_BOARD_NAMES=board_name:Employer name,...` (server environment only)
- The adapter uses Ashby's public job-board response, keeps only published jobs (`isListed` is not false), supports the plain-text/HTML description fallback, and preserves board-scoped source IDs.
- Permission boundary: only explicitly supplied public board names are queried. No company-name guessing or universal board-token discovery is performed.
- State: mocked adapter tests plus a read-only live verification smoke on October 24, 2026 against the explicit public OpenAI example board (`openai`). That does not validate any deployment's board configuration.

## Development fixtures

- Adapter: `applications/services/job_discovery/adapters/fixture.py`
- Provider setting: `JOB_DISCOVERY_PROVIDER=fixture` while `DEBUG=True`
- State: deterministic demo data only. The UI labels it as demo data and the adapter is blocked when `DEBUG=False`.

## Provider selection

- `JOB_DISCOVERY_PROVIDERS` accepts a comma-separated list: `adzuna,greenhouse,jooble,lever`.
- `JOB_DISCOVERY_PROVIDERS` also accepts `ashby`.
- No provider is enabled implicitly. `JOB_DISCOVERY_PROVIDER=fixture` is an explicit development-only choice; `DEBUG=True` alone no longer selects demo data.
- A missing credential or board permission is reported without preventing other configured providers from syncing.

Before a controlled sync, run `python manage.py check_job_discovery_providers`.
This read-only command lists selected providers, whether required setting names
are populated, Jooble key coverage for selected countries, and recent saved
provider-sync counts. It never prints key/token values and makes no external
API requests. “Fully configured” means only that required settings are present;
it does not mean a credential or board has passed a live API check.

For multi-market configuration, set explicit codes in
`JOB_DISCOVERY_SYNC_COUNTRIES` (for example `in||us||gb||ca||au`) and role
queries in `JOB_DISCOVERY_SYNC_ROLES` (separate queries with `||`, up to ten).
Adzuna and Jooble can search broadly but require account credentials and terms
review. Direct ATS adapters require board/site identifiers verified by the
deployment owner; the code does not infer or enumerate them. Greenhouse, Lever,
and Ashby cache each successful board response for one sync cycle, then apply
the selected role and country filters locally.

## Board verification (separate from fetching)

- `python manage.py verify_job_board --url https://boards.greenhouse.io/<explicit-slug> --company "Company"`
- The command performs one read-only verification request and reports the public posting count. It does not write `JobPosting` rows or configure a provider.
- Use the equivalent `jobs.lever.co/<site>` or `jobs.ashbyhq.com/<board>` public URL for those ATSs. This is verification of a supplied candidate, not universal company-board discovery; Greenhouse board tokens must still be identified and permitted by the deployment owner.

## Optional deterministic prefilter

The authoritative sync remains `applications.services.job_discovery.sync`. An optional fetch-time gate in `filtering.py` can apply reference-style title regex, location/remote, and freshness checks before persistence. It is disabled when the related `JOB_DISCOVERY_*` settings are empty, so existing preference-based recommendation behavior is unchanged.

## Automatic synchronization

- Celery application: `job_tracker/celery.py`
- Tasks: `applications/tasks.py`
- Audit model: `JobProviderSync`
- Automatic requests are disabled unless `JOB_DISCOVERY_ENABLED=True`.
- Celery Beat schedules `applications.tasks.scheduled_job_sync` using `JOB_DISCOVERY_SCHEDULE_HOURS`.
- A shared cache lock prevents overlapping scheduled and manual refreshes when Redis-backed caching is configured.
- Temporary provider timeouts, rate limits, and 5xx responses receive up to `JOB_PROVIDER_MAX_RETRIES` retries with exponential backoff bounded by `JOB_PROVIDER_RETRY_BACKOFF_SECONDS`; permanent errors are not retried.
- Recommendations are rebuilt after a provider cycle creates or updates listings, including partial cycles, in bounded user batches using the existing resume matcher.
- Provider-scoped expiration runs only after a complete successful provider synchronization; provider failures preserve existing active listings.

## JobHunt source project integration

The source project's implemented ATS parsers are Greenhouse, Lever, and Ashby.
The Django application already has these provider adapters, plus Adzuna and
Jooble, so the standalone parsers were audited but not copied. The Django
adapters use deployment-configured board identifiers and the existing
provider-neutral `JobRecord` contract.

JobHunt's YAML filters, JSON `seen.json` store, CSV export, keyword demo score,
two-stage LLM screen/draft, and SMTP digest remain source-project features.
Their compatible value is covered by the existing Django prefilter,
relational deduplication and application models, deterministic evidence-based
matcher, and in-app Job Matches page. No email or second AI dependency is
needed for job discovery or recommendations.

The source project's company slugs are examples rather than an approved live
configuration. Select and verify each board before adding it to
`GREENHOUSE_BOARD_TOKENS`, `LEVER_SITE_NAMES`, or `ASHBY_JOB_BOARD_NAMES`.

## Explicitly not implemented

LinkedIn, Indeed, Naukri, and other restricted sites are not scraped. No automatic application submission is implemented; the “View original / Apply” action opens the retained provider URL.
