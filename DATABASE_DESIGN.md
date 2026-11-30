# Comprehensive Database Design & Schema Specification

---

## 1. Relational Architecture & Entity-Relationship Model

The Job Tracker relational persistence layer is designed in 3rd Normal Form (3NF) to guarantee referential integrity, eliminate data anomalies, and enforce tenant isolation. Built on top of PostgreSQL, it pairs standard relational tables with native PostgreSQL `JSONField` columns for polymorphic payloads (e.g., raw provider responses, structured resume sections, and technology evidence).

```mermaid
erDiagram
    User ||--o| Profile : "has one"
    User ||--o{ JobApplication : "tracks"
    User ||--o{ Resume : "authors"
    User ||--o{ ResumeAnalysis : "submits"
    User ||--o{ JobPreference : "configures"
    User ||--o{ CandidateResumeSnapshot : "generates"
    User ||--o{ JobRecommendation : "receives"
    User ||--o{ SavedJob : "bookmarks"
    User ||--o| EmailAccount : "connects"
    User ||--o{ EmailReviewItem : "resolves"

    JobApplication ||--o{ ResumeAnalysis : "referenced by"
    JobApplication ||--o{ JobApplicationEmailEvent : "logs events"
    JobApplication ||--o{ EmailReviewItem : "candidate match"

    JobPosting ||--o{ JobPostingSource : "aggregates"
    JobPosting ||--o{ JobSkillRequirement : "requires"
    JobPosting ||--o{ JobRecommendation : "scored against"
    JobPosting ||--o{ SavedJob : "saved as"
    JobPosting ||--o{ JobTechnology : "links"
    JobPosting ||--o{ ResumeAnalysis : "evaluated by"

    Company ||--o{ CompanyTechnology : "utilizes"
    Company ||--o{ ResearchRun : "researched in"
    Company ||--o{ CompanySourceRecord : "originates from"
    Company ||--o{ CompanyFact : "describes"

    Technology ||--o{ CompanyTechnology : "categorized as"
    Technology ||--o{ JobTechnology : "required in"

    CompanyTechnology ||--o{ TechnologyEvidence : "substantiated by"

    EmailAccount ||--o{ ProcessedEmail : "ingests"
    ProcessedEmail ||--o{ JobApplicationEmailEvent : "triggers"
    ProcessedEmail ||--o{ EmailReviewItem : "quarantined into"
```

---

## 2. Exhaustive Data Dictionary & Schema Definitions

### 2.1 User Identity & Profile (`accounts` App)

#### Table: `auth_user` (Django Core)
* `id` (INTEGER, Primary Key, Auto-Increment)
* `username` (VARCHAR(150), Unique, Not Null)
* `email` (VARCHAR(254), Not Null)
* `password` (VARCHAR(128), Not Null) - Argon2 / PBKDF2 hashed
* `first_name` (VARCHAR(150))
* `last_name` (VARCHAR(150))
* `is_active` (BOOLEAN, Default: True)
* `date_joined` (TIMESTAMPTZ, Not Null)

#### Table: `accounts_profile`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, One-to-One with `auth_user`, CASCADE, Unique, Not Null)
* `profile_picture` (VARCHAR(100), Nullable) - Path to avatar image
* `resume` (VARCHAR(100), Blank Allowed) - Path in private document storage
* `headline` (VARCHAR(200), Blank Allowed) - Candidate headline (e.g. "Senior Python Engineer")
* `bio` (TEXT, Blank Allowed) - Professional narrative summary
* `phone_number` (VARCHAR(15), Blank Allowed)
* `date_of_birth` (DATE, Nullable)
* `address` (TEXT, Blank Allowed)
* `linkedin` (VARCHAR(200), URL format, Blank Allowed)
* `github` (VARCHAR(200), URL format, Blank Allowed)
* `portfolio` (VARCHAR(200), URL format, Blank Allowed)
* `other_links` (JSONB, Default: `[]`) - List of additional personal/portfolio links
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

---

### 2.2 Core Application Tracking & ATS Evaluation (`applications` App)

