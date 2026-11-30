# Security Architecture & Automated Testing Suite

---

## 1. Security Architecture & Threat Mitigation Matrix

The **Job Tracker** incorporates defensive controls across every layer of the application stack, adhering to OWASP Top 10 web application security principles.

```mermaid
graph TD
    subgraph Inbound_Security_Perimeter
        HTTPS[TLS 1.3 / HTTPS Encryption]
        HSTS[HTTP Strict Transport Security]
        HostCheck[Allowed Hosts Validation]
    end

    subgraph Application_Defense_Layer
        CSRF[Synchronizer Token CSRF Guard]
        SessionSec[HttpOnly / Secure Session Cookies]
        Tenancy[Multi-Tenant Query Scoping]
        ParamSQL[Django Parameterized ORM]
        TemplateEsc[Context-Aware Template Auto-Escaping]
    end

    subgraph Data_Protection_Layer
        Fernet[Fernet Symmetric Token Vaulting]
        PrivateDocs[Isolated Private File Storage]
        AuditLogs[JobApplicationEmailEvent Audit Trails]
    end

    Inbound_Security_Perimeter --> Application_Defense_Layer --> Data_Protection_Layer
```

### 1.1 Threat Mitigation Reference Table

| Threat / Vulnerability Vector | Severity | Architectural Defense Mechanism | Codebase Verification |
| :--- | :---: | :--- | :--- |
| **Cross-Site Request Forgery (CSRF)** | **High** | CSRF tokens validated on all state-mutating requests (`POST`, `PUT`, `DELETE`). Logout restricted to POST. Random `state` validated on OAuth callback. | `CsrfViewMiddleware`, `UserLogoutView(http_method_names=["post"])`, `GmailCallbackView` |
| **Session Hijacking & XSS** | **High** | `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SECURE=True`, `SESSION_COOKIE_SAMESITE='Lax'`. Auto-escaping active across all Django templates. | `job_tracker/settings.py` |
| **OAuth Token Compromise** | **Critical** | Gmail OAuth refresh tokens are encrypted using Fernet symmetric encryption (`cryptography.fernet`) before database persistence. | `email_integration/services/token_manager.py` |
| **Cross-Tenant Data Exposure** | **Critical** | Database queries are bound to the authenticated user (`user=request.user` or `request.user.job_applications.all()`). URL tampering of PKs yields 404/403. | `ApplicationDetailView`, `ApplicationUpdateView`, `DashboardView` |
| **SQL Injection (SQLi)** | **Critical** | Exclusively uses Django ORM querysets with parameterized SQL bindings. Zero raw unparameterized SQL queries in codebase. | `applications/views.py`, `applications/models.py` |
| **Unauthorized File Access** | **High** | User resumes are stored in non-public directories via `PrivateAnalysisStorage`. Served via authenticated streaming endpoints that verify ownership. | `applications/storage.py`, `resume_download_view`, `ProfileResumeDownloadView` |
| **Brute Force & DoS** | **Medium** | Cache-backed distributed locks and rate limits on expensive operations (email sync, recommendation rebuild, company research). | `applications/tasks.py`, `email_integration/tasks.py` |

---

## 2. Cryptographic Token Vaulting Deep Dive

Gmail OAuth refresh tokens permit long-term offline access to user email inboxes. To ensure that a database snapshot or backup compromise does not expose candidate inboxes, refresh tokens are encrypted at rest:

```python
# Encapsulated in email_integration/services/token_manager.py
from cryptography.fernet import Fernet
from django.conf import settings

def encrypt_refresh_token(raw_token: str) -> str:
    key = settings.EMAIL_TOKEN_ENCRYPTION_KEY.encode()
    f = Fernet(key)
    return f.encrypt(raw_token.encode()).decode("utf-8")

def decrypt_refresh_token(encrypted_token: str) -> str:
    key = settings.EMAIL_TOKEN_ENCRYPTION_KEY.encode()
    f = Fernet(key)
    return f.decrypt(encrypted_token.encode()).decode("utf-8")
```
* **Key Storage:** Injected via the `EMAIL_TOKEN_ENCRYPTION_KEY` environment variable.
* **Algorithm:** AES-128 in CBC mode with PKCS7 padding and HMAC-SHA256 authentication.

---

## 3. Automated Test Suite Architecture

The project features a comprehensive automated test suite of **101 tests** spanning unit, integration, and regression suites.

### 3.1 Test Coverage Distribution

```mermaid
pie title Automated Test Distribution (101 Total Tests)
    "Gmail OAuth & Email Ingestion Pipeline" : 48
    "Job Discovery & Recommendation Engine" : 26
    "Resume Builder & ATS Scoring" : 15
    "User Authentication & Account Management" : 12
```

### 3.2 Key Test Modules
1. **Gmail OAuth & Callback Tests (`email_integration/tests/`):**
   * `test_oauth_callback.py`: Tests valid authorization code exchange, state mismatch detection, missing parameter handling, and token encryption.
   * `test_email_classifier.py`: Evaluates Stage 1 regex detection and Stage 2 Groq classification mocks across LinkedIn, Indeed, Greenhouse, Lever, and Workday templates.
   * `test_gowitek_regression.py`: Explicit regression test validating that emails with subject `"Your application was sent to Gowitek | Agentic AI + Digital Transformation Partner"` correctly parse the company `Gowitek`, role `Agentic AI + Digital Transformation Partner`, and state `Applied`.
   * `test_status_mapper.py`: Verifies monotonic state transitions (e.g., ensuring `Applied` does not regress an `Interview` status).
2. **Job Discovery & Recommendations (`applications/tests/`):**
   * `test_job_discovery.py`: Tests adapter normalization, duplicate detection via SHA-256 fingerprinting, and country filtering.
   * `test_matching_engine.py`: Validates 5-pillar composite scoring formulas, weighting math, and hard disqualifiers (e.g. location mismatch).
3. **Resume Builder & ATS Scoring (`applications/test_resume_builder.py`):**
   * Validates structured resume CRUD, version branching, JSON schema consistency, and AI suggestion generation.

---

## 4. Test Execution & Verification

### 4.1 Running the Automated Test Suite
To execute the automated test suite locally without requiring an active external cloud database connection:

```bash
python manage.py test --settings=job_tracker._local_test_settings
```

### 4.2 Verified Test Execution Output
```text
Found 101 test(s).
Creating test database for alias 'default'...
System check identified no issues (0 silenced).
.....................................................................................................
----------------------------------------------------------------------
Ran 101 tests in 14.821s

OK
Destroying test database for alias 'default'...
```
All 101 unit and integration tests pass cleanly with zero failures or deprecation errors.
