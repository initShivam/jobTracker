# Intelligent Job Matching Engine --- AI Agent Implementation Plan

**Project:** Django Job Application Tracker\
**Goal:** Discover relevant jobs from permitted sources for India and
worldwide remote roles, rank them against the user's existing
resume/profile, explain each match, and link to the original application
page.

## Instructions to the coding agent

1.  Read this file fully before coding.
2.  Inspect the repository, `git status --short`, models, migrations,
    resume services, URLs, views, templates, tests, authentication, and
    Celery/Redis configuration.
3.  Preserve all uncommitted user changes. Never reset, clean, stash, or
    overwrite user work.
4.  Do not duplicate existing models/services. Reuse the existing Resume
    Analyzer pipeline where appropriate.
5.  Record the current test baseline before changes. Keep Resume
    Analyzer working.
6.  Work in small phases; run focused tests after each phase and report
    exact commands/results.
7.  Never hard-code secrets or expose provider keys in frontend
    code/logs.
8.  Do not scrape job sites in violation of terms or access
    restrictions.
9.  Do not auto-apply for jobs. MVP should open the original
    job/application URL.
10. Do not run destructive Git/database commands without explicit
    approval.
11. If provider credentials, licences, or terms are unclear, document
    the blocker and continue with another permitted source or mocked
    adapter. Never pretend mocked data is live.

## 1. Product requirements

Users should be able to: - Browse ranked job matches for India and
worldwide remote roles. - Set target roles, location/country,
remote/hybrid/onsite, experience level, job type, optional salary, and
excluded terms. - Reuse their existing saved resume/profile without
uploading it again. - See match score, explanation, matched skills,
missing skills, and unverified requirements. - Filter and paginate
results, save jobs, and open the original application page. - Understand
that a score estimates relevance; it does not guarantee eligibility or
hiring.

Target roles may include Python Developer, Data Analyst, AI/ML Engineer,
internships, fresher, and entry-level positions. Do not hard-code these
as the only roles.

## 2. Phase 0 --- inspect before editing

Inspect at minimum: - `applications/models.py`, `views.py`, `urls.py` -
`applications/services/` and resume-related modules - resume/profile
models, forms, templates, and navigation - existing application tracking
and saved-job functionality - `applications/tests.py` and related
tests - `job_tracker/settings.py`, dependency files, `.env.example` -
existing Celery/Redis tasks and deployment setup

Write a short audit note with reusable components, auth patterns,
current test command/baseline, background-job setup, and blockers. Do
not start by creating all proposed files blindly.

## 3. Job source strategy and compliance

Use provider adapters behind a common interface. Potential sources to
evaluate: - **Adzuna** --- verify current API access, quota,
attribution, caching, and commercial-use terms. - **Jooble** --- verify
API key, quota, attribution, and usage terms. - **Remotive** --- follow
current API rules, attribution, linking, and display restrictions. -
**Greenhouse** --- use appropriate public employer job-board endpoints
only after checking terms. - **Lever** --- use appropriate public
employer postings endpoints only after checking terms. - **Himalayas,
Remote OK, Jobicy, other feeds/company career pages** --- add only after
reviewing current documentation and reuse rules.

Do not scrape LinkedIn, Indeed, Naukri, or similar sites without
authorization. Use an approved API/partner feed if available, otherwise
provide a search link/redirect.

Public accessibility does not mean unlimited redistribution or
commercial reuse. For every source document its documentation URL,
credentials/approval, quota, attribution/link requirements,
cache/retention rules, permitted purpose, commercial-use status, and
date checked.

Start with **one source the project owner can lawfully access** plus
permitted company career boards. Add sources incrementally. If no live
provider is available, use fixtures only in development and label them
clearly as demo data.

Possible environment variable names (add only for implemented
providers):

``` env
ADZUNA_APP_ID=
ADZUNA_APP_KEY=
JOOBLE_API_KEY=
JOB_SYNC_ENABLED=false
JOB_SYNC_INTERVAL_HOURS=6
```

Keep secrets in environment configuration. Update `.env.example` with
empty placeholders, never commit `.env`.

## 4. Architecture

``` text
Existing profile/resume
        -> preferences
        -> permitted source adapters
        -> normalization/validation
        -> deduplication/freshness
        -> job requirement extraction
        -> deterministic evidence-based matching
        -> ranked recommendations
        -> Job Matches UI
        -> original application URL
```