#### Table: `applications_jobapplication`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Indexed, Not Null)
* `company` (VARCHAR(255), Not Null)
* `role` (VARCHAR(255), Not Null)
* `employment_type` (VARCHAR(50), Blank Allowed) - Full-time, Contract, Internship
* `status` (VARCHAR(50), Not Null, Indexed) - Choices: `Applied`, `Viewed`, `Shortlisted`, `Assessment`, `Interview`, `HR Round`, `Technical Round`, `Offer`, `Accepted`, `Rejected`, `Withdrawn`
* `salary` (VARCHAR(100), Blank Allowed)
* `location` (VARCHAR(255), Blank Allowed)
* `job_link` (TEXT, Blank Allowed) - Direct URL to job posting
* `application_source` (VARCHAR(50), Default: `'Other'`) - `LinkedIn`, `Indeed`, `Naukri`, `Referral`, `Company Website`, `Other`
* `applied_date` (DATE, Not Null, Indexed)
* `deadline` (DATE, Nullable)
* `interview_date` (TIMESTAMPTZ, Nullable)
* `follow_up_date` (DATE, Nullable)
* `recruiter_name` (VARCHAR(255), Blank Allowed)
* `recruiter_email` (VARCHAR(254), Blank Allowed)
* `notes` (TEXT, Blank Allowed)
* `resume` (VARCHAR(100), Nullable) - Associated resume binary
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_resumeanalysis`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Not Null)
* `source_application_id` (BIGINT, ForeignKey `JobApplication`, SET_NULL, Nullable)
* `source_profile_id` (BIGINT, ForeignKey `Profile`, SET_NULL, Nullable)
* `source_job_id` (BIGINT, ForeignKey `JobPosting`, SET_NULL, Nullable)
* `resume` (VARCHAR(100), Blank Allowed)
* `analysis_type` (VARCHAR(50), Default: `'comprehensive'`)
* `scoring_model_version` (VARCHAR(50), Default: `'v1.0'`)
* `job_description` (TEXT, Blank Allowed)
* `parsed_resume` (JSONB, Default: `{}`) - Skills, experience, education blocks
* `parsed_job` (JSONB, Default: `{}`) - Extracted requirements, criteria
* `match_score` (DECIMAL(5,2), Nullable) - Range: 0.00 to 100.00
* `matching_skills` (JSONB, Default: `[]`) - List of aligned skills
* `missing_skills` (JSONB, Default: `[]`) - Critical skill gaps
* `experience_analysis` (JSONB, Default: `{}`) - Experience alignment breakdown
* `education_analysis` (JSONB, Default: `{}`) - Degree alignment breakdown
* `project_analysis` (JSONB, Default: `{}`) - Technical project alignment
* `score_factors` (JSONB, Default: `{}`) - Mathematical component weights
* `score_confidence` (DECIMAL(3,2), Nullable) - Confidence metric
* `score_status` (VARCHAR(50), Default: `'calculated'`)
* `improvement_suggestions` (JSONB, Default: `[]`) - Actionable bullet rewrites
* `final_verdict` (VARCHAR(50), Blank Allowed) - Match classification
* `status` (VARCHAR(50), Default: `'completed'`) - `pending`, `processing`, `completed`, `failed`
* `error_message` (TEXT, Blank Allowed)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_resume` (Structured Resume Builder)
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Not Null)
* `parent_id` (BIGINT, ForeignKey self-referential `applications_resume`, SET_NULL, Nullable) - Version tree lineage
* `title` (VARCHAR(255), Not Null) - e.g. "Backend Python Resume - FinTech"
* `target_role` (VARCHAR(255), Blank Allowed)
* `template` (VARCHAR(50), Default: `'classic'`) - Styling template choice
* `status` (VARCHAR(50), Default: `'draft'`) - `draft`, `published`, `archived`
* `content` (JSONB, Default: `{}`) - Structured resume sections (contact, experience, education, skills, projects)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

---

### 2.3 Job Discovery, Intelligence & Recommendations (`applications` App)

