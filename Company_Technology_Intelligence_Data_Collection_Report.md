# Company Technology Intelligence System

## Data Sources, Extraction Methods, Integration Workflow, and Storage Plan

**Project:** Job Tracker\
**Document type:** Technical research and implementation overview\
**Status:** Proposed design; implementation has not yet started.

## 1. Objective

The proposed Company Technology Intelligence System will extend the
existing Job Tracker. The current Job Tracker discovers vacancies based
on a user's resume, skills, or preferred role. The new module will
independently collect publicly available evidence about technologies
associated with each discovered company.

The research must not depend on the user's preferred skill. If a user
searches for Python Developer jobs and a matching company has public
evidence of using Java, Go, or another technology instead of Python, the
company profile should still show those technologies when reliable
evidence is available.

Keep four concepts separate:

1.  **Company-wide technology information:** Technologies publicly
    evidenced across products, engineering teams, repositories,
    technical publications, or web properties.
2.  **Department/team-level information:** Technologies associated with
    a particular team when the source identifies that context.
3.  **Job-specific requirements:** Technologies explicitly requested in
    an individual vacancy.
4.  **User compatibility:** How the user's skills compare with a
    particular vacancy.

A technology found in one job description or repository must not
automatically be presented as a technology used by every team in the
company.

## 2. Information to Collect

  Category                Examples
  ----------------------- ----------------------------------------------
  Programming languages   Python, Java, Go, C++, JavaScript, PHP
  Frontend                React, Angular, Vue.js
  Backend/frameworks      Django, Flask, FastAPI, Spring Boot, Node.js
  Databases/storage       PostgreSQL, MySQL, MongoDB, Redis
  Cloud                   AWS, Microsoft Azure, Google Cloud
  DevOps/infrastructure   Docker, Kubernetes, Jenkins, Terraform
  AI/ML                   TensorFlow, PyTorch, Scikit-learn
  Data engineering        Apache Spark, Kafka, Airflow
  Mobile                  Kotlin, Swift, Flutter
  Development tools       Git, GitHub, Jira, Linux
  Architecture/APIs       Microservices, REST, GraphQL

For every finding, store the company and domain, technology and
category, source platform and URL, supporting evidence, evidence type,
related team/product/job if known, confidence label, collection date,
last-verified date, and extraction method.

## 3. Data Sources: What, How, and Why

### 3.1 Official company website

**What it provides:** Public product information, technical
documentation, developer resources, platform descriptions, and links to
engineering publications.

**Collection process:** 1. Identify the official company domain. 2.
Locate public technical, developer, product, and architecture pages. 3.
Fetch permitted pages using HTTP requests. 4. Parse text and metadata
with Python tools such as `requests` and `BeautifulSoup`. 5. Extract
technology mentions with the surrounding text and page URL. 6. Classify
whether the page describes internal use, a product capability, or merely
product support.

**Why:** It is a primary source controlled by the company.

**Limitation:** A company website rarely publishes a complete inventory
of internal technologies.

### 3.2 Official engineering blogs and technical publications

**What they provide:** Architecture decisions, production engineering
stories, infrastructure descriptions, migrations, and technology
adoption details.

**Collection process:** 1. Locate the official engineering blog. 2.
Discover articles through RSS feeds, sitemaps, or public article pages.
3. Fetch and parse relevant articles. 4. Extract technology names with
the sentences or paragraphs that mention them. 5. Store the article URL,
publication date, and engineering context. 6. Assess relevance and
confidence.

**Why:** Engineering articles can provide stronger evidence of
technologies actually used by teams than marketing pages.

**Limitation:** An article may describe an old system, one team, an
experiment, or a migration. Preserve its date and context.

### 3.3 GitHub organization and public repositories

**What it provides:** Public repositories, repository descriptions,
programming-language statistics, dependency files, configuration, and
development activity.

**Collection process:** 1. Identify the company's official GitHub
organization or verified public repositories. 2. Use the GitHub REST API
where possible. 3. Retrieve public repository metadata and language
statistics. 4. Inspect relevant files such as `requirements.txt`,
`pyproject.toml`, `package.json`, `pom.xml`, `go.mod`, `Cargo.toml`,
Dockerfiles, and workflow files. 5. Extract languages, frameworks,
libraries, and tooling. 6. Store the repository URL and exact supporting
evidence.

**Why:** Public repositories provide structured, machine-readable
evidence.

**Limitation:** Public repositories do not represent private production
systems or the entire company. Filter or label forks, archived projects,
demos, and third-party repositories.

**Preferred method:** GitHub API first; permitted page parsing only when
the API does not expose the required public information.

