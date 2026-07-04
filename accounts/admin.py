from django.contrib import admin

from .models import Profile


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "phone_number",
        "created_at",
        "updated_at",
    )

    list_display_links = (
        "user",
    )

    search_fields = (
        "user__username",
        "user__email",
        "phone_number",
    )

    list_filter = (
        "created_at",
        "updated_at",
    )

    ordering = (
        "user__username",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )

    list_per_page = 20

    fieldsets = (
        (
            "User Information",
            {
                "fields": (
                    "user",
                    "profile_picture",
                )
            },
        ),
        (
            "Personal Information",
            {
                "fields": (
                    "phone_number",
                    "date_of_birth",
                    "address",
                    "bio",
                )
            },
        ),
        (
            "Professional Links",
            {
                "fields": (
                    "linkedin",
                    "github",
                    "portfolio",
                )
            },
        ),
        (
            "Timestamps",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                )
            },
        ),
    )