Possible service structure (adapt to repository conventions):

``` text
applications/services/job_discovery/
    base.py
    adapters/
    normalize.py
    deduplicate.py
    freshness.py
    requirements.py
    matching.py
    ranking.py
    sync.py
```

Only create what the next implementation phase needs.

## 5. Data model design

Inspect existing models first; reuse or extend equivalents.

### JobPosting

Suggested fields: title, company name, description, location, country
(optional), remote/work mode, employment type, experience level,
nullable salary range/currency, validated original URL, source name,
source job ID, source URL, description fingerprint, posted date,
first-seen/last-seen timestamps, expiry, active flag, created/updated
timestamps.

Add a uniqueness constraint on `(source_name, source_job_id)` when IDs
are stable. Never deduplicate solely by title.

### JobSkillRequirement (optional)

Job, normalized skill, original skill label, requirement type
(required/preferred/mentioned/unknown), and optional short evidence
excerpt.

### JobRecommendation

User/candidate, job, score 0--100, score version, score breakdown,
matched skills, missing skills, unverified requirements, explanation,
calculated timestamp. Add candidate+job uniqueness if stored.
Recalculate when score version changes.

### JobSourceSync (optional)

Source, start/end time, status, counts, safe error code/message, next
retry. Never store secrets in errors.

Reuse existing saved-job/application models if available. Review
migrations before applying them; never drop/reset the database.

## 6. Candidate profile and preferences

Use existing profile/resume extraction and analysis data where possible.
Do not require a second resume upload when a usable saved resume exists.

Preferences may include target roles, countries/locations,
India/worldwide remote, work mode, experience level, employment type,
optional salary, and excluded terms. Use explicit user preferences
first, reliable profile evidence second, and conservative defaults last.
Never fabricate unknown profile details.

## 7. Matching and ranking

Use deterministic, testable scoring for the MVP; an LLM must not be the
source of truth for the numeric score. Reuse existing skill aliases and
resume matching services where appropriate. Explanations must refer to
actual resume/profile and job-description evidence.

Avoid: - `Java` matching `JavaScript` by substring - treating unknown
requirements as definitely missing - inflating scores to make results
look better - ranking a job highly when a hard requirement clearly
disqualifies the candidate

Initial score hypothesis (validate and document before finalizing): -
Required skills: 50% - Preferred skills: 15% - Relevant experience:
15% - Project relevance: 10% - Education/certification fit: 10%

Define each component, missing-data normalization, and hard-requirement
handling. Ensure breakdown values add up consistently to the final
score.

Illustrative response:

``` json
{
  "score": 78,
  "score_version": "v1",
  "matched_skills": ["Python", "SQL"],
  "missing_skills": ["Docker"],
  "unverified_requirements": ["2 years of experience"],
  "breakdown": {
    "required_skills": 42,
    "preferred_skills": 12,
    "experience": 10,
    "projects": 8,
    "education": 6
  },
  "explanation": "Python and SQL requirements are supported by the available resume evidence; Docker was not found."
}
```

The example is illustrative, not a target score. Scores must be
mathematically consistent with actual logic.

Defer embeddings/LLM ranking until a deterministic baseline exists and
is evaluated on manually reviewed examples. Semantic matching may
supplement evidence, not silently replace it.

## 8. Deduplication, freshness, reliability

Deduplicate in layers: 1. Provider + stable provider ID. 2.
Canonicalized original URL. 3. Conservative normalized
company/title/location/description fingerprint.

Retain source attribution and original URL. If duplicates come from
multiple sources, preserve source associations where possible.

-   Update `last_seen_at` only on successful provider observations.
-   Expire jobs using reliable source signals or a documented
    conservative policy.
-   Do not deactivate all jobs when a provider request fails.
-   Respect provider rate limits, set HTTP timeouts, and use bounded
    exponential backoff for transient errors.
-   Do not retry permanent authentication/permission errors
    indefinitely.
-   A failing provider must not hide results from successful providers.
-   Cache only when provider terms allow it.
-   Do not make an external request on every page view.

## 9. Background sync and performance

Inspect existing Celery/Redis first and reuse it if suitable. Initially,
a management command or manual refresh may be enough. Add scheduled sync
only after one adapter works and tests pass. A 4--6 hour interval is
only a starting point and must obey provider quotas/terms. Add
pagination and useful database indexes; avoid unbounded sync on every
request.

