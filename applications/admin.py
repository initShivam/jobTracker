from django.contrib import admin

from .models import JobApplication


@admin.register(JobApplication)
class JobApplicationAdmin(admin.ModelAdmin):

    list_display = (
        "company",
        "role",
        "status",
        "application_source",
        "salary",
        "applied_date",
        "user",
    )

    list_display_links = (
        "company",
    )

    search_fields = (
    "company",
    "role",
    "user__username",
    "recruiter_name",
    "recruiter_email",
)

    list_filter = (
        "status",
        "application_source",
        "applied_date",
    )

    ordering = (
        "-applied_date",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )

    date_hierarchy = "applied_date"

    list_per_page = 20

    fieldsets = (
(
    "Application Information",
    {
        "fields": (
            "user",
            "company",
            "role",
            "status",
            "salary",
            "resume",
        )
    },
),
        (
            "Job Details",
            {
                "fields": (
                    "location",
                    "job_link",
                    "application_source",
                )
            },
        ),

        (
            "Recruiter Information",
            {
                "fields": (
                    "recruiter_name",
                    "recruiter_email",
                )
            },
        ),

        (
            "Important Dates",
            {
                "fields": (
                    "applied_date",
                    "deadline",
                    "interview_date",
                    "follow_up_date",
                )
            },
        ),

        (
            "Additional Information",
            {
                "fields": (
                    "notes",
                )
            },
        ),

        (
            "System Information",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                )
            },
        ),

    )