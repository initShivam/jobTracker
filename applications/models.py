from django.db import models
from django.contrib.auth.models import User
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
        max_length=200
    )

    role = models.CharField(
        max_length=200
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
        max_length=150,
        blank=True
    )

    job_link = models.URLField(
        blank=True
    )

    application_source = models.CharField(
        max_length=50,
        choices=SOURCE_CHOICES,
        default="LinkedIn"
    )

    # Recruiter Details
    
    recruiter_name = models.CharField(
        max_length=150,
        blank=True
    )

    recruiter_email = models.EmailField(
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
    target_role = models.CharField(max_length=200, blank=True)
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
    company_name = models.CharField(max_length=200)
    description = models.TextField()
    location = models.CharField(max_length=200, blank=True)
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
    original_label = models.CharField(max_length=200)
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
