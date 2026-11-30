# Comprehensive Module-Wise Technical Documentation

---

## Module 1: User Authentication & Account Management

### 1.1 Architectural Overview
The Authentication module handles identity lifecycle management, session persistence, password security, candidate profile metadata, and secure resume document storage. It combines Django's core authentication framework (`django.contrib.auth`) with custom models and views to provide strict tenant isolation.

### 1.2 Subcomponents & Workflows
* **Registration (`RegisterView` in `accounts/views.py`):**
  * Implemented as a `CreateView` using `RegisterForm` extending `UserCreationForm`.
  * Enforces password complexity (minimum 8 characters, non-numeric, diverse characters).
  * Automatically provisions an associated `Profile` record via database post-save signals or form handling.
  * Auto-authenticates the candidate upon successful account creation and redirects to the main dashboard.
* **Authentication & Session Lifecycle (`UserLoginView`, `UserLogoutView`):**
  * `UserLoginView`: Validates candidate credentials against Django's authentication backends; establishes a cryptographically signed HTTP-only session cookie (`sessionid`).
  * `UserLogoutView`: Hardened to accept **POST requests exclusively** (`http_method_names = ["post"]`), explicitly rejecting GET requests with `HttpResponseNotAllowed(["POST"])` to protect against CSRF logout injection attacks.
* **Password Management:**
  * Implements `UserPasswordChangeView` for authenticated session-based password rotation.
  * Standard Django password reset flow via time-limited, cryptographic tokens (`uidb64` + `token`), disallowing token reuse once consumed.
* **Candidate Profile & Document Vault (`ProfileView`, `Profile` model in `accounts/models.py`):**
  * Stores comprehensive candidate metadata: `headline`, `bio`, `phone_number`, `date_of_birth`, `address`, `linkedin`, `github`, `portfolio`, `other_links` (JSON array).
  * Resume storage handled via `PrivateAnalysisStorage`, ensuring resumes are written to an unindexed, protected file system location or secure object storage.
* **Bi-Directional Profile Resume Import (`ProfileResumeImportView`, `ProfileResumeImportConfirmView`):**
  * Extracts candidate information (skills, headline, bio, experience) from uploaded resumes via Groq LLM parsing.
  * Presents an interactive confirmation screen allowing candidates to review and cherry-pick extracted fields before committing updates to their persistent `Profile`.

---

## Module 2: Dashboard & Pipeline Analytics

### 2.1 Overview & Metrics Aggregation
The dashboard serves as the central operational command center for the candidate, providing a high-level summary of active job search velocity, status distributions, upcoming interviews, and pending actions.

```mermaid
graph TD
    A[User Request GET /dashboard/] --> B(DashboardView)
    B --> C{Query User JobApplications}
    C --> D[Count by Status: Applied, Interview, Offer, Rejected]
    C --> E[Aggregate Upcoming Interviews next 14 days]
    C --> F[Calculate Response Rate: Non-Applied / Total]
    C --> G[Fetch Active Email Sync Status & Pending Reviews]
    D & E & F & G --> H[Assemble Dashboard Context]
    H --> I[Render dashboard.html via Tailwind + Alpine]
```

### 2.2 Mathematical Calculation Logic
The `DashboardView` (`applications/views.py`) calculates key performance indicators across the user's dataset:
1. **Total Applications ($N_{\text{total}}$):**
   $$N_{\text{total}} = \text{Count}(\text{JobApplication where user} = u)$$
2. **Status Breakdown:**
   * **Active Pipeline:** Applications in `Applied`, `Viewed`, `Shortlisted`, `Assessment`, `HR Round`, `Technical Round`, or `Interview`.
   * **Interviews Scheduled:** Applications where `interview_date \ge \text{today}` or status is in `['Interview', 'HR Round', 'Technical Round']`.
   * **Offers Received:** Applications in status `Offer` or `Accepted`.
   * **Rejections / Withdrawals:** Applications in status `Rejected` or `Withdrawn`.
3. **Response Rate Metric ($R$):**
   $$R = \left( \frac{N_{\text{active}} - N_{\text{Applied}}}{N_{\text{total}}} \right) \times 100\%$$
   Measures the percentage of submitted applications that elicited an explicit recruiter reaction or status change.
4. **Email Action Alerts:** Surfaces unresolved items from `EmailReviewItem` where user input is required to map incoming correspondence to ambiguous applications.

---

## Module 3: Job Application Management (Core Tracking Engine)

