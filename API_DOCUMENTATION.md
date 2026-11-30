# Complete API & Endpoint Documentation

---

## 1. API Architecture & Standards

The **Job Tracker** exposes both server-rendered endpoint views (handling form submissions and template rendering) and JSON RESTful API endpoints for asynchronous UI interactions, frontend components, and external triggers.

* **Authentication & Authorization:** All authenticated endpoints require an active Django session (`sessionid` cookie). Views implement `LoginRequiredMixin` or custom authentication guards.
* **CSRF Protection:** State-mutating methods (`POST`, `PUT`, `DELETE`) require the `X-CSRFToken` header or `csrfmiddlewaretoken` form parameter.
* **Content Types:** JSON endpoints consume and produce `application/json; charset=utf-8`.
* **Standard Response Codes:**
  * `200 OK`: Successful query or state mutation.
  * `201 Created`: Resource successfully created.
  * `302 Found`: Successful form submission redirect.
  * `400 Bad Request`: Validation failure or malformed payload.
  * `401 Unauthorized`: Missing or invalid session.
  * `403 Forbidden`: Cross-tenant access violation or CSRF failure.
  * `404 Not Found`: Entity does not exist or does not belong to user.
  * `405 Method Not Allowed`: Incorrect HTTP verb used.
  * `500 Internal Server Error`: Unhandled backend exception.

---

## 2. Exhaustive Endpoint Reference

### 2.1 User Identity & Profile Endpoints (`accounts`)

| Method | Endpoint | Description | Auth Required |
| :--- | :--- | :--- | :---: |
| `GET, POST` | `/accounts/register/` | Render registration page / Create candidate account | No |
| `GET, POST` | `/accounts/login/` | Render login form / Authenticate session | No |
| `POST` | `/accounts/logout/` | Invalidate candidate session (POST only for CSRF safety) | Yes |
| `GET, POST` | `/accounts/profile/` | View and update profile metadata and social links | Yes |
| `POST` | `/accounts/profile/import-resume/` | Parse uploaded resume and return suggested profile fields | Yes |
| `POST` | `/accounts/profile/import-resume/confirm/` | Commit selected resume fields to profile | Yes |
| `GET` | `/accounts/profile/resume/` | Secure binary stream of uploaded profile resume | Yes |
| `GET, POST` | `/accounts/password-change/` | Change password for logged-in user | Yes |
| `GET, POST` | `/accounts/password-reset/` | Request password reset email | No |
| `GET, POST` | `/accounts/reset/<uidb64>/<token>/` | Verify reset token and set new password | No |

---

### 2.2 Core Application Management Endpoints (`applications`)

#### `GET /dashboard/`
* **Description:** Retrieves metrics, status counts, upcoming interviews, and recent applications.
* **Auth:** Required (Session).
* **Response:** Server-rendered HTML (`applications/dashboard.html`).

#### `GET /applications/`
* **Description:** Lists tracked job applications with filtering, search, and pagination.
* **Query Parameters:** `q` (search term), `status` (filter by state), `source` (filter by platform), `page` (integer).
* **Auth:** Required.

#### `POST /applications/add/`
* **Description:** Creates a new job application record.
* **Payload (Multipart Form):** `company`, `role`, `status`, `applied_date`, `salary`, `location`, `job_link`, `application_source`, `recruiter_name`, `recruiter_email`, `notes`, `resume` (optional file).
* **Response:** `302 Redirect` to `/applications/<id>/`.

#### `GET /applications/<id>/`
* **Description:** Detailed view of a job application including timeline history and linked email events.

#### `POST /applications/<id>/edit/`
* **Description:** Updates application details, status transitions, or recruiter information.

#### `POST /applications/<id>/delete/`
* **Description:** Permanently deletes a tracked job application.

#### `GET /applications/<id>/resume/`
* **Description:** Streams the specific resume attachment linked to the application.
* **Headers:** `Content-Disposition: attachment; filename="candidate_resume.pdf"`.

---

### 2.3 Resume Builder & ATS Evaluation Endpoints

#### `POST /resumes/<pk>/ai-suggest/`
* **Description:** Generates AI-optimized bullet points or skills suggestions for a resume section.
* **Payload (JSON):**
  ```json
  {
    "section": "experience",
    "raw_text": "Built Python backend for tracking jobs and handling emails",
    "target_role": "Senior Backend Engineer"
  }
  ```
* **Response (JSON):**
  ```json
  {
    "status": "success",
    "suggestions": [
      "Architected distributed Python/Django backend processing 5,000+ daily email events with 99.4% classification accuracy.",
      "Engineered automated Gmail synchronization pipeline with Fernet-encrypted OAuth token vaulting and Celery task scheduling."
    ]
  }
  ```

#### `POST /resume-analysis/analyze/`
* **Description:** Triggers Groq LLM parsing of a resume against a target job description.
* **Payload (Multipart Form):** `resume_file` (PDF/DOCX) or `existing_resume_id`, `job_description` (Text), `job_posting_id` (Optional).
* **Response:** `302 Redirect` to `/resume-analysis/<id>/`.

