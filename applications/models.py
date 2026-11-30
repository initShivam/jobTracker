from django.db import models
from django.conf import settings
from django.contrib.auth.models import User
from django.utils import timezone
import uuid

from .storage import PrivateAnalysisStorage


# Choices

STATUS_CHOICES = [
    ("Applied", "Applied"),
    ("Viewed", "Viewed"),
    ("Shortlisted", "Shortlisted"),
    ("Assessment", "Assessment"),
    ("Interview", "Interview"),
    ("HR Round", "HR Round"),
    ("Technical Round", "Technical Round"),
    ("Offer", "Offer"),
    ("Accepted", "Accepted"),
    ("Rejected", "Rejected"),
    ("Withdrawn", "Withdrawn"),
]

EMPLOYMENT_TYPES = [
    ("Full Time", "Full Time"),
    ("Internship", "Internship"),
    ("Part Time", "Part Time"),
    ("Remote", "Remote"),
    ("Hybrid", "Hybrid"),
    ("Contract", "Contract"),
]

SOURCE_CHOICES = [
    ("LinkedIn", "LinkedIn"),
    ("Indeed", "Indeed"),
    ("Naukri", "Naukri"),
    ("Referral", "Referral"),
    ("Company Website", "Company Website"),
    ("Other", "Other"),
]


ANALYSIS_STATUS_CHOICES = [
    ("processing", "Processing"),
    ("completed", "Completed"),
    ("failed", "Failed"),
]


JOB_WORK_MODE_CHOICES = [
    ("remote", "Remote"),
    ("hybrid", "Hybrid"),
    ("onsite", "On-site"),
    ("unknown", "Not specified"),
]

JOB_REQUIREMENT_STATUS_CHOICES = [
    ("pending", "Pending"),
    ("ready", "Ready"),
    ("unavailable", "Unavailable"),
]

JOB_SNAPSHOT_STATUS_CHOICES = [
    ("ready", "Ready"),
    ("failed", "Failed"),
]

JOB_PROVIDER_SYNC_STATUS_CHOICES = [
    ("running", "Running"),
    ("succeeded", "Succeeded"),
    ("partial", "Partial"),
    ("failed", "Failed"),
]

JOB_PREFERENCE_REMOTE_SCOPE_CHOICES = [
    ("india", "India"),
    ("worldwide_remote", "Worldwide remote"),
    ("anywhere", "India and worldwide remote"),
]

JOB_PREFERENCE_WORK_MODE_CHOICES = [
    ("any", "Any work mode"),
    *JOB_WORK_MODE_CHOICES[:3],
]

JOB_PREFERENCE_EXPERIENCE_CHOICES = [
    ("any", "Any experience level"),
    ("internship", "Internship"),
    ("fresher", "Fresher"),
    ("entry", "Entry level"),
    ("mid", "Mid level"),
    ("senior", "Senior level"),
]

JOB_REQUIREMENT_TYPE_CHOICES = [
    ("required", "Required"),
    ("preferred", "Preferred"),
    ("mentioned", "Mentioned"),
    ("unknown", "Unknown"),
]


# Job Application Model

