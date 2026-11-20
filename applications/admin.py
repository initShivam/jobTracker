from django.contrib import admin

from .models import (
    CandidateResumeSnapshot,
    JobApplication,
    JobPosting,
    JobPostingSource,
    JobProviderSync,
    JobPreference,
    JobRecommendation,
    JobSkillRequirement,
    SavedJob,
)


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


@admin.register(JobPosting)
class JobPostingAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "company_name",
        "source_name",
        "country",
        "work_mode",
        "is_active",
        "last_seen_at",
    )
    search_fields = ("title", "company_name", "location", "description")
    list_filter = ("source_name", "work_mode", "is_active", "requirements_status")
    readonly_fields = ("first_seen_at", "last_seen_at", "created_at", "updated_at")


@admin.register(JobPreference)
class JobPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "remote_scope", "work_mode", "experience_level", "updated_at")
    search_fields = ("user__username", "user__email")


@admin.register(JobRecommendation)
class JobRecommendationAdmin(admin.ModelAdmin):
    list_display = ("user", "posting", "score", "hard_disqualified", "score_version", "calculated_at")
    list_filter = ("hard_disqualified", "score_version")
    search_fields = ("user__username", "posting__title", "posting__company_name")


@admin.register(SavedJob)
class SavedJobAdmin(admin.ModelAdmin):
    list_display = ("user", "posting", "saved_at")
    search_fields = ("user__username", "posting__title", "posting__company_name")


admin.site.register(JobPostingSource)
admin.site.register(JobSkillRequirement)
admin.site.register(CandidateResumeSnapshot)


@admin.register(JobProviderSync)
class JobProviderSyncAdmin(admin.ModelAdmin):
    list_display = (
        "provider_name",
        "status",
        "started_at",
        "completed_at",
        "fetched",
        "created",
        "updated",
        "expired",
    )
    list_filter = ("provider_name", "status")
    search_fields = ("provider_name", "cycle_id")
    readonly_fields = (
        "cycle_id",
        "started_at",
        "completed_at",
        "fetched",
        "created",
        "updated",
        "expired",
        "rejected",
        "errors",
        "created_at",
    )


# ---------------------------------------------------------------------------
# Company Technology Intelligence Admin
# ---------------------------------------------------------------------------

from .models import (
    Company,
    CompanyFact,
    CompanySourceRecord,
    CompanyTechnology,
    DataSource,
    JobTechnology,
    ResearchRun,
    Technology,
    TechnologyEvidence,
)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "domain", "country", "identity_status", "website", "last_researched_at")
    list_filter = ("identity_status", "country")
    search_fields = ("name", "domain", "country")


@admin.register(CompanySourceRecord)
class CompanySourceRecordAdmin(admin.ModelAdmin):
    list_display = ("company", "data_source", "external_record_id", "last_seen_at")
    list_filter = ("data_source",)
    search_fields = ("company__name", "external_record_id")


@admin.register(CompanyFact)
class CompanyFactAdmin(admin.ModelAdmin):
    list_display = ("company", "fact_type", "fact_value", "verification_status", "confidence", "source_type")
    list_filter = ("fact_type", "verification_status", "source_type")
    search_fields = ("company__name", "fact_value")


@admin.register(Technology)
class TechnologyAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "created_at")
    list_filter = ("category",)
    search_fields = ("name",)


class TechnologyEvidenceInline(admin.TabularInline):
    model = TechnologyEvidence
    extra = 0
    readonly_fields = ("source_url", "source_type", "evidence_label", "collected_at")


@admin.register(CompanyTechnology)
class CompanyTechnologyAdmin(admin.ModelAdmin):
    list_display = ("company", "technology", "confidence", "evidence_label", "status", "last_verified_at")
    list_filter = ("evidence_label", "status", "technology__category")
    search_fields = ("company__name", "technology__name")
    inlines = [TechnologyEvidenceInline]


@admin.register(ResearchRun)
class ResearchRunAdmin(admin.ModelAdmin):
    list_display = ("company", "status", "technologies_found", "evidence_added", "started_at", "completed_at")
    list_filter = ("status",)
    search_fields = ("company__name",)


admin.site.register(DataSource)
admin.site.register(JobTechnology)

