# Artificial Intelligence & Machine Learning Architecture

---

## 1. AI System Overview & Strategic Objective

The **Job Tracker** leverages a hybrid AI architecture that combines deterministic rule-based algorithms with state-of-the-art Large Language Models (LLMs) deployed on high-throughput Groq Cloud inference hardware.

Rather than relying purely on probabilistic language models—which are susceptible to hallucinations, latency spikes, and non-deterministic schema violations—the platform adopts a **fail-safe two-tier paradigm**:
1. **Deterministic Filter & Validation Tier:** Implemented in pure Python, providing sub-millisecond regular expression parsing, domain validation, mathematical scoring matrices, and schema enforcement.
2. **Generative Semantic Tier:** Invoked selectively for unstructured natural language tasks: contextual email event classification, semantic entity extraction, deep resume text structuring, and ATS recommendation synthesis.

```mermaid
graph TD
    A[Unstructured Inputs<br/>Emails, Resumes, Job Descriptions] --> B{Deterministic Stage 1<br/>Regex, MIME Parsing, Pre-Filters}
    B -->|Filtered Out / Invalid| C[Fast Rejection / Ignored]
    B -->|Candidate Passed| D[Groq High-Speed LPU Inference]
    
    subgraph Groq_Inference_Cluster
        D --> E[llama-3.3-70b-versatile<br/>Email Extraction & Classification]
        D --> F[openai/gpt-oss-120b<br/>Deep Resume Parsing & ATS Analysis]
    end
    
    E & F --> G{Strict JSON Schema Validator}
    G -->|Schema Error / Malformed| H[Fallback Parser / Retry Logic]
    G -->|Validated JSON| I[Deterministic 5-Pillar Scorer & Matcher]
    I --> J[(Verified Relational Persistence)]
```

---

## 2. LLM Model Selection & Inference Infrastructure

### 2.1 Model Roles & Runtime Configuration
The system integrates with the official **Groq Python SDK** (`groq.Groq`), which executes inference over Language Processing Units (LPUs) optimized for high token-per-second streaming:

| Task Domain | Model Identifier | Rationale & Performance Characteristics |
| :--- | :--- | :--- |
| **Email Event Classification & Extraction** | `llama-3.3-70b-versatile` | Optimized for low-latency instruction following, high accuracy in classification, and reliable structured JSON output under constrained context windows. |
| **Deep Resume Parsing & ATS Evaluation** | `openai/gpt-oss-120b` | Superior reasoning across long, dense academic and professional documents; extracts nuanced project achievements, tech stacks, and career progression. |
| **Resume Builder Bullet Suggestion** | `llama-3.3-70b-versatile` | Near-instantaneous response times ($\sim 300\text{ms}$) for interactive user drafting sessions. |

### 2.2 System Prompts & Strict JSON Enforcement
To ensure deterministic downstream processing, LLM calls enforce strict JSON mode. A representative system prompt used during email extraction:

```text
You are an expert recruitment email analyst.
Your task is to analyze the provided raw email and extract structured job tracking information.
Return ONLY valid JSON matching this exact schema:
{
  "event_type": "APPLICATION_SUBMITTED" | "INTERVIEW_INVITATION" | "REJECTION" | "OFFER_EXTENDED" | "ASSESSMENT" | "UNKNOWN",
  "company_name": "string or null",
  "job_title": "string or null",
  "application_status": "APPLIED" | "INTERVIEW" | "REJECTED" | "OFFER" | "ASSESSMENT" | "UNKNOWN",
  "confidence": 0.0 to 1.0,
  "evidence_quote": "string excerpt from email",
  "action_required": boolean
}
Rules:
1. Do not invent company names or job titles if not present.
2. Distinguish clearly between promotional newsletters and real application confirmations.
3. If uncertain, classify as UNKNOWN with confidence < 0.5.
```

---

## 3. Two-Stage Email Classification Architecture

The email processing engine (`email_integration/services/`) solves the dual challenges of high email volume and the risk of hallucination through a two-stage pipeline.

```mermaid
flowchart TD
    Email[Raw Ingested MIME Message] --> HeaderClean[Header & Body Normalization]
    HeaderClean --> Stage1{Stage 1: Rule Pre-Filter}
    
    Stage1 -->|Known Non-Job Domain| MarkIgnored[ProcessingStatus: IGNORED]
    Stage1 -->|Matches Sender / Subject Pattern| Stage2[Stage 2: Groq LLM Inference]
    
    Stage2 --> JSONValidate{Valid JSON Schema?}
    JSONValidate -->|No| Fallback[Regex Heuristic Fallback]
    JSONValidate -->|Yes| ConfCheck{Confidence >= 0.70?}
    
    ConfCheck -->|No| Quarantine[Quarantine into EmailReviewItem Queue]
    ConfCheck -->|Yes| StateProg[Evaluate Safe State Progression]
    
    StateProg --> Commit[Update JobApplication & Log EmailEvent]
```

