# System Architecture & Technical Design

---

## 1. High-Level Architectural Overview

The **Job Tracker** is architected as an asynchronous, event-driven multi-tier web application adhering to clean architecture principles. The design separates synchronous request-response lifecycles from resource-intensive asynchronous data ingestion, natural language processing, and external API communication.

```mermaid
flowchart TB
    subgraph Client_Tier [Client / Presentation Tier]
        Browser[Modern Web Browser]
        UI_Templates[Django Dynamic Templates]
        Tailwind[TailwindCSS + Responsive UI]
        Alpine[Alpine.js Reactive Directives]
    end

    subgraph Edge_and_Gateway [Edge & Gateway Tier]
        ReverseProxy[Nginx / Render Edge Routing]
        SSL[TLS Termination & HTTPS]
        StaticEngine[WhiteNoise Static Engine]
    end

    subgraph Application_Tier [Application Server Tier]
        WSGI[Gunicorn Multi-Worker WSGI Process]
        DjangoCore[Django 5.2 Application Core]
        MiddlewareStack[Security, Session, CSRF Middleware]
        ViewLayer[Class-Based & Asynchronous Views]
        ServiceLayer[Domain Services & Business Logic]
        ORM[Django Object-Relational Mapping]
    end

    subgraph Async_Worker_Tier [Asynchronous Distributed Worker Tier]
        CeleryWorkers[Celery Worker Cluster]
        CeleryBeat[Celery Beat Periodic Scheduler]
        EmailSyncQueue[Queue: email_sync]
        JobDiscoveryQueue[Queue: job_discovery]
        DefaultQueue[Queue: default / tasks]
    end

    subgraph State_and_Cache_Tier [In-Memory State & Cache Tier]
        RedisCache[(Redis DB 2: Django App Cache & Locks)]
        RedisBroker[(Redis DB 0: Celery Task Broker)]
        RedisBackend[(Redis DB 1: Celery Result Backend)]
    end

    subgraph Persistence_Tier [Persistent Data Tier]
        Postgres[(PostgreSQL 16 Relational Database)]
        PrivateStorage[(Encrypted Local/S3 Resume Storage)]
    end

    subgraph External_Service_Tier [External API & Cloud Ecosystem]
        GroqCloud[Groq Cloud LLM Inference Engine]
        GoogleOAuth[Google Identity & OAuth 2.0]
        GmailAPI[Google Gmail REST API]
        JobProviders[Greenhouse, Lever, Ashby, Jooble, Adzuna]
        CompanyAPIs[GitHub REST, Wikidata, OpenCorporates]
    end

    Browser <--> ReverseProxy
    ReverseProxy --> StaticEngine
    ReverseProxy <--> WSGI
    WSGI <--> DjangoCore
    DjangoCore --> MiddlewareStack --> ViewLayer --> ServiceLayer --> ORM
    ServiceLayer <--> RedisCache
    ServiceLayer <--> External_Service_Tier
    ViewLayer -.->|Enqueue Tasks| RedisBroker

    RedisBroker --> CeleryWorkers
    CeleryBeat --> RedisBroker
    CeleryWorkers <--> ServiceLayer
    CeleryWorkers <--> External_Service_Tier
    CeleryWorkers --> RedisBackend

    ORM <--> Postgres
    ServiceLayer <--> PrivateStorage
```

---

## 2. Multi-Tier Decomposition

### 2.1 Presentation & Front-End Tier
* **Rendering Strategy:** Server-Side Rendered (SSR) HTML5 powered by Django's template engine, augmented with lightweight client-side reactivity via Alpine.js.
* **Component-Driven Styling:** TailwindCSS compiled for production, delivering responsive layouts, unified design tokens, dark/light visual contrast, and interactive feedback (toasts, modals, drawer menus).
* **Progressive Enhancement:** Form submissions, complex resume builders, and filtering interfaces degrade gracefully without heavy single-page application (SPA) runtime overhead.