### 3.4 Job descriptions and company career pages

**What they provide:** Technologies required or preferred for specific
roles, teams, and departments.

**Collection process:** 1. Reuse job records already discovered by the
Job Tracker. 2. Extract the full job description and structured fields.
3. Run technology recognition over the description. 4. Separate required
skills from preferred skills. 5. Link findings to the exact job, role,
department, and job URL. 6. Aggregate across vacancies without treating
one vacancy as proof of company-wide adoption.

**Why:** Job descriptions reveal current hiring needs and technologies
associated with particular teams.

**Limitation:** They describe role requirements, not necessarily the
entire company's technology stack.

### 3.5 StackShare

**What it provides:** Community-reported technology stacks associated
with companies or products.

**Collection process:** 1. Search for the company or product. 2. Check
the attribution and context of each listed technology. 3. Collect
information only through permitted access methods. 4. Store the page URL
and label the result as community-reported. 5. Compare it with official
sources.

**Why:** It can provide additional leads when official engineering
information is limited.

**Limitation:** Community submissions can be incomplete, outdated, or
inaccurate. Do not assume an unrestricted free API exists; verify
current access terms before automating collection.

### 3.6 BuiltWith

**What it provides:** Technologies detectable on public-facing websites,
such as analytics, CMS, hosting indicators, and frontend-related
technologies.

**Collection process:** 1. Submit the company's public domain through an
available BuiltWith interface or authorized API plan. 2. Retrieve only
data allowed by that access method. 3. Map detected technologies to
internal categories. 4. Store the domain, result, source, and retrieval
date. 5. Label findings as website-detected.

**Why:** It helps identify technologies powering the public website.

**Limitation:** It does not reveal the complete internal backend, data,
or infrastructure stack. API access may require a paid plan; verify
current terms before selecting it for a zero-cost implementation.

### 3.7 Wappalyzer

**What it provides:** Detectable website technologies, including
frameworks, analytics, CMS platforms, and selected infrastructure
signals.

**Collection process:** 1. Identify the official company domain. 2. Use
an authorized Wappalyzer API, extension, or other permitted method. 3.
Retrieve detected technologies and available details. 4. Store the
domain and detection timestamp. 5. Label results as website-detected,
not company-wide confirmed technologies.

**Why:** It provides another signal about technologies visible on public
web properties.

**Limitation:** Detection is limited to what the website exposes. API
usage may be quota-limited or paid.

### 3.8 Technical documentation and developer portals

**What they provide:** SDKs, supported languages, API integrations,
libraries, deployment options, and platform-specific details.

**Collection process:** 1. Locate official documentation and developer
portals. 2. Use public APIs, sitemaps, documentation indexes, or
permitted page parsing. 3. Extract technology references and their
context. 4. Distinguish "supports/integrates with" from "uses
internally." 5. Save the documentation URL and evidence.

**Why:** It provides detailed technical information, especially for
companies publishing developer platforms.

**Limitation:** A product supporting Python does not prove that the
company uses Python internally.

## 4. API vs. Web Scraping

Use a source-by-source approach rather than forcing every platform into
one extraction method.

  -----------------------------------------------------------------------
  Source                  Preferred method        Reason
  ----------------------- ----------------------- -----------------------
  GitHub                  Official REST API       Structured repository
                                                  and language data

  Existing job providers  Existing API/provider   Avoid collecting the
                          integration             same jobs again

  Official company pages  HTTP requests +         Public page content
                          BeautifulSoup, where    
                          permitted               

  Engineering blogs       RSS, sitemap, or        Article discovery and
                          permitted page parsing  evidence

  Technical documentation Official API, sitemap,  Technical details
                          or permitted parsing    

  StackShare              Authorized API or       Community-reported
                          permitted access        stack

  BuiltWith               Authorized API or       Website technology
                          permitted access        detection

  Wappalyzer              Authorized API or       Website technology
                          permitted access        detection
  -----------------------------------------------------------------------

An API is not automatically free, and a public webpage is not
automatically permission to scrape it at scale. Check current terms,
rate limits, robots instructions where applicable, and data-use
restrictions. Do not bypass logins, CAPTCHAs, paywalls, or access
controls.

## 5. End-to-End Workflow

