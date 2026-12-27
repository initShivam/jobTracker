from django.contrib import admin
from .models import EmailAccount, EmailReviewItem, JobApplicationEmailEvent, ProcessedEmail


@admin.register(EmailAccount)
class EmailAccountAdmin(admin.ModelAdmin):
    list_display = ("email_address", "user", "provider", "is_active", "last_synced_at", "last_sync_status")
    list_filter = ("provider", "is_active", "last_sync_status")
    search_fields = ("email_address", "user__username")
    exclude = ("encrypted_refresh_token",)
    readonly_fields = ("connected_at", "last_synced_at")


@admin.register(ProcessedEmail)
class ProcessedEmailAdmin(admin.ModelAdmin):
    list_display = ("provider_message_id", "email_account", "subject", "event_type", "processing_status", "received_at")
    list_filter = ("processing_status", "event_type")
    search_fields = ("subject", "sender", "provider_message_id")
    readonly_fields = ("processed_at",)


@admin.register(JobApplicationEmailEvent)
class JobApplicationEmailEventAdmin(admin.ModelAdmin):
    list_display = ("application", "event_type", "detected_status", "event_timestamp", "confidence")
    list_filter = ("event_type", "detected_status")
    search_fields = ("application__company", "application__role", "event_type")


@admin.register(EmailReviewItem)
class EmailReviewItemAdmin(admin.ModelAdmin):
    list_display = ("user", "review_reason", "resolution_status", "created_at", "resolved_at")
    list_filter = ("resolution_status", "review_reason")
    search_fields = ("user__username", "review_reason")