### 3.1 Model Architecture (`JobApplication` in `applications/models.py`)
The `JobApplication` model encapsulates every facet of an individual job hunt endeavor:
* **Core Identifiers:** `user` (FK to `User`), `company` (CharField), `role` (CharField).
* **Application Status (`status`):** Defined by an 11-stage finite state machine:
  * `Applied`: Initial confirmation or submission receipt.
  * `Viewed`: Application opened or reviewed by recruiter.
  * `Shortlisted`: Application passed initial screening.
  * `Assessment`: Take-home exam, coding assessment, or cognitive evaluation.
  * `Interview`: General interview scheduled.
  * `HR Round`: Recruiter screen or culture fit conversation.
  * `Technical Round`: System design, coding, or domain deep dive.
  * `Offer`: Official employment offer extended.
  * `Accepted`: Candidate accepted employment offer.
  * `Rejected`: Requisition filled or candidate disqualified.
  * `Withdrawn`: Candidate voluntarily exited hiring pipeline.
* **Application Source (`application_source`):** `LinkedIn`, `Indeed`, `Naukri`, `Referral`, `Company Website`, `Other`.
* **Chronological Milestones:** `applied_date`, `deadline`, `interview_date`, `follow_up_date`, `created_at`, `updated_at`.
* **Compensation & Location:** `salary` (Decimal/CharField), `location` (City/Remote), `employment_type`.
* **Contact & Reference Metadata:** `recruiter_name`, `recruiter_email`, `job_link`, `notes`, `resume` (FK or attached file).

### 3.2 View Architecture & Operations
* `ApplicationListView`: Displays paginated tabular and card views, featuring search filters (company, role, status, date ranges) and sort ordering.
* `ApplicationCreateView`: Multi-field submission form supporting custom resume uploads or reusing existing profile resumes.
* `ApplicationDetailView`: Comprehensive overview displaying company info, recruiter contacts, timeline history, attached resume download, and audit logs of linked email events.
* `ApplicationUpdateView` & `ApplicationDeleteView`: Full modification and deletion operations secured by tenant authorization checks.

---

## Module 4: Intelligent Job Discovery Engine

### 4.1 System Purpose & Provider Integrations
The Job Discovery Engine continuously scans, ingests, standardizes, and indexes public job postings from global hiring platforms and Applicant Tracking Systems.

```mermaid
flowchart LR
    subgraph Providers [Public Job APIs]
        GH[Greenhouse API]
        LV[Lever API]
        AS[Ashby API]
        JB[Jooble API]
        AD[Adzuna API]
    end

    subgraph Adapter_Layer [Adapter & Normalizer Layer]
        Orch[Provider Sync Orchestrator]
        Norm[Standardizer & Country Mapper]
        Dedup[SHA-256 Fingerprinter]
    end

    subgraph Persistence [PostgreSQL Registry]
        JP[(JobPosting Table)]
        JPS[(JobPostingSource Table)]
    end

    Providers --> Orch --> Norm --> Dedup --> Persistence
```

### 4.2 Multi-Provider Adapter Architecture
Located under `applications/services/job_discovery/adapters/`:
1. **Greenhouse Adapter (`GreenhouseAdapter`):** Ingests public requisitions from designated company career boards (e.g., `boards-api.greenhouse.io/v1/boards/{company}/jobs`).
2. **Lever Adapter (`LeverAdapter`):** Fetches structured postings from `api.lever.co/v0/postings/{company}`.
3. **Ashby Adapter (`AshbyAdapter`):** Queries Ashby's public board endpoints (`api.ashbyhq.com/posting-api/job-board/{company}`).
4. **Jooble Adapter (`JoobleAdapter`):** Queries Jooble's search API using structured query parameters and geographic filters.
5. **Adzuna Adapter (`AdzunaAdapter`):** Interacts with Adzuna's regional search API, retrieving salary bands, employment types, and descriptions.

### 4.3 Deduplication & Data Normalization
Implemented in `applications/services/job_discovery/normalize.py` and `deduplicate.py`:
* **Fingerprint Generation:** Generates a canonical SHA-256 hash using normalized strings of `lowercase(company_name) + lowercase(job_title) + cleaned(description)`.
* **Cross-Board Deduplication:** If the same job is advertised across both Greenhouse and Adzuna, the system associates secondary links with the primary `JobPosting` through the `JobPostingSource` model, preventing duplicate records in the candidate feed.
* **Country & Currency Normalization:** Maps diverse currency symbols (`$`, `€`, `₹`, `GBP`) to standardized ISO 4217 codes (`USD`, `EUR`, `INR`, `GBP`).

---

## Module 5: 5-Pillar Recommendation & Matching Engine