#### `GET /resume-analysis/<id>/`
* **Description:** Renders comprehensive ATS evaluation report (Match Score, Breakdown, Missing Skills, Bullet Suggestions).

---

### 2.4 REST JSON APIs: Intelligent Job Discovery & Recommendations

#### `GET /api/jobs/`
* **Description:** Returns paginated list of public job postings.
* **Query Parameters:** `page` (int), `search` (string), `country` (ISO code), `work_mode` (`remote`\|`hybrid`\|`onsite`).
* **Response (JSON):**
  ```json
  {
    "count": 142,
    "next": "/api/jobs/?page=2",
    "previous": null,
    "results": [
      {
        "id": 1042,
        "title": "Senior Python Backend Engineer",
        "company_name": "Stripe",
        "location": "Remote",
        "country": "US",
        "work_mode": "remote",
        "salary_min": 150000.00,
        "salary_max": 190000.00,
        "salary_currency": "USD",
        "posted_at": "2026-11-20T10:00:00Z",
        "original_url": "https://boards.greenhouse.io/stripe/jobs/1042"
      }
    ]
  }
  ```

#### `GET /api/jobs/recommended/`
* **Description:** Returns candidate-specific job recommendations ranked by 5-pillar composite match score.
* **Response (JSON):**
  ```json
  {
    "recommendations": [
      {
        "posting_id": 1042,
        "title": "Senior Python Backend Engineer",
        "company_name": "Stripe",
        "score": 91.50,
        "hard_disqualified": false,
        "score_breakdown": {
          "required_skills": 95.0,
          "preferred_skills": 85.0,
          "experience": 90.0,
          "projects": 90.0,
          "education": 100.0
        },
        "matched_skills": ["Python", "Django", "PostgreSQL", "Redis", "Celery"],
        "missing_skills": ["Kafka"],
        "explanation": "Strong candidate match with 95% alignment on core backend requirements."
      }
    ]
  }
  ```

#### `POST /api/jobs/refresh/`
* **Description:** Enqueues Celery task to refresh recommendations for the authenticated candidate.
* **Response (JSON):** `{"status": "queued", "task_id": "7b8e1a2f-..."}`.

#### `POST /api/jobs/<pk>/save/`
* **Description:** Bookmarks a job posting into the candidate's `SavedJob` table.
* **Payload (JSON):** `{"note": "Reach out to recruiter on LinkedIn"}`.
* **Response (JSON):** `{"status": "saved", "posting_id": 1042}`.

---

### 2.5 REST JSON APIs: Company Technology Intelligence

#### `GET /api/companies/<pk>/`
* **Description:** Retrieves detailed profile and verified technology stack for a company.
* **Response (JSON):**
  ```json
  {
    "id": 88,
    "name": "Datadog",
    "domain": "datadoghq.com",
    "identity_status": "verified",
    "github_org": "DataDog",
    "technologies": [
      {
        "name": "Go",
        "category": "language",
        "confidence": 0.95,
        "status": "verified",
        "first_seen": "2024-01-15T00:00:00Z",
        "last_verified": "2026-11-20T00:00:00Z"
      },
      {
        "name": "Python",
        "category": "language",
        "confidence": 0.90,
        "status": "verified"
      },
      {
        "name": "Kafka",
        "category": "database",
        "confidence": 0.85,
        "status": "verified"
      }
    ]
  }
  ```

#### `GET /api/companies/<pk>/evidence/`
* **Description:** Returns primary evidence excerpts supporting detected technologies.
* **Response (JSON):**
  ```json
  {
    "company_id": 88,
    "evidence": [
      {
        "technology": "Go",
        "source_type": "github",
        "source_url": "https://github.com/DataDog/datadog-agent",
        "evidence_text": "Primary agent codebase authored in Golang 1.22",
        "collected_at": "2026-11-15T12:00:00Z"
      }
    ]
  }
  ```

#### `POST /api/companies/<pk>/research/`
* **Description:** Triggers on-demand background intelligence scan for a company across GitHub, blogs, and job descriptions.
* **Response (JSON):** `{"status": "research_triggered", "company_id": 88}`.

---

### 2.6 Gmail Integration Endpoints (`email_integration`)

#### `GET /integrations/gmail/connect/`
* **Description:** Generates OAuth authorization URL with CSRF state token and redirects candidate to Google consent screen.

#### `GET /integrations/gmail/callback/`
* **Description:** Handles Google OAuth redirect, validates `state`, exchanges authorization code for tokens, encrypts refresh token, and redirects to email dashboard.

#### `POST /integrations/gmail/sync-now/`
* **Description:** Triggers immediate asynchronous sync of candidate's Gmail inbox via Celery task.
* **Response:** Redirect to `/integrations/gmail/` with status message.

#### `POST /integrations/gmail/review/<pk>/`
* **Description:** Resolves an ambiguous email review item.
* **Payload (POST Form):**
  * `action`: `'accept'` (create/link application), `'reject'`, or `'ignore'`.
  * `application_id`: Optional existing `JobApplication` PK to bind with.

#### `POST /integrations/gmail/reprocess/<pk>/`
* **Description:** Re-runs classification and extraction on a specific previously processed email.
