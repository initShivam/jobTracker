# System Limitations & Future Scope

---

## 1. Current Architectural & Functional Limitations

While the **Job Tracker** represents a robust and feature-rich career management platform, an objective technical analysis reveals specific boundaries and architectural trade-offs in its current implementation:

### 1.1 Email Provider Ecosystem Scope
* **Gmail-Centric Architecture:** The automated email ingestion engine currently supports **Google Gmail exclusively** via OAuth 2.0. Candidates utilizing Microsoft Outlook/Hotmail, Apple iCloud Mail, ProtonMail, or generic corporate IMAP/POP3 servers cannot leverage automated inbox synchronization.
* **OAuth Scope Restrictions:** To maximize user privacy and minimize security exposure, the application requests the narrowest permissible scope (`gmail.readonly`). Consequently, the system cannot draft automated confirmation replies or organize messages into custom Gmail labels/folders on the user's behalf.

### 1.2 Upstream External API Constraints & Rate Limits
* **Groq Cloud Rate Limiting:** While Groq LPUs provide sub-second inference speeds, free-tier or standard developer quotas enforce Requests-Per-Minute (RPM) and Tokens-Per-Minute (TPM) ceilings. High concurrent surges of resume parsing or background bulk email reprocessing could encounter HTTP `429 Too Many Requests` without enterprise tiers.
* **Job Board Scraping Boundaries:** Job discovery adapters (Greenhouse, Lever, Ashby) rely on public JSON/REST endpoints. Changes to undocumented public API schemas or IP-based throttling could temporarily interrupt scheduled synchronization cycles.

### 1.3 Resume Parsing Edge Cases
* **Complex Multi-Column Canvas Layouts:** The text extraction layer (`pypdf`, `pdfplumber`, `python-docx`) extracts linear text streams. Heavily graphical resumes, multi-column tables, or scanned image-only PDFs without embedded text layers require upstream Optical Character Recognition (OCR) engines (such as Tesseract or AWS Textract) to prevent partial text fragmentation.

### 1.4 Company Intelligence Data Sparsity
* **Stealth Startups & Non-Tech Enterprises:** The Company Intelligence Engine gathers verified signals from public GitHub organizations, engineering blogs, and Wikidata knowledge graphs. Early-stage stealth startups or traditional non-tech enterprises without public open-source footprints yield minimal technical evidence, leaving their profiles in `provisional` status.

---

## 2. Strategic Future Engineering Roadmap

The future development roadmap aims to elevate the Job Tracker into an autonomous, end-to-end career intelligence and application orchestration platform:

```mermaid
timeline
    title Engineering Evolution Roadmap
    Phase 1 : Q1 2027 : Microsoft Outlook / Office 365 Integration
            : Multi-Modal OCR Resume Parsing (Tesseract/Vision API)
    Phase 2 : Q2 2027 : High-Dimensional Vector Search with pgvector
            : Automated Google & Outlook Calendar Sync for Interviews
    Phase 3 : Q3 2027 : Real-Time WebSocket Notifications & Live Sync Progress
            : Progressive Web App (PWA) & Mobile Interface
    Phase 4 : Q4 2027 : Agentic 1-Click Application Submissions (Playwright Agents)
            : Predictive Offer Salary Negotiation Modeling
```

### 2.1 Multi-Provider Email Ingestion (Outlook & IMAP)
* **Microsoft Graph API Integration:** Implement OAuth 2.0 authorization for Microsoft personal and enterprise accounts (`Mail.Read`), extending the `EmailAccount` model to support `provider='outlook'`.
* **Generic IMAP with TLS:** Provide advanced users with encrypted app-password IMAP synchronization for private mail servers.

### 2.2 Semantic Vector Search & Hybrid Retrieval (`pgvector`)
* **Embedding Ingestion:** Integrate `pgvector` directly into the existing PostgreSQL database to store 768-dimensional or 1536-dimensional embeddings of candidate resume sections and job posting requirements.
* **Hybrid Search Formulation:** Combine BM25 keyword matching with dense cosine distance vector retrieval:
  $$\text{Final Score} = \alpha \cdot \text{DenseScore} + (1 - \alpha) \cdot \text{BM25Score}$$
  This will surface contextually relevant roles even when job titles or exact phrasing differ (e.g. mapping "Distributed Systems Engineer" to "Site Reliability Engineer").

### 2.3 Automated Calendar Synchronization
* **Bi-Directional Calendar Scheduling:** When an `INTERVIEW_INVITATION` event is detected, parse extracted dates/times and automatically create a calendar event in Google Calendar or Outlook Calendar complete with interview video links (Zoom, Google Meet, Teams).
* **Automated Preparation Reminders:** Schedule automated notifications 24 hours prior to technical rounds, surfacing the company's verified technology stack and suggested interview questions.

### 2.4 Agentic 1-Click Application Automation
* **Playwright / Headless Browser Orchestration:** Develop sandboxed browser automation agents capable of pre-filling Greenhouse, Lever, and Ashby application forms using the candidate's verified profile data and tailored resumes, allowing candidates to review and submit with a single click.

### 2.5 Real-Time Reactive UI (WebSockets / SSE)
* **Live Ingestion Progress:** Replace page reloads and polling with Django Channels or Server-Sent Events (SSE). Candidates watching the dashboard will observe live progress bars as emails are fetched, classified, and matched in real time.
