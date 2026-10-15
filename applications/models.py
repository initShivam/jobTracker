from django.db import models
from django.contrib.auth.models import User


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