``` text
JOB TRACKER
    |
    v
JOB SEARCH RESULTS
    |
    v
IDENTIFY COMPANY (name + official domain)
    |
    v
COMPANY INTELLIGENCE QUEUE
    |
    v
SOURCE DISCOVERY
    |
    +--> Official website --> HTTP parsing
    |
    +--> GitHub -----------> GitHub API
    |
    +--> Engineering blog -> RSS / permitted parsing
    |
    +--> Job descriptions -> Existing job records
    |
    +--> StackShare -------> Authorized / permitted access
    |
    +--> BuiltWith --------> Authorized API / access
    |
    +--> Wappalyzer -------> Authorized API / access
    |
    v
RAW EVIDENCE STORAGE
    |
    v
TECHNOLOGY EXTRACTION
    |
    v
NORMALIZATION + DEDUPLICATION
    |
    v
CATEGORY CLASSIFICATION
    |
    v
SOURCE / EVIDENCE VALIDATION
    |
    v
CONFIDENCE ASSESSMENT
    |
    v
POSTGRESQL DATABASE
    |
    v
DJANGO API
    |
    v
REACT COMPANY PROFILE
    |
    v
TECH STACK + JOBS + APPLICATION TRACKING
```

## 6. How Raw Data Becomes Structured Data

Example source statement:

> "Our payments platform uses Go services, Kafka for event streaming,
> and PostgreSQL for transactional storage."

The pipeline should: 1. Save the article URL and relevant source text.
2. Detect `Go`, `Kafka`, and `PostgreSQL`. 3. Normalize and classify
them: - Go --- Programming Language - Kafka --- Data Engineering /
Messaging - PostgreSQL --- Database 4. Associate the evidence with the
company and, if known, the payments team. 5. Store the article date and
collection date. 6. Assign a confidence label based on source authority,
clarity, and recency. 7. Avoid claiming that every department uses these
technologies.

A technology dictionary and rules can support the first version. NLP can
improve recognition later. An LLM is optional and must not invent
evidence or source URLs.

## 7. Proposed Database Design

The existing PostgreSQL database can be extended. Exact model names and
migrations must be checked against the current codebase before
implementation.

  ---------------------------------------------------------------------------
  Table                    Purpose                 Example fields
  ------------------------ ----------------------- --------------------------
  `companies`              One record per company  `id`, `name`, `domain`,
                                                   `website`

  `technologies`           Canonical technology    `id`, `name`, `category`
                           catalog                 

  `company_technologies`   Technology-to-company   `company_id`,
                           relationship            `technology_id`,
                                                   `confidence`, `status`

  `technology_evidence`    Evidence behind each    `company_technology_id`,
                           finding                 `source_url`,
                                                   `evidence_text`,
                                                   `source_type`,
                                                   `collected_at`

  `jobs`                   Existing vacancy        Existing job fields and
                           records                 company relationship

  `job_technologies`       Technologies required   `job_id`, `technology_id`,
                           by a vacancy            `is_required`

  `data_sources`           Source configuration    `name`, `source_type`,
                                                   `terms_url`, `enabled`

  `research_runs`          Collection history and  `company_id`,
                           errors                  `started_at`,
                                                   `completed_at`, `status`
  ---------------------------------------------------------------------------

Keep evidence separate because one company may be associated with the
same technology through several sources. This preserves provenance and
allows outdated findings to be reviewed.

The `technologies` table should contain one canonical record per
technology. Aliases such as `JS` and `JavaScript` should map to the same
canonical record. Use foreign keys instead of repeatedly storing
free-text technology names.

## 8. Evidence Labels and Confidence

  -----------------------------------------------------------------------
  Evidence label          Meaning                 Example
  ----------------------- ----------------------- -----------------------
  Officially stated       Company explicitly      Official engineering
                          describes use in an     article
                          engineering context     

  Repository-derived      Relevant evidence in a  Official GitHub
                          public company          organization repository
                          repository              

  Job-derived             Vacancy requests the    Current developer job
                          technology              description

  Community-reported      Third-party community   StackShare entry
                          profile lists it        

  Website-detected        Detection tool          Wappalyzer or BuiltWith
                          identifies it on the    
                          public domain           
  -----------------------------------------------------------------------

A numerical confidence score should follow documented rules for source
authority, evidence clarity, recency, and independent corroboration. Do
not present it as a statistically validated probability unless it has
been calibrated.

## 9. Integration With the Existing Job Tracker

The two engines should remain independent.

### Job Matching Engine

-   Reads the user's resume and preferences.
-   Finds relevant vacancies.
-   Calculates job-to-user compatibility.
-   Stores job-specific requirements.

### Company Intelligence Engine

-   Receives company identity and official domain.
-   Checks whether a company profile already exists.
-   Collects evidence from configured sources.
-   Extracts and classifies technologies independently of user skills.
-   Updates the company's technology profile.

### Unified company profile

The frontend can show: 1. Company overview 2. Available technology stack
3. Evidence and source links 4. Department/team information where
supported 5. Current vacancies 6. Job-specific requirements 7. User
skill compatibility 8. Last researched and last updated dates