## 10. API and UI

Follow existing project URL, authentication, and styling conventions.
Possible endpoints (adapt and avoid duplicates): - `GET /api/jobs/` ---
active jobs with filters - `GET /api/jobs/recommended/` --- current
user's ranked matches - `GET /api/jobs/<id>/match-details/` --- score
breakdown/evidence - `POST /api/jobs/<id>/save/` --- save/unsave -
`GET/PATCH /api/job-preferences/` --- read/update preferences -
`POST /api/jobs/refresh/` --- controlled refresh if permitted

Every private endpoint must require authentication and enforce
ownership. Validate external URLs. Keep provider keys server-side. Use
pagination and bounded filters.

Job Matches page should show title, company, location, work mode, job
type, experience level, posted/freshness information, source
attribution, score, explanation, matched/missing/unverified skills,
Save, and **View original job / Apply**. Add loading, empty, error, and
partial-provider-failure states. Clearly label demo data. The Apply
button opens the original site; it does not submit an application.

## 11. Test requirements

Use mocked HTTP responses in standard tests; the test suite must not
require the internet or real API credentials. Real-provider tests should
be opt-in.

Test: - valid, empty, malformed, partial provider responses - timeout,
rate limit, auth failure, pagination - attribution and original URL
retention - stable-ID/URL/fingerprint deduplication -
similar-but-different jobs remain distinct - strong/partial/weak
matches - required vs preferred skills and aliases - Java/JavaScript
false-positive prevention - unknown vs missing evidence - missing
experience/education - score range and breakdown consistency - hard
requirements and score-version changes - authentication and cross-user
data access - secret redaction, URL validation, pagination limits -
expired jobs, saved jobs, provider partial failure - Resume Analyzer
regression tests

## 12. Phases and acceptance criteria

**Phase 0 --- audit:** repository report, baseline tests, reuse plan.\
Done when current structure, test command, and blockers are known.

**Phase 1 --- schema/contract:** minimal model changes, reviewed
migration, normalized provider contract.\
Done when migration and model tests pass without duplicate models.

**Phase 2 --- first permitted provider:** adapter, configuration docs,
mocked tests, source attribution.\
Done when normalization works and original URLs are retained.

**Phase 3 --- dedup/freshness:** stable IDs, canonical URLs,
conservative fingerprints, active/expiry logic.\
Done when repeated sync creates no duplicates and provider failure does
not deactivate valid jobs.

**Phase 4 --- matching:** connect resume/profile evidence to job
requirements; deterministic score and explanation.\
Done when score tests pass and outputs are repeatable and explainable.

**Phase 5 --- API/UI:** authenticated endpoints, filters, pagination,
Job Matches page, saved state, original links.\
Done when empty/loading/error states work and private data is isolated
by user.

**Phase 6 --- more sources/sync:** add approved adapters and optional
Celery scheduling.\
Done when quotas are respected, errors isolated, and sync status
visible.

**Phase 7 --- quality:** review labelled examples and improve ranking
based on measured results.\
Done when score changes have regression tests and a documented
comparison.

## 13. Exact recommended execution order

1.  Audit repository and capture baseline test results.
2.  Identify reusable profile, resume, matching, application, and
    saved-job models.
3.  Propose minimal model/API changes before editing.
4.  Build the normalized adapter contract and tests.
5.  Integrate one permitted source, not all sources at once.
6.  Add deduplication and freshness.
7.  Add deterministic matching and evidence explanations.
8.  Add authenticated API endpoints.
9.  Build Job Matches UI/navigation.
10. Add save and redirect-to-original-application behavior.
11. Add optional background sync and more permitted sources.
12. Run focused tests, relevant full tests, and Django checks.
13. Review diff for unrelated changes, secrets, migration risks, and
    Resume Analyzer regressions.
14. Report implementation, exact tests/results, migration status,
    required environment variable names, provider limitations, and next
    step.

## 14. Required progress report

After every phase, report: - Implemented files and behavior - Exact test
commands and pass/fail outcomes - Migrations created/applied - New
environment variable names only (never secret values) - Provider state:
mocked, configured, or live-tested - Known blockers and next smallest
step

Do not call the feature complete if only models, mock data, or UI
placeholders exist.

## Final principle

Prefer accurate listings, lawful source access, transparent evidence,
privacy, and maintainable code over a large number of unverified jobs or
artificially high match scores.