#### Table: `applications_jobposting`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `title` (VARCHAR(255), Not Null, Indexed)
* `company_name` (VARCHAR(255), Not Null, Indexed)
* `description` (TEXT, Not Null)
* `location` (VARCHAR(255), Blank Allowed)
* `country` (VARCHAR(2), Blank Allowed) - ISO 3166-1 alpha-2 code
* `work_mode` (VARCHAR(50), Blank Allowed) - `remote`, `hybrid`, `onsite`
* `employment_type` (VARCHAR(50), Blank Allowed)
* `experience_level` (VARCHAR(50), Blank Allowed) - `entry`, `mid`, `senior`, `lead`
* `salary_min` (DECIMAL(12,2), Nullable)
* `salary_max` (DECIMAL(12,2), Nullable)
* `salary_currency` (VARCHAR(3), Blank Allowed) - ISO 4217 code
* `original_url` (TEXT, Not Null)
* `canonical_url` (TEXT, Blank Allowed)
* `source_name` (VARCHAR(50), Not Null) - `greenhouse`, `lever`, `ashby`, `jooble`, `adzuna`
* `source_job_id` (VARCHAR(255), Not Null)
* `description_fingerprint` (VARCHAR(64), Not Null, Indexed) - SHA-256 hash for deduplication
* `posted_at` (TIMESTAMPTZ, Nullable)
* `first_seen_at` (TIMESTAMPTZ, Auto Now Add)
* `last_seen_at` (TIMESTAMPTZ, Auto Now)
* `expires_at` (TIMESTAMPTZ, Nullable)
* `is_active` (BOOLEAN, Default: True, Indexed)
* `requirements` (JSONB, Default: `{}`) - Extracted skills & qualification criteria
* `requirements_status` (VARCHAR(50), Default: `'pending'`)
* `requirements_extracted_at` (TIMESTAMPTZ, Nullable)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)
* *Constraints:* `UniqueConstraint(source_name, source_job_id)`

#### Table: `applications_jobpostingsource`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `posting_id` (BIGINT, ForeignKey `JobPosting`, CASCADE, Not Null)
* `source_name` (VARCHAR(50), Not Null)
* `source_job_id` (VARCHAR(255), Not Null)
* `source_url` (TEXT, Not Null)
* `first_seen_at` (TIMESTAMPTZ, Auto Now Add)
* `last_seen_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_jobskillrequirement`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `posting_id` (BIGINT, ForeignKey `JobPosting`, CASCADE, Not Null)
* `normalized_skill` (VARCHAR(100), Not Null, Indexed)
* `original_label` (VARCHAR(150), Not Null)
* `requirement_type` (VARCHAR(50), Default: `'required'`) - `required`, `preferred`
* `evidence_excerpt` (TEXT, Blank Allowed)

#### Table: `applications_jobpreference`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, One-to-One with `auth_user`, CASCADE, Unique, Not Null)
* `target_roles` (JSONB, Default: `[]`)
* `locations` (JSONB, Default: `[]`)
* `countries` (JSONB, Default: `[]`)
* `remote_scope` (VARCHAR(50), Blank Allowed)
* `work_mode` (VARCHAR(50), Blank Allowed)
* `experience_level` (VARCHAR(50), Blank Allowed)
* `employment_types` (JSONB, Default: `[]`)
* `salary_min` (DECIMAL(12,2), Nullable)
* `salary_currency` (VARCHAR(3), Default: `'USD'`)
* `excluded_terms` (JSONB, Default: `[]`)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_candidateresumesnapshot`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, One-to-One with `auth_user`, CASCADE, Unique, Not Null)
* `source_profile_id` (BIGINT, ForeignKey `Profile`, SET_NULL, Nullable)
* `resume_fingerprint` (VARCHAR(64), Not Null)
* `parsed_resume` (JSONB, Default: `{}`)
* `status` (VARCHAR(50), Default: `'ready'`)
* `error_message` (TEXT, Blank Allowed)
* `parsed_at` (TIMESTAMPTZ, Nullable)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_jobrecommendation`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Not Null)
* `posting_id` (BIGINT, ForeignKey `JobPosting`, CASCADE, Not Null)
* `score` (DECIMAL(5,2), Not Null, Indexed) - 0.00 to 100.00
* `score_version` (VARCHAR(50), Default: `'v1.0'`)
* `score_breakdown` (JSONB, Default: `{}`) - Scores for Req, Pref, Exp, Proj, Edu
* `hard_disqualified` (BOOLEAN, Default: False, Indexed)
* `matched_skills` (JSONB, Default: `[]`)
* `missing_skills` (JSONB, Default: `[]`)
* `unverified_requirements` (JSONB, Default: `[]`)
* `explanation` (TEXT, Blank Allowed)
* `calculated_at` (TIMESTAMPTZ, Auto Now)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* *Constraints:* `UniqueConstraint(user_id, posting_id)`

#### Table: `applications_savedjob`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Not Null)
* `posting_id` (BIGINT, ForeignKey `JobPosting`, CASCADE, Not Null)
* `note` (TEXT, Blank Allowed)
* `saved_at` (TIMESTAMPTZ, Auto Now Add)
* *Constraints:* `UniqueConstraint(user_id, posting_id)`

