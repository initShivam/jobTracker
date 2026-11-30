# Deployment & Infrastructure Guide

---

## 1. Hosting Architecture & Production Topology

The **Job Tracker** is engineered for cloud-native deployment using Docker containerization, PaaS orchestrators (Render, Fly.io, or AWS ECS), serverless PostgreSQL, and hosted Redis.

```mermaid
flowchart TB
    subgraph Client_Traffic
        UserReq[User HTTPS Web Traffic]
        GoogleRedirect[Google OAuth Callback Traffic]
    end

    subgraph Edge_and_Ingress
        RenderEdge[Render Cloud Ingress / CDN]
        TLS[Automated TLS Termination Let's Encrypt]
    end

    subgraph Container_Cluster [PaaS Application Tier]
        WebService[Web Service: Gunicorn WSGI]
        CeleryWorker[Background Worker: Celery Worker]
        CeleryBeat[Scheduler: Celery Beat]
    end

    subgraph Cloud_Data_Tier [Managed Cloud Persistence]
        NeonPG[(Neon Serverless PostgreSQL 16)]
        UpstashRedis[(Upstash / Managed Redis 7)]
    end

    subgraph External_APIs
        GroqAPI[Groq Cloud LLM Inference]
        GoogleAPI[Google Identity & Gmail APIs]
    end

    UserReq & GoogleRedirect --> RenderEdge --> TLS
    TLS --> WebService
    WebService <--> NeonPG
    WebService <--> UpstashRedis
    WebService -.->|Enqueue Tasks| UpstashRedis

    UpstashRedis --> CeleryWorker
    CeleryBeat --> UpstashRedis
    CeleryWorker <--> NeonPG
    CeleryWorker <--> GroqAPI
    CeleryWorker <--> GoogleAPI
```

---

## 2. Docker Containerization Specification

The application uses an optimized, security-hardened Docker container based on official Debian-slim Python images.

### 2.1 Dockerfile Implementation (`Dockerfile`)
```dockerfile
FROM python:3.13-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install build dependencies and libpq for PostgreSQL connectivity
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run collectstatic during build phase using dummy secret
RUN SECRET_KEY=build-only-key \
    DB_NAME=build-only-db \
    ALLOWED_HOSTS=localhost \
    python manage.py collectstatic --noinput

EXPOSE 8080

CMD ["/bin/sh", "/app/start.sh"]
```

### 2.2 Entrypoint Orchestration (`start.sh`)
```sh
#!/bin/sh
set -eu

# Execute database schema migrations safely before listening
python manage.py migrate --noinput

# Launch high-performance WSGI server bound to dynamic platform PORT
exec gunicorn job_tracker.wsgi:application \
    --bind "0.0.0.0:${PORT:-8080}" \
    --workers 3 \
    --threads 2 \
    --timeout 120
```

---

## 3. Environment Variables & Secret Configuration

Every sensitive credential, API key, and environment-specific URL is externalized via Twelve-Factor configuration paradigms:

| Variable Name | Required | Example / Format | Purpose |
| :--- | :---: | :--- | :--- |
| `SECRET_KEY` | **Yes** | `django-insecure-7b8e...` | Cryptographic signing of sessions & CSRF tokens |
| `DEBUG` | **Yes** | `False` | Disables debug stack traces in production |
| `ALLOWED_HOSTS` | **Yes** | `jobtracker-xxeh.onrender.com,localhost` | Host headers permitted to prevent HTTP Host poisoning |
| `CSRF_TRUSTED_ORIGINS` | **Yes** | `https://jobtracker-xxeh.onrender.com` | Whitelist for CSRF origin validation on POST |
| `DATABASE_URL` | **Yes** | `postgres://user:pass@ep-xyz.neon.tech/neondb?sslmode=require` | Connection string to primary PostgreSQL database |
| `CONN_MAX_AGE` | No | `60` | Persistent DB connection timeout in seconds |
| `REDIS_URL` | **Yes** | `rediss://default:token@xyz.upstash.io:6379` | Primary Redis URI for caching & Celery broker |
| `GROQ_API_KEY` | **Yes** | `gsk_a9B2c...` | API key for Groq Cloud LLM inference |
| `GROQ_MODEL` | No | `llama-3.3-70b-versatile` | Model for email extraction & quick completions |
| `GROQ_RESUME_MODEL`| No | `openai/gpt-oss-120b` | High-reasoning model for full ATS evaluation |
| `GOOGLE_CLIENT_ID` | **Yes** | `12345-xyz.apps.googleusercontent.com` | Google Cloud OAuth 2.0 Web Client ID |
| `GOOGLE_CLIENT_SECRET` | **Yes**| `GOCSPX-abc123...` | Google Cloud OAuth 2.0 Client Secret |
| `GOOGLE_OAUTH_REDIRECT_URI` | **Yes** | `https://jobtracker-xxeh.onrender.com/integrations/gmail/callback/` | Exact registered Google OAuth redirect callback |
| `EMAIL_TOKEN_ENCRYPTION_KEY` | **Yes** | `y_7F1kG9xV...` (32 url-safe base64 bytes) | Fernet symmetric key for encrypting refresh tokens |
| `EMAIL_BACKEND` | **Yes** | `django.core.mail.backends.smtp.EmailBackend` | Sends registration and verification emails through SMTP |
| `EMAIL_HOST` | **Yes** | `smtp.gmail.com` | SMTP server hostname |
| `EMAIL_PORT` | **Yes** | `587` | SMTP server port |
| `EMAIL_USE_TLS` | **Yes** | `True` | Enables STARTTLS for port 587 |
| `EMAIL_HOST_USER` | **Yes** | `your-account@gmail.com` | Authenticated SMTP sender account |
| `EMAIL_HOST_PASSWORD` | **Yes** | Gmail app password | SMTP credential; use a provider-issued app password, not the normal account password |
| `DEFAULT_FROM_EMAIL` | **Yes** | Same as `EMAIL_HOST_USER` | Sender address accepted by the SMTP account |
| `EMAIL_TIMEOUT` | No | `10` | SMTP connection timeout in seconds |
| `PUBLIC_BASE_URL` | **Yes** | `https://jobtracker-xxeh.onrender.com` | Public HTTPS origin used in verification links |
| `ADZUNA_APP_ID` | No | `a1b2c3d4` | Credentials for public Adzuna job search API |

**Render Free plan limitation:** Free web services cannot make outbound SMTP connections on ports 25, 465, or 587. Gmail SMTP on port 587 will time out on that plan even when local authentication succeeds and all secrets are correct. Use a paid Render instance to retain SMTP, or configure an email provider's HTTPS API (port 443) for a Free instance. See [Render's SMTP policy](https://render.com/articles/can-i-send-email-over-smtp-from-render).
| `ADZUNA_APP_KEY` | No | `9876543210abcdef` | Secret for Adzuna job search API |
| `JOOBLE_API_KEY` | No | `abc-123-def` | Credentials for Jooble XML/JSON job search API |

---

## 4. Background Celery Worker & Scheduler Topology

In production environments (e.g. Render, Railway, or Heroku), background tasks run as separate background worker processes alongside the web service:

### 4.1 Worker Process Command
```bash
celery -A job_tracker worker --loglevel=INFO --concurrency=2 -Q default,email_sync,job_discovery
```
* **Concurrency:** 2 concurrent processes per container instance.
* **Queues Monitored:** `default`, `email_sync`, `job_discovery`.

### 4.2 Periodic Scheduler (Beat) Command
```bash
celery -A job_tracker beat --loglevel=INFO
```
* **Schedules Configured:**
  * `scheduled_job_sync`: Executes every 6 hours to poll active ATS adapters.
  * `sync_connected_email_accounts_task`: Executes every 30 minutes to check user inboxes.
  * `refresh_stale_company_technologies_task`: Runs daily to scan companies where `last_researched_at > 7 days`.

---

## 5. Static Assets & File Storage Pipeline

### 5.1 WhiteNoise Static Compression
Static assets (CSS, compiled Tailwind stylesheets, JavaScript, icons) are served directly from the application layer using WhiteNoise:
* **Storage Engine:** `whitenoise.storage.CompressedManifestStaticFilesStorage`.
* **Gzip & Brotli Compression:** Collectstatic hashes asset names (`resume-builder.32d37b1130ab.css`) and generates pre-compressed `.gz` and `.br` variants for edge serving.
* **Cache Headers:** Adds immutable `Cache-Control: public, max-age=31536000` headers to hashed static assets.

### 5.2 Private Document Vaulting
User resumes contain sensitive personally identifiable information (PII). They are managed via `applications/storage.py` using `PrivateAnalysisStorage`:
* **Path Prefix:** Resumes are isolated in non-public storage directories.
* **Access Control:** No direct URL is served to the public web. Resumes are retrieved via `resume_download_view` or `ProfileResumeDownloadView`, which perform active session ownership checks before returning `FileResponse`.