### 5.1 Matching Architecture & Scoring Formula
The Job Matching Service (`applications/services/job_discovery/matching.py`) evaluates candidate resume evidence against ingested job skill requirements using a multi-pillar weighted scoring algorithm:

$$\text{Composite Score} = (0.50 \times S_{\text{req}}) + (0.15 \times S_{\text{pref}}) + (0.15 \times S_{\text{exp}}) + (0.10 \times S_{\text{proj}}) + (0.10 \times S_{\text{edu}})$$

| Pillar | Weight | Evaluation Criteria |
| :--- | :---: | :--- |
| **Required Skills ($S_{\text{req}}$)** | **50%** | Exact and semantic overlap between candidate resume skills and mandatory job requirements. |
| **Preferred Skills ($S_{\text{pref}}$)** | **15%** | Matches against nice-to-have technologies, tooling, and secondary frameworks. |
| **Experience ($S_{\text{exp}}$)** | **15%** | Candidate verifiable years of experience versus minimum years requested in job posting. |
| **Projects ($S_{\text{proj}}$)** | **10%** | Demonstration of required tools or domain problems in candidate project descriptions. |
| **Education ($S_{\text{edu}}$)** | **10%** | Alignment with degree level requirements (Bachelors, Masters, PhD, or equivalent experience). |

### 5.2 Deterministic Hard Disqualifiers
Before computing composite weights, the matching engine executes hard disqualification filters (`hard_disqualified = True`):
1. **Location & Work Mode Incompatibility:** If a job requires physical presence in London, UK and candidate preferences strictly mandate "Remote Only - United States", the job is automatically disqualified.
2. **Missing Essential Licensing / Prerequisite:** When a requisition explicitly flags a non-negotiable certification or visa requirement absent from candidate evidence.
3. **Experience Floor Gap:** If a senior role strictly mandates $\ge 8$ years and candidate has $< 2$ years.

---

## Module 6: Resume Parsing, ATS Scoring & Builder

### 6.1 Resume Parsing & Extraction Pipeline
Located in `applications/services/resume_pipeline.py` and `resume_extractor.py`:
* **Text Extraction:** Supports `.pdf` and `.docx` formats using `pypdf`, `pdfplumber`, or `python-docx`, isolating plain text while stripping corrupted artifacts.
* **LLM Semantic Structuring (`ResumeAnalysisService` with Groq Cloud):**
  * Feeds raw resume text and job description into Groq's high-throughput LLM (`openai/gpt-oss-120b`).
  * Enforces JSON Mode output schema:
    ```json
    {
      "parsed_skills": ["Python", "Django", "PostgreSQL", "Docker", "AWS"],
      "experience_years": 4.5,
      "education_level": "Bachelor of Science in Computer Science",
      "matching_skills": ["Python", "Django", "PostgreSQL"],
      "missing_skills": ["Kubernetes", "GraphQL"],
      "match_score": 82,
      "improvement_suggestions": [
        "Quantify project impact with metrics",
        "Highlight container orchestration experience"
      ],
      "final_verdict": "STRONG_MATCH"
    }
    ```

### 6.2 ATS Optimization & Interactive Builder
* **ATS Compatibility Scoring:** Evaluates document parseability, standard section headings (`Work Experience`, `Education`, `Technical Skills`), keyword density, and bullet point action-verb strength.
* **Resume Builder Subsystem (`Resume` model in `applications/models.py`):**
  * Allows candidates to author structured, ATS-compliant resumes directly within the application.
  * Stores modular JSON content (`contact_info`, `summary`, `experience_blocks`, `education_blocks`, `skills_categorized`).
  * Enables version branching (`parent` self-referential foreign key) to tailor resumes for specific job requisitions.
  * Integrated AI suggestion endpoint (`resume_ai_suggest_view`) that suggests bullet point rewrites using Google/STAR impact formulas.

---

## Module 7: Smart Email Integration & Gmail Sync

### 7.1 Architecture & Google OAuth Flow
Located under `email_integration/`:
* **OAuth 2.0 Web Flow (`GmailConnectView`, `GmailCallbackView`):**
  * Requests minimal read-only scope: `https://www.googleapis.com/auth/gmail.readonly`.
  * Generates a cryptographically random `state` token cached in user session to prevent login CSRF and state manipulation.
  * In exchange for authorization code, acquires access token and long-lived refresh token.
* **Token Security (`TokenManager`):**
  * Refresh token is encrypted before persistence using Fernet symmetric encryption (`cryptography.fernet`).
  * On API invocation, decrypted in memory and refreshed automatically via Google's token endpoint when expired.

