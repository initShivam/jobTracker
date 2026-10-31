# Automatic job discovery and recommendations

The Django application has one authoritative provider pipeline:

```text
Celery Beat
  -> applications.tasks.scheduled_job_sync
  -> applications.services.job_discovery.sync.sync_global_postings
  -> provider adapters (one request scope per provider cycle)
  -> normalize, deduplicate, and upsert JobPosting rows
  -> provider-scoped stale expiration after successful sync only
  -> applications.tasks.rebuild_all_recommendations
  -> existing resume matcher and JobRecommendation rows
```

The system never submits applications. It only discovers, filters, scores, and
links users to the original provider URL.

## Required services

- Django web process.
- PostgreSQL in production (the project already supports it).
- Redis for the Celery broker/result backend and shared task locks.
- One Celery worker.
- One Celery Beat scheduler.

Automatic provider requests are disabled unless `JOB_DISCOVERY_ENABLED=True`.

## Environment configuration

Start from `.env.example`. The important settings are:

```env
JOB_DISCOVERY_ENABLED=True
JOB_DISCOVERY_SCHEDULE_HOURS=24
JOB_DISCOVERY_SYNC_ROLES=python developer||backend engineer
JOB_DISCOVERY_SYNC_COUNTRIES=us||in
JOB_DISCOVERY_SYNC_MAX_PAGES=1
JOB_DISCOVERY_SYNC_PAGE_SIZE=25
JOB_DISCOVERY_STALE_AFTER_HOURS=72
JOB_PROVIDER_TIMEOUT_SECONDS=15
JOB_PROVIDER_MAX_RETRIES=1
JOB_PROVIDER_RETRY_BACKOFF_SECONDS=1
JOB_RECOMMENDATIONS_ENABLED=True
JOB_RECOMMENDATION_BATCH_SIZE=100

CELERY_BROKER_URL=redis://redis-host:6379/0
CELERY_RESULT_BACKEND=redis://redis-host:6379/1

# Required for shared locks with multiple web/worker processes.
CACHE_BACKEND=django.core.cache.backends.redis.RedisCache
CACHE_LOCATION=redis://redis-host:6379/2
```

Configure only providers for which you have valid credentials or explicitly
verified public board/site identifiers. Provider selection does not discover
company ATS boards: Greenhouse, Lever, and Ashby still need real, verified
board/site entries. Never guess board tokens.

For broad multi-market searches, use credentialed aggregators where your
account and terms permit them, and add direct ATS boards only when verified.
After obtaining real credentials and verifying board identifiers, the settings
can follow this shape:

```env
JOB_DISCOVERY_ENABLED=True
JOB_DISCOVERY_PROVIDERS=adzuna,jooble,greenhouse,lever,ashby
ADZUNA_APP_ID=<value-issued-by-adzuna>
ADZUNA_APP_KEY=<value-issued-by-adzuna>
JOOBLE_API_KEYS=in:<india-key>,us:<us-key>,gb:<uk-key>,ca:<canada-key>,au:<australia-key>
JOB_DISCOVERY_SYNC_ROLES=python developer||data analyst||ai engineer||machine learning engineer
JOB_DISCOVERY_SYNC_COUNTRIES=in||us||gb||ca||au
GREENHOUSE_BOARD_TOKENS=<verified-board>:<Company name>
LEVER_SITE_NAMES=<verified-site>:<Company name>
ASHBY_JOB_BOARD_NAMES=<verified-board>:<Company name>
```

The angle-bracket values are instructions to replace with values issued by a
provider or verified by the deployment owner; they are not working credentials
or board names. Remove providers with missing credentials/boards from
`JOB_DISCOVERY_PROVIDERS`. Jooble needs a key for every selected country and at
least one role query. A missing Jooble country key is reported and that market
is skipped while other configured countries continue. Global role queries are
sent to each provider (Adzuna `what`, Jooble `keywords`, and local
title/description/location filtering for ATS feeds). Keep the scope bounded.