### 2.2 Application & Service Tier
* **WSGI Process Manager:** Gunicorn running asynchronous greenlet or sync worker models behind reverse proxies.
* **Middleware Layer:**
  * `SecurityMiddleware`: HSTS headers, X-Content-Type-Options, content security policies.
  * `SessionMiddleware` & `AuthenticationMiddleware`: Secure cookie-backed session resolution.
  * `CsrfViewMiddleware`: Synchronizer token pattern safeguarding all state-mutating requests (POST, PUT, DELETE).
* **Service-Oriented Domain Layer:** Business logic is decoupled from Django views and encapsulated into testable, dedicated services:
  * `JobDiscoveryService`: Provider polling, deduplication, and requirement extraction.
  * `JobMatchingService`: Multi-factor candidate scoring and hard qualification checks.
  * `ResumeAnalysisService`: Document text extraction, LLM parsing, and ATS scoring.
  * `EmailSyncService`: Gmail message fetching, token encryption, classification, and event logging.
  * `CompanyIntelligenceService`: Multi-source entity reconnaissance and technology verification.

### 2.3 Distributed Asynchronous Worker Tier
* **Celery Distributed Workers:** Handle non-blocking execution of long-running operations:
  * Ingesting hundreds of job postings across external boards.
  * Synchronizing user Gmail inboxes and parsing email MIME trees.
  * LLM generation for ATS feedback and resume structuring.
  * Rebuilding candidate recommendation matrices.
* **Celery Beat Periodic Scheduler:** Triggers recurring background maintenance without human trigger:
  * Periodic email synchronization every 15–30 minutes.
  * Global job board polling every 6–12 hours.
  * Re-verification of stale company technology signatures every 7 days.

### 2.4 Persistence & In-Memory Data Tier
* **PostgreSQL (16.x / Neon Serverless):** Provides ACID transactional semantics, foreign key integrity constraints, and optimized index structures:
  * Composite B-Tree indexes on `(user_id, status)` and `(posting_id, user_id)`.
  * Unique indexes enforcing deduplication (`description_fingerprint`, `source_name + source_job_id`).
  * Native PostgreSQL `JSONField` columns for dynamic skill structures, provider payloads, and analysis score breakdowns.
* **Redis Multi-Database Partitioning:**
  * `DB 0`: Celery message queues and broker transport.
  * `DB 1`: Celery task execution results and state metadata.
  * `DB 2`: Django low-level application cache, distributed locks (`job-discovery:sync-lock`, `company-discovery:global-lock`), and rate-limiting throttles.

---

## 3. End-to-End Data Flow Architecture

### 3.1 User-Initiated Application Tracking Flow
```mermaid
sequenceDiagram
    autonumber
    actor User as Candidate
    participant View as ApplicationCreateView
    participant Form as JobApplicationForm
    participant DB as PostgreSQL
    participant Cache as Redis Cache

    User->>View: POST /applications/add/ (Form Data + Optional Resume)
    View->>Form: Validate Fields (Company, Role, Dates, Status)
    alt Validation Fails
        Form-->>View: Validation Errors (missing company, invalid URL)
        View-->>User: Render Form with Error Messages
    else Validation Succeeds
        Form->>DB: INSERT INTO applications_jobapplication
        DB-->>Form: Saved Instance (pk=101)
        View->>Cache: Invalidate Dashboard & Stats Cache for User
        View-->>User: HTTP 302 Redirect to /applications/101/
    end
```