#### Table: `applications_jobprovidersync`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `cycle_id` (VARCHAR(64), Not Null, Indexed)
* `provider_name` (VARCHAR(50), Not Null, Indexed)
* `status` (VARCHAR(50), Default: `'started'`) - `started`, `completed`, `failed`
* `started_at` (TIMESTAMPTZ, Auto Now Add)
* `completed_at` (TIMESTAMPTZ, Nullable)
* `fetched` (INTEGER, Default: 0)
* `created` (INTEGER, Default: 0)
* `updated` (INTEGER, Default: 0)
* `expired` (INTEGER, Default: 0)
* `rejected` (INTEGER, Default: 0)
* `errors` (JSONB, Default: `[]`)

---

### 2.4 Company Technology Intelligence (`applications` App)

#### Table: `applications_company`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `name` (VARCHAR(255), Not Null, Indexed)
* `domain` (VARCHAR(255), Blank Allowed, Indexed)
* `website` (TEXT, Blank Allowed)
* `country` (VARCHAR(2), Blank Allowed)
* `headquarters` (VARCHAR(255), Blank Allowed)
* `industry` (VARCHAR(100), Blank Allowed)
* `identity_status` (VARCHAR(50), Default: `'provisional'`) - `provisional`, `verified`
* `provisional_source` (VARCHAR(100), Blank Allowed)
* `github_org` (VARCHAR(100), Blank Allowed)
* `engineering_blog_url` (TEXT, Blank Allowed)
* `description` (TEXT, Blank Allowed)
* `last_researched_at` (TIMESTAMPTZ, Nullable)
* `first_discovered_at` (TIMESTAMPTZ, Auto Now Add)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `updated_at` (TIMESTAMPTZ, Auto Now)

#### Table: `applications_technology`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `name` (VARCHAR(100), Unique, Not Null)
* `category` (VARCHAR(50), Not Null) - `language`, `framework`, `database`, `cloud`, `devops`, `tool`
* `aliases` (JSONB, Default: `[]`)
* `description` (TEXT, Blank Allowed)
* `created_at` (TIMESTAMPTZ, Auto Now Add)

#### Table: `applications_companytechnology`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `company_id` (BIGINT, ForeignKey `Company`, CASCADE, Not Null)
* `technology_id` (BIGINT, ForeignKey `Technology`, CASCADE, Not Null)
* `evidence_label` (VARCHAR(100), Blank Allowed)
* `confidence` (DECIMAL(3,2), Default: 0.50) - Range: 0.00 to 1.00
* `status` (VARCHAR(50), Default: `'provisional'`) - `verified`, `provisional`, `conflicting`, `deprecated`
* `team_context` (VARCHAR(255), Blank Allowed)
* `first_seen_at` (TIMESTAMPTZ, Auto Now Add)
* `last_verified_at` (TIMESTAMPTZ, Auto Now)
* *Constraints:* `UniqueConstraint(company_id, technology_id)`

#### Table: `applications_technologyevidence`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `company_technology_id` (BIGINT, ForeignKey `CompanyTechnology`, CASCADE, Not Null)
* `source_url` (TEXT, Not Null)
* `evidence_text` (TEXT, Not Null)
* `source_type` (VARCHAR(50), Not Null) - `github`, `engineering_blog`, `job_description`, `website`
* `evidence_label` (VARCHAR(100), Blank Allowed)
* `team_context` (VARCHAR(255), Blank Allowed)
* `source_published_at` (TIMESTAMPTZ, Nullable)
* `collected_at` (TIMESTAMPTZ, Auto Now Add)
* `extraction_method` (VARCHAR(50), Default: `'automated'`)

---

### 2.5 Email Ingestion & Automated Synchronization (`email_integration` App)

#### Table: `email_integration_emailaccount`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, One-to-One with `auth_user`, CASCADE, Unique, Not Null)
* `provider` (VARCHAR(50), Default: `'gmail'`)
* `email_address` (VARCHAR(254), Not Null)
* `encrypted_refresh_token` (TEXT, Not Null) - Fernet-encrypted token bytes
* `granted_scopes` (JSONB, Default: `[]`)
* `is_active` (BOOLEAN, Default: True, Indexed)
* `connected_at` (TIMESTAMPTZ, Auto Now Add)
* `last_synced_at` (TIMESTAMPTZ, Nullable)
* `sync_cursor` (VARCHAR(255), Blank Allowed) - Gmail history ID / timestamp checkpoint
* `last_sync_status` (VARCHAR(50), Default: `'pending'`) - `success`, `failed`, `pending`
* `last_sync_error` (TEXT, Blank Allowed)
* `emails_processed_count` (INTEGER, Default: 0)
* `applications_imported_count` (INTEGER, Default: 0)
* `updates_detected_count` (INTEGER, Default: 0)