class JobApplication(models.Model):

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="applications"
    )

    # Company Details
    
    company = models.CharField(
        max_length=255
    )

    role = models.CharField(
        max_length=500
    )

    employment_type = models.CharField(
        max_length=20,
        choices=EMPLOYMENT_TYPES,
        default="Full Time"
    )

    # Application Details
    
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default="Applied"
    )

    salary = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True
    )

    resume = models.FileField(
        upload_to="resumes/",
        blank=True,
        null=True
    )

    applied_date = models.DateField()

    deadline = models.DateField(
        blank=True,
        null=True
    )

    interview_date = models.DateTimeField(
        blank=True,
        null=True
    )

    follow_up_date = models.DateField(
        blank=True,
        null=True
    )

    # Job Details
    location = models.CharField(
        max_length=255,
        blank=True
    )

    job_link = models.URLField(
        max_length=1000,
        blank=True
    )

    application_source = models.CharField(
        max_length=50,
        choices=SOURCE_CHOICES,
        default="LinkedIn"
    )

    # Recruiter Details
    
    recruiter_name = models.CharField(
        max_length=255,
        blank=True
    )

    recruiter_email = models.EmailField(
        max_length=255,
        blank=True
    )

    # Notes
    notes = models.TextField(
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ["-applied_date"]
        indexes = [
            models.Index(fields=['user'], name='appl_user_idx'),
            models.Index(fields=['status'], name='appl_status_idx'),
            models.Index(fields=['employment_type'], name='appl_type_idx'),
            models.Index(fields=['application_source'], name='appl_source_idx'),
            models.Index(fields=['-applied_date'], name='appl_applied_date_idx'),
            models.Index(fields=['user', 'status'], name='appl_user_status_idx'),
            models.Index(fields=['interview_date'], name='appl_date_idx'),
        ]

    def __str__(self):
        return f"{self.company} - {self.role}"


class ResumeAnalysis(models.Model):
    """A private ATS compatibility review or job-specific resume match."""

    ANALYSIS_TYPE_CHOICES = [
        ("job_match", "Job-Specific Analysis"),
        ("ats", "ATS Score"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="resume_analyses",
    )
    source_application = models.ForeignKey(
        JobApplication,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="resume_analyses",
    )
    source_profile = models.ForeignKey(
        "accounts.Profile",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="resume_analyses",
    )
    source_job = models.ForeignKey(
        "JobPosting",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="resume_analyses",
    )
    # Only new uploads are stored here. Existing profile/application resumes
    # are referenced so deleting an analysis cannot delete those source files.
    resume = models.FileField(
        upload_to="analysis_resumes/",
        blank=True,
        null=True,
        storage=PrivateAnalysisStorage(),
    )
    analysis_type = models.CharField(max_length=20, choices=ANALYSIS_TYPE_CHOICES, default="job_match", db_index=True)
    scoring_model_version = models.CharField(max_length=30, default="job_match_v1")
    job_description = models.TextField(blank=True, default="")
    parsed_resume = models.JSONField(default=dict, blank=True)
    parsed_job = models.JSONField(default=dict, blank=True)
    match_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
    )
    matching_skills = models.JSONField(default=list, blank=True)
    missing_skills = models.JSONField(default=list, blank=True)
    experience_analysis = models.JSONField(default=dict, blank=True)
    education_analysis = models.JSONField(default=dict, blank=True)
    project_analysis = models.JSONField(default=list, blank=True)
    score_factors = models.JSONField(default=list, blank=True)
    # Evidence coverage is separate from the normalized match score.  A score
    # can be calculated from applicable components while one or more stated
    # requirements remain unevaluable due to incomplete extraction.
    score_confidence = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
    )
    score_status = models.CharField(
        max_length=32,
        default="insufficient_information",
    )
    improvement_suggestions = models.JSONField(default=list, blank=True)
    final_verdict = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=ANALYSIS_STATUS_CHOICES,
        default="processing",
    )
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="resume_analysis_user_idx"),
            models.Index(fields=["status"], name="resume_analysis_status_idx"),
        ]

    def __str__(self):
        return f"Resume analysis #{self.pk} for {self.user.username}"

    def delete(self, *args, **kwargs):
        stored_resume = self.resume
        super().delete(*args, **kwargs)
        if stored_resume:
            stored_resume.delete(save=False)


class Resume(models.Model):
    """Structured, user-owned resume content kept separate from its template."""

    STATUS_CHOICES = [("draft", "Draft"), ("final", "Final")]
    TEMPLATE_CHOICES = [
        ("ats_classic", "ATS Classic"),
        ("modern", "Modern Professional"),
        ("technical", "Technical Resume"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="resumes")
    title = models.CharField(max_length=160, default="My Resume")
    content = models.JSONField(default=dict, blank=True)
    target_role = models.CharField(max_length=255, blank=True)
    template = models.CharField(max_length=24, choices=TEMPLATE_CHOICES, default="ats_classic")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="draft")
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, blank=True, null=True, related_name="versions")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["user", "-updated_at"], name="resume_owner_updated_idx")]

    def __str__(self):
        return f"{self.title} ({self.user.username})"


