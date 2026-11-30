from django.db import models
from django.contrib.auth.models import User

from applications.storage import PrivateAnalysisStorage


class Profile(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="profile"
    )

    profile_picture = models.ImageField(
        upload_to="profile_pictures/",
        blank=True,
        null=True
    )

    resume = models.FileField(
        upload_to="profile_resumes/",
        storage=PrivateAnalysisStorage(),
        blank=True
    )

    phone_number = models.CharField(
        max_length=15,
        blank=True
    )

    date_of_birth = models.DateField(
        blank=True,
        null=True
    )

    address = models.TextField(
        blank=True
    )

    linkedin = models.URLField(
        blank=True
    )

    github = models.URLField(
        blank=True
    )

    portfolio = models.URLField(
        blank=True
    )

    headline = models.CharField(max_length=200, blank=True)

    other_links = models.JSONField(default=list, blank=True)

    bio = models.TextField(
        blank=True
    )

    email_verified = models.BooleanField(
        default=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ["user__username"]

    @property
    def resume_filename(self):
        if not self.resume:
            return ""
        return self.resume.name.replace("\\", "/").rsplit("/", 1)[-1]

    def __str__(self):
        return f"{self.user.username}'s Profile"