#### Table: `email_integration_processedemail`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `email_account_id` (BIGINT, ForeignKey `EmailAccount`, CASCADE, Not Null)
* `provider_message_id` (VARCHAR(255), Not Null, Indexed)
* `provider_thread_id` (VARCHAR(255), Blank Allowed)
* `received_at` (TIMESTAMPTZ, Not Null)
* `sender` (VARCHAR(255), Not Null)
* `subject` (TEXT, Not Null)
* `snippet` (TEXT, Blank Allowed)
* `processing_status` (VARCHAR(50), Default: `'processed'`) - `processed`, `ignored`, `failed`
* `event_type` (VARCHAR(50), Default: `'UNKNOWN'`) - `APPLICATION_SUBMITTED`, `INTERVIEW_INVITATION`, `REJECTION`, `OFFER_EXTENDED`, `ASSESSMENT`, `UNKNOWN`
* `detected_company` (VARCHAR(255), Blank Allowed)
* `detected_role` (VARCHAR(255), Blank Allowed)
* `classification_confidence` (DECIMAL(3,2), Nullable)
* `processing_error` (TEXT, Blank Allowed)
* `processed_at` (TIMESTAMPTZ, Auto Now Add)
* *Constraints:* `UniqueConstraint(email_account_id, provider_message_id)`

#### Table: `email_integration_jobapplicationemailevent`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `application_id` (BIGINT, ForeignKey `JobApplication`, CASCADE, Not Null)
* `processed_email_id` (BIGINT, ForeignKey `ProcessedEmail`, CASCADE, Not Null)
* `event_type` (VARCHAR(50), Not Null)
* `detected_status` (VARCHAR(50), Not Null)
* `event_timestamp` (TIMESTAMPTZ, Not Null)
* `confidence` (DECIMAL(3,2), Not Null)
* `evidence_summary` (TEXT, Blank Allowed)
* `created_at` (TIMESTAMPTZ, Auto Now Add)

#### Table: `email_integration_emailreviewitem`
* `id` (BIGINT, Primary Key, Auto-Increment)
* `user_id` (INTEGER, ForeignKey `auth_user`, CASCADE, Not Null)
* `processed_email_id` (BIGINT, ForeignKey `ProcessedEmail`, CASCADE, Not Null)
* `candidate_application_id` (BIGINT, ForeignKey `JobApplication`, SET_NULL, Nullable)
* `review_reason` (VARCHAR(100), Not Null) - `ambiguous_company`, `low_confidence`, `multiple_matches`
* `extracted_data` (JSONB, Default: `{}`)
* `resolution_status` (VARCHAR(50), Default: `'pending'`) - `pending`, `accepted`, `rejected`, `ignored`
* `resolution_notes` (TEXT, Blank Allowed)
* `created_at` (TIMESTAMPTZ, Auto Now Add)
* `resolved_at` (TIMESTAMPTZ, Nullable)

---

## 3. Database Indexes & Query Optimization Strategy

1. **Foreign Key Lookups:** B-Tree indexes on every ForeignKey (`user_id`, `application_id`, `posting_id`, `company_id`) preventing table scans during join operations.
2. **Filtering Indexes:**
   * `applications_jobapplication(user_id, status)`: Accelerates dashboard counts and status filter queries.
   * `applications_jobapplication(applied_date DESC)`: Speeds up timeline listings.
   * `applications_jobposting(is_active, country)`: Accelerates active candidate feed filtering.
   * `applications_jobrecommendation(user_id, score DESC)`: Fast retrieval of top-ranked recommendations.
3. **Deduplication Constraints:**
   * `(email_account_id, provider_message_id)` UNIQUE: Enforces absolute idempotency in email ingestion.
   * `(source_name, source_job_id)` UNIQUE: Prevents re-inserting the same remote posting from an adapter.
   * `description_fingerprint` INDEX: Enables rapid hash collision detection for deduplicating identical descriptions across different job URLs.