class JobPosting(models.Model):
    """A normalized external job listing retained for recommendations."""

    title = models.CharField(max_length=300)
    company_name = models.CharField(max_length=255)
    description = models.TextField()
    location = models.CharField(max_length=255, blank=True)
    country = models.CharField(max_length=100, blank=True)
    work_mode = models.CharField(
        max_length=20,
        choices=JOB_WORK_MODE_CHOICES,
        default="unknown",
    )
    employment_type = models.CharField(max_length=80, blank=True)
    experience_level = models.CharField(max_length=80, blank=True)
    salary_min = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True,
    )
    salary_max = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True,
    )
    salary_currency = models.CharField(max_length=10, blank=True)
    original_url = models.URLField(max_length=1000)
    canonical_url = models.URLField(max_length=1000, unique=True)
    source_name = models.CharField(max_length=50)
    source_job_id = models.CharField(max_length=200, blank=True)
    description_fingerprint = models.CharField(max_length=64)
    posted_at = models.DateTimeField(blank=True, null=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    requirements = models.JSONField(default=dict, blank=True)
    requirements_status = models.CharField(
        max_length=20,
        choices=JOB_REQUIREMENT_STATUS_CHOICES,
        default="pending",
    )
    requirements_extracted_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-posted_at", "-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_name", "source_job_id"],
                condition=~models.Q(source_job_id=""),
                name="job_posting_source_id_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["is_active", "-last_seen_at"], name="job_posting_active_idx"),
            models.Index(fields=["country", "work_mode"], name="job_posting_location_idx"),
            models.Index(fields=["description_fingerprint"], name="job_posting_fingerprint_idx"),
        ]

    def __str__(self):
        return f"{self.title} at {self.company_name}"


class JobPostingSource(models.Model):
    """Preserve every permitted provider attribution for a normalized posting."""

    posting = models.ForeignKey(
        JobPosting,
        on_delete=models.CASCADE,
        related_name="sources",
    )
    source_name = models.CharField(max_length=50)
    source_job_id = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(max_length=1000)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_name", "source_job_id"],
                condition=~models.Q(source_job_id=""),
                name="job_source_provider_id_unique",
            ),
            models.UniqueConstraint(
                fields=["posting", "source_url"],
                name="job_source_posting_url_unique",
            ),
        ]

    def __str__(self):
        return f"{self.source_name}: {self.source_url}"


class JobSkillRequirement(models.Model):
    """A normalized requirement extracted from one job description."""

    posting = models.ForeignKey(
        JobPosting,
        on_delete=models.CASCADE,
        related_name="skill_requirements",
    )
    normalized_skill = models.CharField(max_length=160)
    original_label = models.CharField(max_length=255)
    requirement_type = models.CharField(
        max_length=20,
        choices=JOB_REQUIREMENT_TYPE_CHOICES,
        default="unknown",
    )
    evidence_excerpt = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["posting", "normalized_skill", "requirement_type"],
                name="job_skill_requirement_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["normalized_skill"], name="job_skill_normalized_idx"),
        ]

    def __str__(self):
        return f"{self.original_label} ({self.requirement_type})"


class JobPreference(models.Model):
    """The authenticated user's explicit discovery and ranking preferences."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="job_preference",
    )
    target_roles = models.JSONField(default=list, blank=True)
    locations = models.JSONField(default=list, blank=True)
    countries = models.JSONField(default=list, blank=True)
    remote_scope = models.CharField(
        max_length=30,
        choices=JOB_PREFERENCE_REMOTE_SCOPE_CHOICES,
        default="anywhere",
    )
    work_mode = models.CharField(
        max_length=20,
        choices=JOB_PREFERENCE_WORK_MODE_CHOICES,
        default="any",
    )
    experience_level = models.CharField(
        max_length=20,
        choices=JOB_PREFERENCE_EXPERIENCE_CHOICES,
        default="any",
    )
    employment_types = models.JSONField(default=list, blank=True)
    salary_min = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True,
    )
    salary_currency = models.CharField(max_length=10, default="INR", blank=True)
    excluded_terms = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Job preferences for {self.user.username}"


class CandidateResumeSnapshot(models.Model):
    """Cached structured evidence parsed from the user's saved profile resume."""

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="resume_snapshot",
    )
    source_profile = models.ForeignKey(
        "accounts.Profile",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="resume_snapshots",
    )
    resume_fingerprint = models.CharField(max_length=64, blank=True)
    parsed_resume = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20,
        choices=JOB_SNAPSHOT_STATUS_CHOICES,
        default="ready",
    )
    error_message = models.TextField(blank=True)
    parsed_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Resume evidence for {self.user.username}"