Run the read-only configuration report before a sync:

```powershell
python manage.py check_job_discovery_providers
```

The report lists selected providers, required setting names that are
missing/present, Jooble key coverage, and the latest saved sync counts. It does
not make provider requests or reveal credential values. “Fully configured”
means only that required settings are present; it does not prove that a
credential, quota, board name, or live provider response has been validated.

## Worker and scheduler commands

Run these from the repository root with the project environment activated:

```powershell
celery -A job_tracker worker --loglevel=INFO --pool=solo
celery -A job_tracker beat --loglevel=INFO
```

`--pool=solo` is convenient for local Windows development. Use the default
Celery worker pool in a Linux production container unless the deployment
requires another choice.

The Beat schedule is created only when `JOB_DISCOVERY_ENABLED=True`. The
default interval is 24 hours and is controlled by
`JOB_DISCOVERY_SCHEDULE_HOURS`.

## Listing freshness and closure

`last_seen_at` records the most recent successful observation of the listing
from any retained source. A provider listing is deactivated only after a
complete successful global sync confirms that its source has not been seen
for `JOB_DISCOVERY_STALE_AFTER_HOURS` (72 hours by default), and no other
source attribution for the same posting is fresh. A provider-supplied
`expires_at` is also honored. The cutoff is strict: a record exactly on the
cutoff remains active until a later successful sync.

With the default 24-hour Beat interval and successful runs, a missing listing
can remain active for roughly 72–96 hours after its last observation, plus
provider/task runtime. A failed or partial run does not close jobs. If
successful synchronization stops, or only the provider-scoped manual command
is used, the database `is_active` flag can remain true indefinitely; clients
must read `last_seen_at` and must not interpret `is_active` as independent
employer verification. The API explicitly returns
`employer_status_verified=false`.

## Manual commands

Run one global synchronization without waiting for Beat:

```powershell
python manage.py sync_job_postings --max-pages 1 --page-size 25
```

For one manual development run when Redis is not running, opt into the
process-local cache from PowerShell. The same cache lock is still acquired, but
LocMemCache only coordinates this Django process; keep RedisCache for the web
server, Celery workers, and Beat. `DEBUG=True` is required and production
settings reject this option:

```powershell
$env:JOB_DISCOVERY_USE_LOCAL_CACHE = "True"
$env:GREENHOUSE_BOARD_TOKENS = "stripe:Stripe"
$env:JOB_DISCOVERY_SYNC_COUNTRIES = "us"
python manage.py sync_job_postings --provider greenhouse --max-pages 1 --page-size 25
Remove-Item Env:JOB_DISCOVERY_USE_LOCAL_CACHE
Remove-Item Env:GREENHOUSE_BOARD_TOKENS
Remove-Item Env:JOB_DISCOVERY_SYNC_COUNTRIES
```

Configure `GREENHOUSE_BOARD_TOKENS` as comma-separated
`board_token:Employer name` entries. For a one-off board override, set
`stripe:Stripe` is a valid board/company entry, and the sample uses the U.S.
country filter. Replace these values with an explicitly selected board and
country as needed. These process-scoped overrides do not change the project's
saved `.env` configuration.

Run a provider-board verification without writing job rows:

```powershell
python manage.py verify_job_board --url https://boards.greenhouse.io/<slug> --company "Company"
```

Run the Celery tasks directly for a local smoke test:

```powershell
python manage.py shell -c "from applications.tasks import scheduled_job_sync; print(scheduled_job_sync.run())"
python manage.py shell -c "from applications.tasks import rebuild_all_recommendations; print(rebuild_all_recommendations.run())"
python manage.py shell -c "from applications.tasks import expire_stale_job_postings; print(expire_stale_job_postings.run())"
```

These direct task calls execute synchronously in the current process; they do
not prove that a worker or Beat process is running.

## Synchronization safety

Each provider run is recorded in `JobProviderSync` with:

