# System Workflows & Visual Architecture Diagrams

---

## 1. End-to-End User Experience Journey

The lifecycle of a job seeker using the **Job Tracker** spans registration, profile enrichment, automated email synchronization, job discovery, and application lifecycle progression.

```mermaid
journey
    title Candidate Job Pursuit Journey
    section Account Setup
      Register Account: 5: Candidate
      Upload Resume to Profile: 4: Candidate
      AI Parses Profile Fields: 5: System
      Confirm Bio & Skills: 5: Candidate
    section Email Automation
      Connect Gmail via OAuth: 4: Candidate
      Background Sync Starts: 5: System
      Application Receipts Detected: 5: System
    section Discovery & Optimization
      View Tailored Recommendations: 5: Candidate
      Review 5-Pillar Score Breakdown: 5: Candidate
      Run ATS Evaluation on Job Requisition: 4: Candidate
      Incorporate Bullet Suggestions: 4: Candidate
    section Application Tracking
      Submit Application: 5: Candidate
      Track Lifecycle to Offer: 5: Candidate, System
      Review Company Tech Footprint: 5: Candidate
```

---

## 2. Job Application Finite State Machine (FSM)

The lifecycle of an individual `JobApplication` transitions across 11 discrete states. These states follow a directed progression path designed to prevent invalid state rollbacks.

```mermaid
stateDiagram-v2
    [*] --> Applied: Initial Submission / Email Detected
    
    Applied --> Viewed: Recruiter Opens Application
    Applied --> Shortlisted: Recruiter Screens Resume
    Applied --> Assessment: Coding Test / Take-Home Link
    Applied --> Interview: Direct Interview Invite
    Applied --> Rejected: Direct Rejection
    Applied --> Withdrawn: Candidate Withdraws
    
    Viewed --> Shortlisted
    Viewed --> Assessment
    Viewed --> Interview
    Viewed --> Rejected
    Viewed --> Withdrawn
    
    Shortlisted --> Assessment
    Shortlisted --> Interview
    Shortlisted --> Rejected
    Shortlisted --> Withdrawn
    
    Assessment --> Interview
    Assessment --> Rejected
    Assessment --> Withdrawn
    
    Interview --> HR_Round: Recruiter Screen
    Interview --> Technical_Round: System Design / Coding
    Interview --> Offer: Final Offer Extended
    Interview --> Rejected
    Interview --> Withdrawn
    
    HR_Round --> Technical_Round
    HR_Round --> Offer
    HR_Round --> Rejected
    
    Technical_Round --> Offer
    Technical_Round --> Rejected
    
    Offer --> Accepted: Candidate Accepts Offer
    Offer --> Rejected: Offer Declined / Rescinded
    Offer --> Withdrawn: Candidate Declines
    
    Accepted --> [*]
    Rejected --> [*]
    Withdrawn --> [*]
```

### 2.1 State Precedence Matrix & Safe Progression Guard
The system applies a mathematical hierarchy rule:
$$\text{Rank}(S) = \begin{cases}
1 & \text{Applied} \\
2 & \text{Viewed} \\
3 & \text{Shortlisted} \\
4 & \text{Assessment} \\
5 & \text{Interview} \\
6 & \text{HR Round} \\
7 & \text{Technical Round} \\
8 & \text{Offer} \\
9 & \text{Accepted} \\
\infty & \text{Rejected / Withdrawn} \quad \text{(Terminal States)}
\end{cases}$$

An automated email event cannot downgrade an application if $\text{Rank}(S_{\text{new}}) < \text{Rank}(S_{\text{current}})$. If an interview was previously confirmed, a delayed receipt notification with event `APPLICATION_SUBMITTED` will be stored in audit logs without downgrading the application status.

---

## 3. Gmail OAuth 2.0 & Token Exchange Sequence