class JobRecommendation(models.Model):
    """A deterministic, versioned match between a user and a job posting."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="job_recommendations",
    )
    posting = models.ForeignKey(
        JobPosting,
        on_delete=models.CASCADE,
        related_name="recommendations",
    )
    score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
    )
    score_version = models.CharField(max_length=30, default="v1")
    score_breakdown = models.JSONField(default=dict, blank=True)
    hard_disqualified = models.BooleanField(default=False)
    matched_skills = models.JSONField(default=list, blank=True)
    missing_skills = models.JSONField(default=list, blank=True)
    unverified_requirements = models.JSONField(default=list, blank=True)
    explanation = models.TextField(blank=True)
    calculated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score", "-calculated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "posting"],
                name="job_recommendation_user_posting_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "hard_disqualified", "-score"], name="job_recommendation_score_idx"),
        ]

    def __str__(self):
        return f"{self.score}% match: {self.posting}"


class SavedJob(models.Model):
    """A user's private bookmark for a discovered job."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="saved_jobs",
    )
    posting = models.ForeignKey(
        JobPosting,
        on_delete=models.CASCADE,
        related_name="saved_by",
    )
    note = models.TextField(blank=True)
    saved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-saved_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "posting"],
                name="saved_job_user_posting_unique",
            ),
        ]

    def __str__(self):
        return f"Saved by {self.user.username}: {self.posting}"


class JobProviderSync(models.Model):
    """Auditable result of one provider synchronization attempt."""

    cycle_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    provider_name = models.CharField(max_length=50)
    status = models.CharField(
        max_length=20,
        choices=JOB_PROVIDER_SYNC_STATUS_CHOICES,
        default="running",
    )
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(blank=True, null=True)
    fetched = models.PositiveIntegerField(default=0)
    created = models.PositiveIntegerField(default=0)
    updated = models.PositiveIntegerField(default=0)
    expired = models.PositiveIntegerField(default=0)
    rejected = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-started_at", "provider_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["cycle_id", "provider_name"],
                name="job_provider_sync_cycle_provider_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["provider_name", "status", "-started_at"],
                name="job_provider_sync_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.provider_name} sync {self.status} ({self.started_at:%Y-%m-%d %H:%M:%S})"


# ---------------------------------------------------------------------------
# Company Technology Intelligence
# ---------------------------------------------------------------------------

TECH_CATEGORY_CHOICES = [
    ("language", "Programming Language"),
    ("frontend", "Frontend"),
    ("backend", "Backend / Framework"),
    ("database", "Database / Storage"),
    ("cloud", "Cloud"),
    ("devops", "DevOps / Infrastructure"),
    ("ai_ml", "AI / ML"),
    ("data", "Data Engineering"),
    ("mobile", "Mobile"),
    ("tool", "Development Tool"),
    ("architecture", "Architecture / API"),
    ("other", "Other"),
]

EVIDENCE_LABEL_CHOICES = [
    ("officially_stated", "Officially stated"),
    ("repository_derived", "Repository-derived"),
    ("job_derived", "Job-derived"),
    ("community_reported", "Community-reported"),
    ("website_detected", "Website-detected"),
]

COMPANY_TECH_STATUS_CHOICES = [
    ("active", "Active"),
    ("stale", "Stale"),
    ("unverified", "Unverified"),
]

RESEARCH_RUN_STATUS_CHOICES = [
    ("running", "Running"),
    ("succeeded", "Succeeded"),
    ("partial", "Partial"),
    ("failed", "Failed"),
]

DATA_SOURCE_TYPE_CHOICES = [
    ("github_api", "GitHub API"),
    ("website", "Company Website"),
    ("engineering_blog", "Engineering Blog"),
    ("job_description", "Job Description"),
    ("wikidata", "Wikidata"),
    ("opencorporates", "OpenCorporates"),
    ("stackshare", "StackShare"),
    ("builtwith", "BuiltWith"),
    ("wappalyzer", "Wappalyzer"),
]

