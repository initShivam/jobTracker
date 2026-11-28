from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class EmailAccount(models.Model):
    """Connected external email account (e.g. Gmail) belonging to a user."""

    PROVIDER_CHOICES = [
        ("gmail", "Google Gmail"),
    ]

    SYNC_STATUS_CHOICES = [
        ("never_synced", "Never Synced"),
        ("running", "Syncing..."),
        ("success", "Success"),
        ("partial", "Partial Success"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="email_accounts",
    )
    provider = models.CharField(
        max_length=32,
        choices=PROVIDER_CHOICES,
        default="gmail",
    )
    email_address = models.EmailField(
        max_length=255,
    )
    encrypted_refresh_token = models.TextField(
        help_text="Encrypted OAuth refresh token",
    )
    granted_scopes = models.TextField(
        blank=True,
        default="",
        help_text="Space-separated list of scopes granted by OAuth provider",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this connection is currently active for sync",
    )
    connected_at = models.DateTimeField(
        auto_now_add=True,
    )
    last_synced_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    sync_cursor = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Gmail historyId or sync cursor for incremental updates",
    )
    last_sync_status = models.CharField(
        max_length=32,
        choices=SYNC_STATUS_CHOICES,
        default="never_synced",
    )
    last_sync_error = models.TextField(
        blank=True,
        default="",
        help_text="Sanitized error message without secrets or PII",
    )
    emails_processed_count = models.PositiveIntegerField(
        default=0,
    )
    applications_imported_count = models.PositiveIntegerField(
        default=0,
    )
    updates_detected_count = models.PositiveIntegerField(
        default=0,
    )

    class Meta:
        ordering = ["-connected_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "email_address", "provider"],
                name="unique_user_email_provider",
            )
        ]

    def __str__(self):
        return f"{self.email_address} ({self.user.username})"


class ProcessedEmail(models.Model):
    """Metadata and processing outcome of an ingested email."""

    PROCESSING_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processed", "Processed"),
        ("review_required", "Review Required"),
        ("ignored", "Ignored"),
        ("failed", "Failed"),
    ]

    email_account = models.ForeignKey(
        EmailAccount,
        on_delete=models.CASCADE,
        related_name="processed_emails",
    )
    provider_message_id = models.CharField(
        max_length=128,
        db_index=True,
    )
    provider_thread_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
    )
    received_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    sender = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    subject = models.CharField(
        max_length=500,
        blank=True,
        default="",
    )
    snippet = models.CharField(
        max_length=500,
        blank=True,
        default="",
    )
    processing_status = models.CharField(
        max_length=32,
        choices=PROCESSING_STATUS_CHOICES,
        default="pending",
    )
    event_type = models.CharField(
        max_length=64,
        blank=True,
        default="",
    )
    detected_company = models.CharField(
        max_length=200,
        blank=True,
        default="",
    )
    detected_role = models.CharField(
        max_length=200,
        blank=True,
        default="",
    )
    classification_confidence = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    processing_error = models.TextField(
        blank=True,
        default="",
    )
    processed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["-received_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["email_account", "provider_message_id"],
                name="unique_account_provider_message",
            )
        ]
        indexes = [
            models.Index(fields=["email_account", "received_at"], name="idx_proc_email_account_recv"),
            models.Index(fields=["processing_status"], name="idx_proc_email_status"),
            models.Index(fields=["event_type"], name="idx_proc_email_event_type"),
        ]

    def __str__(self):
        return f"Msg {self.provider_message_id}: {self.subject[:40]}"


class JobApplicationEmailEvent(models.Model):
    """Auditable log of an email-driven event linked to a JobApplication."""

    application = models.ForeignKey(
        "applications.JobApplication",
        on_delete=models.CASCADE,
        related_name="email_events",
    )
    processed_email = models.ForeignKey(
        ProcessedEmail,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="application_events",
    )
    event_type = models.CharField(
        max_length=64,
    )
    detected_status = models.CharField(
        max_length=32,
        blank=True,
        default="",
    )
    event_timestamp = models.DateTimeField()
    confidence = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
    )
    evidence_summary = models.TextField(
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["-event_timestamp", "-created_at"]
        indexes = [
            models.Index(fields=["application", "-event_timestamp"], name="idx_event_app_ts"),
            models.Index(fields=["event_type"], name="idx_event_type"),
        ]

    def __str__(self):
        return f"{self.event_type} on {self.application} ({self.event_timestamp})"


class EmailReviewItem(models.Model):
    """Review queue item for low-confidence classifications, ambiguous matches, or updates."""

    RESOLUTION_STATUS_CHOICES = [
        ("pending", "Pending Review"),
        ("confirmed", "Confirmed"),
        ("dismissed", "Dismissed"),
        ("merged", "Merged to Existing"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="email_review_items",
    )
    processed_email = models.ForeignKey(
        ProcessedEmail,
        on_delete=models.CASCADE,
        related_name="review_items",
    )
    candidate_application = models.ForeignKey(
        "applications.JobApplication",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_review_candidates",
    )
    review_reason = models.CharField(
        max_length=255,
    )
    extracted_data = models.JSONField(
        default=dict,
        blank=True,
    )
    resolution_status = models.CharField(
        max_length=32,
        choices=RESOLUTION_STATUS_CHOICES,
        default="pending",
    )
    resolution_notes = models.TextField(
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
    )
    resolved_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "resolution_status"], name="idx_review_user_status"),
        ]

    def __str__(self):
        return f"Review ({self.review_reason}) for {self.user.username}"