- cycle ID;
- provider name;
- running/succeeded/partial/failed status;
- fetched, created, updated, rejected, and expired counts;
- bounded safe error messages;
- start and completion timestamps.

Provider requests happen outside long database transactions. Each individual
job upsert remains transactional.

Provider-scoped expiration is performed only after a complete successful
provider cycle. A timeout, authentication failure, rate limit, malformed
response, or partial provider run does not expire existing listings.
Temporary timeout, rate-limit, and server errors receive a bounded number of
provider request retries with exponential backoff. Permanent configuration or
invalid-response errors are returned without retrying.

Recommendation rebuilding is queued after a cycle that creates or updates
listings, including a partial provider cycle. This ensures jobs saved before a
later provider failure can still appear in the in-app Job Matches section.

The shared cache lock prevents scheduled and manual synchronizations from
running concurrently. Configure Redis-backed caching in production; the local
memory cache is only suitable for single-process development.

## Recommendations

Recommendation rebuilding is global and user-scoped:

1. Provider jobs are synchronized once for the application.
2. Eligible active users are processed in `JOB_RECOMMENDATION_BATCH_SIZE` chunks.
3. Existing resume snapshots are reused when current.
4. A saved profile resume is parsed only when its snapshot is missing or stale.
5. Existing preference filtering and deterministic scoring are reused.
6. Recommendation rows are updated idempotently through the existing unique
   `(user, posting)` constraint.

Users without accessible resume evidence are skipped and logged safely. One
user's resume or preferences are never used for another user's scores.

## JobHunt source project crosswalk

The former standalone JobHunt source contains Greenhouse, Lever, and Ashby
public-board parsers, a title/location/age prefilter, an LLM screening and
drafting pipeline, a JSON seen store, a CSV tracker, and an optional SMTP HTML
digest. The Django application already provides integrated adapters for those
three boards (plus Adzuna and Jooble), optional deterministic provider filters,
normalized database persistence, user preferences, evidence-aware resume
matching, saved jobs, application tracking, authenticated APIs, and a
database-backed Job Matches UI. Those implementations are reused; the
standalone JSON store, CLI, duplicate scorer, and email-first workflow are not
part of the web app's runtime.

To configure a source project's public board in the Django app, verify and
configure it explicitly on the server. Examples:

```env
JOB_DISCOVERY_PROVIDERS=greenhouse,lever,ashby
GREENHOUSE_BOARD_TOKENS=board_token:Employer name
LEVER_SITE_NAMES=site_name:Employer name
ASHBY_JOB_BOARD_NAMES=board_name:Employer name
```

Use only boards the deployment owner has selected and is permitted to query.
The example company list in the source project is not automatically enabled;
verify current board names and provider terms before adding them. No source
project module or data file is required at runtime.

## Resume storage

The default local backend remains available for development:

```env
PRIVATE_RESUME_STORAGE_BACKEND=django.core.files.storage.FileSystemStorage
```

Production deployments should configure a durable private backend, for
example an S3/R2-compatible `django-storages` backend:

```env
PRIVATE_RESUME_STORAGE_BACKEND=storages.backends.s3.S3Storage
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_STORAGE_BUCKET_NAME=...
AWS_S3_ENDPOINT_URL=https://<r2-endpoint>
AWS_S3_REGION_NAME=auto
```

The custom private storage wrapper deliberately refuses to generate public
resume URLs. Existing authenticated download views continue to open files
through Django storage.

If production keeps the local filesystem backend, Django emits a deployment
warning because container restarts can remove resumes and make background
matching unavailable.

## Notifications

Email delivery settings already exist for the application, but there is no
existing notification preference and delivery-tracking model. Automatic job
suggestion success does not depend on email. A digest should only be added
after notification preferences, deduplication, delivery tracking, and retry
semantics are defined; no second email subsystem is introduced here.

## Disabling automation

Set:

```env
JOB_DISCOVERY_ENABLED=False
```

Then stop the Celery worker and Beat processes. Manual refresh and the existing
management command remain available when providers are explicitly configured.