COMPANY_IDENTITY_STATUS_CHOICES = [
    ("provisional", "Provisional"),
    ("verified", "Verified"),
    ("disputed", "Disputed"),
]

FACT_TYPE_CHOICES = [
    ("description", "Description"),
    ("industry", "Industry"),
    ("headquarters", "Headquarters"),
    ("country", "Country"),
    ("founded_year", "Founded Year"),
    ("products", "Products"),
    ("services", "Services"),
    ("employee_range", "Employee Range"),
    ("revenue_range", "Revenue Range"),
    ("other", "Other"),
]

FACT_VERIFICATION_STATUS_CHOICES = [
    ("verified_source", "Verified from attributable source"),
    ("corroborated", "Corroborated across multiple sources"),
    ("detected", "Automatically detected signal"),
    ("unverified", "Unverified / weak evidence"),
    ("stale", "Stale / outdated"),
    ("conflicting", "Conflicting evidence"),
]


class Company(models.Model):
    """One canonical record per company, identified primarily by its official domain."""

    name = models.CharField(max_length=255)
    domain = models.CharField(max_length=255, unique=True)
    website = models.URLField(max_length=500, blank=True)
    country = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        help_text="Primary country of operations or registration (e.g. 'India', 'United States')",
    )
    headquarters = models.CharField(
        max_length=255,
        blank=True,
        help_text="City and region of corporate headquarters",
    )
    industry = models.CharField(
        max_length=150,
        blank=True,
        db_index=True,
        help_text="Primary industry or sector",
    )
    identity_status = models.CharField(
        max_length=20,
        choices=COMPANY_IDENTITY_STATUS_CHOICES,
        default="provisional",
        db_index=True,
        help_text="provisional: automated import/discovery; verified: verified identity",
    )
    provisional_source = models.CharField(
        max_length=50,
        blank=True,
        help_text="Initial source that created this company record (e.g. 'wikidata', 'job_posting')",
    )
    github_org = models.CharField(
        max_length=100,
        blank=True,
        help_text="GitHub organisation slug, e.g. 'google'",
    )
    engineering_blog_url = models.URLField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    last_researched_at = models.DateTimeField(blank=True, null=True)
    first_discovered_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "companies"
        indexes = [
            models.Index(fields=["domain"], name="company_domain_idx"),
            models.Index(fields=["name"], name="company_name_idx"),
            models.Index(fields=["country"], name="company_country_idx"),
            models.Index(fields=["identity_status"], name="company_id_status_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.domain})"


class Technology(models.Model):
    """Canonical technology catalog — one row per technology."""

    name = models.CharField(max_length=160, unique=True)
    category = models.CharField(
        max_length=20,
        choices=TECH_CATEGORY_CHOICES,
        default="other",
        db_index=True,
    )
    # Aliases stored as a list of lowercase strings, e.g. ["js", "ecmascript"]
    aliases = models.JSONField(default=list, blank=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "technologies"
        indexes = [
            models.Index(fields=["category"], name="technology_category_idx"),
        ]

    def __str__(self):
        return self.name


class CompanyTechnology(models.Model):
    """Aggregated relationship between a company and a technology."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="company_technologies",
    )
    technology = models.ForeignKey(
        Technology,
        on_delete=models.CASCADE,
        related_name="company_technologies",
    )
    # Best evidence label across all evidence rows
    evidence_label = models.CharField(
        max_length=25,
        choices=EVIDENCE_LABEL_CHOICES,
        default="job_derived",
    )
    # Confidence in [0.0, 1.0] computed by the confidence service
    confidence = models.DecimalField(
        max_digits=4,
        decimal_places=3,
        default=0,
    )
    status = models.CharField(
        max_length=15,
        choices=COMPANY_TECH_STATUS_CHOICES,
        default="active",
    )
    # Optional team/product context extracted from evidence
    team_context = models.CharField(max_length=200, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_verified_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "technology"],
                name="company_technology_unique",
            ),
        ]
        ordering = ["-confidence", "technology__name"]
        indexes = [
            models.Index(
                fields=["company", "-confidence"],
                name="company_technology_score_idx",
            ),
        ]

    def __str__(self):
        return f"{self.company.name} uses {self.technology.name} ({self.confidence:.0%})"


class TechnologyEvidence(models.Model):
    """Individual evidence record backing one CompanyTechnology finding."""

    company_technology = models.ForeignKey(
        CompanyTechnology,
        on_delete=models.CASCADE,
        related_name="evidence",
    )
    source_url = models.URLField(max_length=1000)
    evidence_text = models.TextField(
        help_text="Verbatim excerpt or description of the evidence",
    )
    source_type = models.CharField(
        max_length=25,
        choices=DATA_SOURCE_TYPE_CHOICES,
    )
    evidence_label = models.CharField(
        max_length=25,
        choices=EVIDENCE_LABEL_CHOICES,
    )
    # Optional: team/product this evidence belongs to
    team_context = models.CharField(max_length=200, blank=True)
    # Date the source content was published (if known)
    source_published_at = models.DateTimeField(blank=True, null=True)
    collected_at = models.DateTimeField(auto_now_add=True)
    extraction_method = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [
            models.Index(
                fields=["company_technology", "-collected_at"],
                name="tech_evidence_ct_idx",
            ),
        ]

    def __str__(self):
        return f"Evidence for {self.company_technology} via {self.source_type}"


class JobTechnology(models.Model):
    """Technologies explicitly extracted from one job description."""

    posting = models.ForeignKey(
        "JobPosting",
        on_delete=models.CASCADE,
        related_name="job_technologies",
    )
    technology = models.ForeignKey(
        Technology,
        on_delete=models.CASCADE,
        related_name="job_technologies",
    )
    is_required = models.BooleanField(
        default=False,
        help_text="True when the job description marks this as required (not just preferred)",
    )
    evidence_text = models.CharField(max_length=500, blank=True)
    extracted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["posting", "technology"],
                name="job_technology_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["technology"], name="job_technology_tech_idx"),
        ]

    def __str__(self):
        req = "required" if self.is_required else "preferred"
        return f"{self.technology.name} ({req}) in {self.posting}"


class DataSource(models.Model):
    """Configuration record for each permitted intelligence source."""

    name = models.CharField(max_length=50, unique=True)
    source_type = models.CharField(
        max_length=25,
        choices=DATA_SOURCE_TYPE_CHOICES,
    )
    terms_url = models.URLField(max_length=500, blank=True)
    enabled = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        status = "enabled" if self.enabled else "disabled"
        return f"{self.name} ({self.source_type}, {status})"


class ResearchRun(models.Model):
    """Audit log for one research attempt on a company."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="research_runs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="research_runs",
    )
    status = models.CharField(
        max_length=15,
        choices=RESEARCH_RUN_STATUS_CHOICES,
        default="running",
    )
    sources_attempted = models.JSONField(default=list, blank=True)
    sources_succeeded = models.JSONField(default=list, blank=True)
    technologies_found = models.PositiveIntegerField(default=0)
    evidence_added = models.PositiveIntegerField(default=0)
    errors = models.JSONField(default=list, blank=True)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [
            models.Index(
                fields=["company", "-started_at"],
                name="research_run_company_idx",
            ),
            models.Index(fields=["status"], name="research_run_status_idx"),
            models.Index(fields=["user", "-started_at"], name="research_run_user_idx"),
        ]

    def __str__(self):
        return f"Research run for {self.company.name} — {self.status} ({self.started_at:%Y-%m-%d})"


class CompanySourceRecord(models.Model):
    """External source identity linking a Company to an external discovery or registry system.
    
    Prevents repeated imports and preserves provenance (e.g. Wikidata QID, OpenCorporates ID).
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="source_records",
    )
    data_source = models.ForeignKey(
        DataSource,
        on_delete=models.CASCADE,
        related_name="company_records",
    )
    external_record_id = models.CharField(
        max_length=255,
        help_text="External identifier from the source, e.g. 'Q95' for Wikidata or 'in/123456'",
    )
    source_url = models.URLField(max_length=1000, blank=True)
    raw_payload = models.JSONField(
        default=dict,
        blank=True,
        help_text="Safely normalized source record snapshot at the time of retrieval",
    )
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["data_source", "external_record_id"],
                name="company_source_record_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["data_source", "external_record_id"],
                name="comp_src_rec_lookup_idx",
            ),
            models.Index(fields=["company"], name="comp_src_rec_company_idx"),
        ]

    def __str__(self):
        return f"{self.data_source.name} record for {self.company.name} ({self.external_record_id})"


class CompanyFact(models.Model):
    """General company facts (headquarters, founded year, employee count, industry, products).
    
    Stores non-technology factual claims with source evidence and verification status.
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="facts",
    )
    fact_type = models.CharField(
        max_length=30,
        choices=FACT_TYPE_CHOICES,
        db_index=True,
    )
    fact_value = models.TextField(
        help_text="Normalized or formatted value of this fact",
    )
    original_value = models.TextField(
        blank=True,
        help_text="Raw or unnormalized value as reported by the source",
    )
    source_url = models.URLField(max_length=1000, blank=True)
    source_type = models.CharField(
        max_length=25,
        choices=DATA_SOURCE_TYPE_CHOICES,
    )
    evidence_text = models.TextField(
        blank=True,
        help_text="Excerpt or supporting evidence text",
    )
    confidence = models.DecimalField(
        max_digits=4,
        decimal_places=3,
        default=0.700,
    )
    verification_status = models.CharField(
        max_length=25,
        choices=FACT_VERIFICATION_STATUS_CHOICES,
        default="verified_source",
    )
    observed_at = models.DateTimeField(blank=True, null=True)
    collected_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["company", "fact_type", "-confidence"]
        indexes = [
            models.Index(fields=["company", "fact_type"], name="company_fact_comp_type_idx"),
            models.Index(fields=["fact_type", "verification_status"], name="company_fact_type_stat_idx"),
        ]

    def __str__(self):
        return f"{self.company.name} — {self.fact_type}: {self.fact_value[:40]}"


class CompanyDiscoveryCursor(models.Model):
    """Durable database persistence for batch discovery pagination cursors.

    Prevents restarting from offset 0 across worker or cache restarts.
    """

    source_name = models.CharField(max_length=50, default="wikidata")
    country_code = models.CharField(max_length=10)
    current_offset = models.PositiveIntegerField(default=0)
    records_discovered = models.PositiveIntegerField(default=0)
    last_run_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_name", "country_code"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_name", "country_code"],
                name="company_discovery_cursor_unique",
            )
        ]
        indexes = [
            models.Index(fields=["source_name", "country_code"], name="comp_disc_cursor_idx"),
        ]

    def __str__(self):
        return f"{self.source_name}:{self.country_code} (offset={self.current_offset})"