```mermaid
sequenceDiagram
    autonumber
    actor Candidate as User Browser
    participant App as Job Tracker Web Server
    participant GoogleAuth as Google Identity Server
    participant Session as Django Session Store
    participant DB as PostgreSQL Database
    participant Fernet as Token Cryptographic Engine

    Candidate->>App: GET /integrations/gmail/connect/
    App->>App: Generate Random state Token
    App->>Session: Store state in User Session
    App-->>Candidate: HTTP 302 Redirect to accounts.google.com/o/oauth2/v2/auth
    
    Candidate->>GoogleAuth: User Grants Read-Only Permission
    GoogleAuth-->>Candidate: HTTP 302 Redirect to /integrations/gmail/callback/?code=XYZ&state=ABC
    
    Candidate->>App: GET /integrations/gmail/callback/?code=XYZ&state=ABC
    App->>Session: Validate state == ABC
    alt State Mismatch or CSRF
        App-->>Candidate: HTTP 400 Bad Request (Invalid State)
    else State Valid
        App->>GoogleAuth: POST oauth2.googleapis.com/token (code, client_id, client_secret)
        GoogleAuth-->>App: JSON {access_token, refresh_token, expires_in}
        App->>Fernet: Encrypt refresh_token using EMAIL_TOKEN_ENCRYPTION_KEY
        Fernet-->>App: Encrypted Byte String
        App->>DB: INSERT/UPDATE EmailAccount (encrypted_refresh_token, user_id)
        App-->>Candidate: HTTP 302 Redirect to /integrations/gmail/ (Success Toast)
    end
```

---

## 4. Asynchronous Task Lifecycle & Celery Queue Architecture

```mermaid
flowchart TD
    subgraph Schedulers_and_Triggers
        Beat[Celery Beat Scheduler]
        WebTrigger[User HTTP Action: Sync Now / Refresh]
    end

    subgraph Celery_Queues
        QueueEmail[Queue: email_sync]
        QueueDiscovery[Queue: job_discovery]
        QueueDefault[Queue: default / recommendations]
    end

    subgraph Distributed_Workers
        Worker1[Celery Worker Cluster 1]
        Worker2[Celery Worker Cluster 2]
    end

    subgraph External_APIs
        Gmail[Gmail REST API]
        Groq[Groq LPU LLM]
        Boards[Public Career Boards]
    end

    Beat -->|Periodic Sync Cron| QueueEmail
    Beat -->|Global Job Sync Cron| QueueDiscovery
    Beat -->|Company Tech Refresh| QueueDiscovery
    WebTrigger -->|Sync Now| QueueEmail
    WebTrigger -->|Refresh Recs| QueueDefault

    QueueEmail --> Worker1
    QueueDiscovery --> Worker2
    QueueDefault --> Worker1

    Worker1 <--> Gmail
    Worker1 <--> Groq
    Worker2 <--> Boards
    Worker2 <--> Groq
```

---

## 5. Company Intelligence Reconnaissance Workflow

```mermaid
flowchart TD
    Start([Trigger: Stale Company / User View]) --> IDCheck{Identity Verified?}
    
    IDCheck -->|No| Wikidata[Query Wikidata SPARQL & OpenCorporates]
    Wikidata --> EntityMerge[Merge Name, Domain, Headquarters]
    IDCheck -->|Yes| FetchSources[Spawn Multi-Source Reconnaissance]
    EntityMerge --> FetchSources
    
    subgraph Multi_Source_Adapters
        FetchSources --> GH[GitHub Adapter: Scan Repositories & Dependencies]
        FetchSources --> Blog[Engineering Blog Adapter: Parse RSS & Articles]
        FetchSources --> JD[Job Description Adapter: Scan Historic Postings]
        FetchSources --> Web[Website Adapter: Inspect Headers & Scripts]
    end
    
    GH & Blog & JD & Web --> CanonicalMap[Map to Canonical Tech Dictionary]
    CanonicalMap --> EvidenceLog[(Insert TechnologyEvidence Records)]
    EvidenceLog --> DecayCalc[Compute Confidence with Temporal Decay]
    
    DecayCalc --> StatusUpdate{Confidence >= 0.70?}
    StatusUpdate -->|Yes| SetVerified[Set Status: VERIFIED]
    StatusUpdate -->|No| SetProvisional[Set Status: PROVISIONAL]
    
    SetVerified & SetProvisional --> Finish([Update Company.last_researched_at])
```