### 3.1 Stage 1: Deterministic Pre-Filtering
Before expending LLM tokens, messages pass through `RuleBasedClassifier`:
1. **Domain Whitelists:** Recognizes sender domains including `*@linkedin.com`, `*@indeed.com`, `*@greenhouse.io`, `*@lever.co`, `*@ashbyhq.com`, `*@smartrecruiters.com`, `*@myworkday.com`.
2. **Subject Pattern Matching:** Recognizes key recruitment phrases:
   * *"Your application was sent to..."*
   * *"Thank you for applying to..."*
   * *"Interview confirmation: [Company]..."*
   * *"Update on your candidacy at..."*
3. **Negative Filters:** Explicitly drops marketing, daily job alerts, and social digests (e.g. *"Jobs you may be interested in"*, *"10 people viewed your profile"*).

### 3.2 Stage 2: Semantic Extraction & Monotonic Progression
Once pre-filtered, the body is passed to Groq inference. The resulting structured entity is processed through:
* **Fuzzy & Exact Application Matching:** Compares extracted company against active user applications using string distance algorithms (Levenshtein distance $\le 2$ or domain match).
* **Monotonic State Machine Progression:**
  States follow a directed acyclic graph (DAG):
  $$\text{Applied} \longrightarrow \text{Viewed} \longrightarrow \text{Shortlisted} \longrightarrow \text{Assessment} \longrightarrow \text{Interview} \longrightarrow \text{Offer}$$
  Any detected event whose mapped state is historically prior to the current state of an application is recorded in `JobApplicationEmailEvent` for audit purposes but **does not regress** the application's current status.

---

## 4. Five-Pillar Composite Job Matching Algorithm

The matching algorithm (`applications/services/job_discovery/matching.py`) transforms subjective candidate evaluation into a transparent, reproducible mathematical score.

### 4.1 Mathematical Formulation
For a candidate resume $R$ and a job posting $J$, the composite match score $M(R, J) \in [0, 100]$ is computed as:

$$M(R, J) = w_{\text{req}} S_{\text{req}} + w_{\text{pref}} S_{\text{pref}} + w_{\text{exp}} S_{\text{exp}} + w_{\text{proj}} S_{\text{proj}} + w_{\text{edu}} S_{\text{edu}}$$

Where weights are calibrated to prioritize non-negotiable technical requirements:
$$\sum_{i} w_i = 0.50 + 0.15 + 0.15 + 0.10 + 0.10 = 1.00$$

### 4.2 Pillar Component Definitions
1. **Required Skills Alignment ($S_{\text{req}}$):**
   $$S_{\text{req}} = \frac{|K_{\text{candidate}} \cap K_{\text{req}}|}{|K_{\text{req}}|} \times 100$$
   Where $K_{\text{candidate}}$ is the set of verified candidate skills and $K_{\text{req}}$ is the set of mandatory skills extracted from the requisition.
2. **Preferred Skills Alignment ($S_{\text{pref}}$):**
   $$S_{\text{pref}} = \frac{|K_{\text{candidate}} \cap K_{\text{pref}}|}{|K_{\text{pref}}|} \times 100$$
3. **Experience Curve ($S_{\text{exp}}$):**
   $$S_{\text{exp}} = \begin{cases} 
   100 & \text{if } Y_{\text{candidate}} \ge Y_{\text{target}} \\
   \left( \frac{Y_{\text{candidate}}}{Y_{\text{target}}} \right) \times 100 & \text{if } Y_{\text{candidate}} < Y_{\text{target}} 
   \end{cases}$$
4. **Project Relevance ($S_{\text{proj}}$):** Cosine similarity between embedding vectors of candidate project descriptions and the target job domain.
5. **Education Alignment ($S_{\text{edu}}$):** Ordinal degree ladder comparison (Bachelors: 75, Masters: 90, PhD: 100 against job requirements).

---

## 5. Company Technology Intelligence & Confidence Scoring

The Company Intelligence Engine models company technology usage as a dynamic knowledge graph with decaying evidence.

### 5.1 Evidence Weighting Matrix
Different sources carry varying epistemic authority:

| Source Type | Weight ($w_i$) | Rationale |
| :--- | :---: | :--- |
| **GitHub Source Code** | $0.90$ | Verifiable open-source repositories and active dependency declarations. |
| **Job Description Requirements** | $0.70$ | Public hiring signals indicate active internal team tech stacks. |
| **Engineering Blog Post** | $0.60$ | High authority, but architectural articles may represent legacy architectures. |
| **Website Metadata** | $0.30$ | Client-side libraries detectable on public marketing sites. |

### 5.2 Temporal Decay Formulation
Technology signatures degrade if not corroborated over time:

$$C_{\text{agg}} = \min \left( 1.0, \sum_{i=1}^{N} w_i \cdot \exp\left( -\frac{\Delta t_i}{\tau} \right) \right)$$

* $\Delta t_i$: Elapsed days since evidence collection $t - t_i$.
* $\tau$: Half-life decay parameter (calibrated to $365$ days).
* Technologies with $C_{\text{agg}} \ge 0.70$ are flagged as `verified`. Technologies with $0.40 \le C_{\text{agg}} < 0.70$ are classified as `provisional`.