### 7.2 Two-Stage Classification Architecture
```mermaid
flowchart TD
    Email[Raw Email Ingested] --> S1{Stage 1: Pre-Filter}
    S1 -->|Known Non-Job Sender / Spam| Ignored[Mark IGNORED]
    S1 -->|Matches Sender Domain or Keyword| S2{Stage 2: Groq LLM Inference}
    
    subgraph Stage_2_Classification
        S2 -->|llama-3.3-70b-versatile| JSON[Structured Extraction]
    end
    
    JSON --> Match{Event Type?}
    Match -->|APPLICATION_SUBMITTED| AppSubmit[Process Submission]
    Match -->|INTERVIEW_INVITATION| Interview[Update to Interview]
    Match -->|REJECTION| Rejection[Update to Rejected]
    Match -->|OFFER_EXTENDED| Offer[Update to Offer]
    Match -->|UNKNOWN| Review[Send to EmailReviewItem Queue]
```

1. **Stage 1: Rule-Based Pre-Filter (`RuleBasedClassifier`):**
   * Inspects sender domain against known recruitment systems: `jobs-noreply@linkedin.com`, `indeed.com`, `greenhouse.io`, `lever.co`, `smartrecruiters.com`, `workday.com`.
   * Evaluates subject patterns: *"Your application was sent to..."*, *"Thank you for applying..."*, *"Invitation to interview..."*, *"Update on your application..."*.
2. **Stage 2: Generative LLM Classification (`JobDataExtractor` with Groq):**
   * Invokes `llama-3.3-70b-versatile` with complete email body context.
   * Extracts normalized company name, target role title, event classification, and confidence score ($0.0 \dots 1.0$).
3. **Application Matcher & Status Progression (`ApplicationMatcher`, `StatusMapper`):**
   * Correlates extracted company and role against existing `JobApplication` records.
   * **Monotonic State Progression Safety:** Ensures states only advance logically. For instance:
     $$\text{Applied} \longrightarrow \text{Interview} \longrightarrow \text{Offer}$$
     A delayed or re-delivered "Application Received" email will never downgrade an application currently in `Interview` status.
4. **Human-in-the-Loop Review Queue (`EmailReviewItem`):**
   * If confidence falls below configured threshold ($< 0.70$) or multiple applications match the company, the event is routed to the candidate's review queue for single-click confirmation.

---

## Module 8: Company Technology Intelligence Engine

### 8.1 Module Purpose & Reconnaissance Lifecycle
The Company Intelligence Engine (`applications/services/company_intelligence/`) gathers deep technical footprints on companies to empower candidates during interviews and job evaluation.

```mermaid
graph TD
    A[Company Entity: Name + Domain] --> B(Research Pipeline Orchestrator)
    B --> C[GitHub Adapter: Scan Repos, Tech Stacks, Topics]
    B --> D[Engineering Blog Adapter: Scan RSS / Articles]
    B --> E[Job Description Adapter: Scan Historic Postings]
    B --> F[Wikidata Adapter: Structured Knowledge Graph]
    
    C & D & E & F --> G[Technology Normalizer & Canonical Dictionary]
    G --> H[Evidence Accumulator]
    H --> I[Confidence Scoring Engine with Time Decay]
    I --> J[(CompanyTechnology Table)]
    I --> K[(TechnologyEvidence Table)]
```

### 8.2 Adapters & Discovery Sources
1. **GitHub Adapter (`adapters/github.py`):** Queries GitHub API for the company's verified organization. Analyzes public repositories, primary languages, dependency files (`package.json`, `requirements.txt`, `pom.xml`, `go.mod`), and repository topics.
2. **Engineering Blog Adapter (`adapters/engineering_blog.py`):** Scans company engineering blogs for technical keywords and architecture teardowns.
3. **Job Description Evidence (`adapters/job_description.py`):** Analyzes historical skill requirements across all ingested job postings for that company.
4. **Wikidata & OpenCorporates (`adapters/wikidata.py`, `adapters/opencorporates.py`):** Fetches official headquarters, industry classifications, parent entities, and founding dates.

### 8.3 Confidence Calculation & Freshness Decay
Confidence is calculated dynamically based on source authority and temporal decay:
$$C_{\text{final}} = \min \left( 1.0, \sum_{i=1}^{n} w_i \times e^{-\lambda (t - t_i)} \right)$$
* Where $w_i$ is source weight (GitHub code: 0.9, Job description: 0.7, Blog post: 0.6, Keyword mention: 0.3).
* $\lambda$ represents the decay constant, gradually lowering confidence for technologies observed years prior without recent corroboration.