class CompanyIntel(models.Model):
    """User-specific company intelligence report, notes, and research data."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="company_intelligence",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="user_intelligence",
    )
    company_name = models.CharField(max_length=255)
    research_data = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["user", "company_name"], name="company_intel_user_name_idx"),
            models.Index(fields=["user", "-updated_at"], name="company_intel_user_time_idx"),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.company_name}"


class SavedCompany(models.Model):
    """User-specific bookmarked or saved company."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_companies",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="saved_by_users",
    )
    note = models.TextField(blank=True, default="")
    saved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "company")
        ordering = ["-saved_at"]
        indexes = [
            models.Index(fields=["user", "-saved_at"], name="saved_comp_user_time_idx"),
        ]

    def __str__(self):
        return f"{self.user.username} saved {self.company.name}"


class UserActivityLog(models.Model):
    """User-specific activity log tracking actions across the application."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="activity_logs",
    )
    activity_type = models.CharField(max_length=50)  # e.g., 'application', 'resume', 'company_intel', 'job_search'
    action = models.CharField(max_length=100)
    description = models.CharField(max_length=255)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="user_act_user_time_idx"),
            models.Index(fields=["user", "activity_type"], name="user_act_user_type_idx"),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.action} ({self.activity_type})"


class UserSearchHistory(models.Model):
    """User-specific search history for jobs, companies, and discovery."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="search_history",
    )
    search_type = models.CharField(max_length=50)  # 'company', 'job'
    query = models.CharField(max_length=255)
    filters = models.JSONField(default=dict, blank=True)
    results_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="user_search_user_time_idx"),
            models.Index(fields=["user", "search_type"], name="user_search_user_type_idx"),
        ]

    def __str__(self):
        return f"{self.user.username} searched '{self.query}' ({self.search_type})"

