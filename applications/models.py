from django.db import models
from django.contrib.auth.models import User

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
    """A private, persisted comparison between a resume and a job description."""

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
    # Only new uploads are stored here. Existing profile/application resumes
    # are referenced so deleting an analysis cannot delete those source files.
    resume = models.FileField(
        upload_to="analysis_resumes/",
        blank=True,
        null=True,
        storage=PrivateAnalysisStorage(),
    )
    job_description = models.TextField()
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