A company can have a technology profile even when no vacancy matches the
user's preferred role, provided public evidence exists.

## 10. Caching and Refresh

Do not research the same company from scratch on every job search.

1.  Normalize the company domain and look up its profile.
2.  If a sufficiently recent profile exists, return cached data.
3.  If the profile is missing or stale, queue a research task.
4.  Fetch from enabled sources in the background.
5.  Save new evidence and update technology relationships.
6.  Preserve useful evidence history.
7.  Show the last successful research date and source failures.

Use a configurable refresh interval and provide manual refresh. Celery
and Redis can handle background research tasks if already available in
the project; they are not mandatory for the first small prototype.

## 11. Cost-Optimized Strategy

Start with: - Existing Python/Django backend - Existing PostgreSQL
database - GitHub public API within its current free limits - Public
company websites and engineering blogs, accessed responsibly - Public
RSS feeds and sitemaps - BeautifulSoup for permitted static-page
parsing - A maintained technology dictionary - Existing React frontend

Treat these as optional until access terms and pricing are verified: -
BuiltWith API - Wappalyzer API - Paid StackShare access or other
commercial data services - Paid LLM APIs - Commercial job-data APIs

"Free to access" does not mean unlimited, guaranteed, or permitted for
every automated use. Record provider limits and handle source failures
gracefully. Do not make a critical dependency on a service whose free
access is uncertain.

## 12. Implementation Phases

### Phase 1 --- Source and company research

-   Confirm existing job providers and company fields.
-   Define official company-domain identification.
-   Manually test sources on five sample companies.
-   Record evidence quality, access method, restrictions, and gaps.

### Phase 2 --- Database and evidence model

-   Review existing Django models.
-   Design company-technology and evidence relationships.
-   Add canonical technology categories and aliases.
-   Add migrations and uniqueness constraints.

### Phase 3 --- First extraction integrations

-   Reuse existing job descriptions.
-   Integrate GitHub API.
-   Parse selected official engineering blogs and public pages where
    permitted.
-   Add extraction and normalization.

### Phase 4 --- Aggregation and verification

-   Merge evidence across sources.
-   Deduplicate technologies.
-   Label evidence types.
-   Calculate transparent confidence levels.
-   Preserve URLs and dates.

### Phase 5 --- Background refresh

-   Add caching and stale-profile checks.
-   Add background tasks if required.
-   Record failures and retry safely.
-   Add manual refresh.

### Phase 6 --- Frontend integration and testing

-   Build the company technology profile.
-   Separate company-wide evidence from job-specific requirements.
-   Test companies with different technology stacks.
-   Test missing data, conflicting evidence, duplicates, and stale
    sources.

## 13. Limitations and Risks

1.  No source reveals everything; complete internal technology
    inventories are usually private.
2.  Company identity can be ambiguous because of subsidiaries, brands,
    and similar names.
3.  "Supports Python" is not the same as "uses Python internally."
4.  Public repositories are partial evidence, not a complete production
    inventory.
5.  Job descriptions are role-specific, not company-wide declarations.
6.  Third-party listings may be outdated.
7.  Scraping has operational and legal constraints; respect terms, rate
    limits, robots instructions where applicable, and access controls.
8.  Free API quotas, pricing, and availability can change.

## 14. Recommended Architecture

Use a source-adapter architecture: - Each platform has its own
adapter. - Each adapter returns a common evidence format. - A shared
pipeline normalizes and classifies technologies. - An evidence layer
records where every finding came from. - An aggregation service builds
the company profile. - PostgreSQL stores companies, technologies,
evidence, and relationships. - Background jobs refresh stale profiles. -
Django APIs expose the profile to the existing React frontend.

This makes it possible to add, replace, or disable a source without
rewriting the entire Company Intelligence Engine.

## 15. Summary and Current Status

The system will not scrape one website and claim to know a company's
complete technology stack. It will collect evidence from official
company websites, engineering publications, public GitHub repositories,
job descriptions, technical documentation, and selected third-party
technology platforms.

Each source will be used only for the type of information it can
reasonably support. Data will be collected through APIs, RSS feeds, or
permitted web parsing; converted into a common format; classified and
deduplicated; and stored in PostgreSQL with source URLs, evidence,
confidence labels, and timestamps.

The Company Technology Intelligence Engine will remain independent of
the user's preferred job role and will work alongside the existing Job
Matching Engine.

**Current status:** This is a proposed research and implementation plan.
It does not claim that these integrations have already been implemented
or that technology data has already been collected from the listed
companies.