### 3.2 Automated Gmail Ingestion & Application State Progression Flow
```mermaid
sequenceDiagram
    autonumber
    participant Beat as Celery Beat
    participant Task as sync_connected_email_accounts_task
    participant Sync as EmailSyncService
    participant Gmail as Google Gmail API
    participant Classifier as Rule & Groq Classifier
    participant Matcher as ApplicationMatcher
    participant StatusMap as StatusMapper
    participant DB as PostgreSQL

    Beat->>Task: Trigger Periodic Email Ingestion
    Task->>DB: Query Active EmailAccounts (provider='gmail')
    loop For Each Connected Account
        Task->>Sync: sync_account(account, max_messages=50)
        Sync->>Gmail: users.messages.list(q='after:UNIX_TS')
        Gmail-->>Sync: Message ID List [msg_01, msg_02, ...]
        
        loop For Each Message
            Sync->>Gmail: users.messages.get(id=msg_01, format='full')
            Gmail-->>Sync: Message Payload (Headers, MIME Parts)
            Sync->>Classifier: Stage 1 (Regex & Sender) + Stage 2 (Groq LLM)
            Classifier-->>Sync: JSON {event_type, company, role, confidence}
            
            alt Not a Job Event (UNKNOWN / REJECTED)
                Sync->>DB: Record ProcessedEmail (status='IGNORED')
            else Valid Job Event
                Sync->>Matcher: Match against User's Existing Applications
                alt Single High-Confidence Match Found
                    Matcher-->>Sync: JobApplication (pk=42)
                    Sync->>StatusMap: Evaluate Status Transition (e.g. Applied -> Interview)
                    StatusMap->>DB: UPDATE applications_jobapplication (status='Interview')
                    Sync->>DB: INSERT INTO JobApplicationEmailEvent
                else Ambiguous or No Match Found
                    Sync->>DB: INSERT INTO EmailReviewItem (Needs User Resolution)
                end
            end
        end
    end
```

---

## 4. Concurrency, Locking & Race Condition Mitigation

### 4.1 Distributed Lock Orchestration
To prevent race conditions during global job provider polling and candidate recommendation regeneration, the system employs atomic Redis locking patterns:
* **Recommendation Lock:** `job-discovery:recommendation-lock:{user_id}`
  * Mechanism: `cache.add(lock_key, lock_token, timeout=1800)`.
  * Guarantees that only a single recommendation rebuild task operates on a specific user's recommendation set at any point in time.
* **Global Sync Lock:** `job-discovery:sync-lock`
  * Prevents multiple Celery workers from simultaneously issuing duplicative API calls to upstream providers (e.g., Ashby, Greenhouse), preventing rate-limiting exhaustion and duplicate record creation.
* **Safe Lock Release:** Release sequences check `cache.get(lock_key) == lock_token` prior to deletion, preventing accidental release of locks renewed or reacquired by concurrent processes.

### 4.2 Idempotency & Transactional Integrity
* **Atomic Processing:** Email event recording and status updates execute inside `transaction.atomic()` database context blocks. If any sub-operation fails, the entire transaction rolls back to preserve database consistency.
* **Deduplication Constraints:**
  * `ProcessedEmail`: Unique constraint on `(email_account_id, provider_message_id)`. Re-ingesting an already-seen message triggers an idempotent skip.
  * `JobPosting`: Unique constraints on `(source_name, source_job_id)` and SHA-256 fingerprinting on `description_fingerprint` to eliminate cross-board duplicates.

---

## 5. Security & Isolation Architecture

* **Multi-Tenant Data Isolation:** User data isolation is enforced at the query level. Views and services filter through `user=request.user` or `request.user.job_applications.all()`. No cross-user leakage is structurally permitted.
* **Cryptographic Token Vaulting:** Gmail OAuth refresh tokens are stored in the `EmailAccount.encrypted_refresh_token` column using symmetric Fernet encryption (`cryptography.fernet`). The encryption key is injected via environment variable (`EMAIL_TOKEN_ENCRYPTION_KEY`) and is never committed to code repositories.
* **Private Document Storage:** User resumes are stored in dedicated directories accessed through `PrivateAnalysisStorage`, returning files exclusively through authenticated streaming views that verify session ownership before serving binary bytes.
