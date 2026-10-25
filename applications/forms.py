from django import forms
from django.core.exceptions import SuspiciousFileOperation
from django.db import models
import os

from .models import JobApplication, JobPreference, ResumeAnalysis
from .validators import validate_resume_upload


class JobApplicationForm(forms.ModelForm):

    class Meta:
        model = JobApplication

        exclude = [
            "user",
            "created_at",
            "updated_at",
        ]

        widgets = {
            "applied_date": forms.DateInput(
                attrs={"type": "date"}
            ),

            "deadline": forms.DateInput(
                attrs={"type": "date"}
            ),

            "interview_date": forms.DateTimeInput(
                attrs={
                    "type": "datetime-local"
                }
            ),

            "follow_up_date": forms.DateInput(
                attrs={"type": "date"}
            ),

            "notes": forms.Textarea(
                attrs={
                    "rows": 4
                }
            ),
        }

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        for field in self.fields.values():

            if isinstance(field.widget, forms.Select):

                field.widget.attrs["class"] = "form-select"

            else:

                field.widget.attrs["class"] = "form-control"

    def clean_resume(self):

        resume = self.cleaned_data.get("resume")

        if not resume:
            return resume

        allowed_extensions = [
            ".pdf",
            ".doc",
            ".docx",
        ]

        extension = os.path.splitext(
            resume.name
        )[1].lower()

        if extension not in allowed_extensions:

            raise forms.ValidationError(
                "Only PDF, DOC and DOCX files are allowed."
            )

        if resume.size > 5 * 1024 * 1024:

            raise forms.ValidationError(
                "Resume size cannot exceed 5 MB."
            )

        return resume


class ResumeAnalysisForm(forms.ModelForm):
    """Form for selecting a private resume source and job description."""

    resume_source = forms.ChoiceField(
        choices=[
            ("profile", "Use My Profile Resume"),
            ("upload", "Upload a Different Resume"),
            ("application", "Use an Application Resume"),
        ],
        # Older upload/application submissions did not include this field.
        required=False,
        widget=forms.RadioSelect,
    )
    job_description = forms.CharField(
        required=True,
        max_length=20000,
        widget=forms.Textarea(
            attrs={
                "rows": 10,
                "maxlength": 20000,
                "placeholder": (
                    "Paste the complete job description here, including "
                    "skills, experience, education, and responsibilities."
                ),
            }
        ),
        error_messages={"required": "Paste a job description before analyzing."},
    )
    resume_file = forms.FileField(
        required=False,
        label="Upload a resume",
        help_text="PDF or DOCX, up to 5 MB.",
    )
    existing_application = forms.ModelChoiceField(
        queryset=JobApplication.objects.none(),
        required=False,
        label="Reuse an existing resume",
        empty_label="Choose an existing uploaded resume",
    )

    class Meta:
        model = ResumeAnalysis
        fields = ["job_description"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = None
        if user is not None and user.is_authenticated:
            self.profile = getattr(user, "profile", None)
            self.fields["existing_application"].queryset = (
                JobApplication.objects.filter(user=user)
                .filter(
                    models.Q(resume__iendswith=".pdf")
                    | models.Q(resume__iendswith=".docx")
                )
                .order_by("-applied_date")
            )
        self.profile_resume_filename = (
            self.profile.resume_filename if self.profile else ""
        )
        self.initial.setdefault(
            "resume_source", "profile" if self.profile_resume_filename else "upload"
        )
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        self.fields["job_description"].widget.attrs["class"] = "form-control"

    def clean_job_description(self):
        description = " ".join(self.cleaned_data["job_description"].split())
        if not description:
            raise forms.ValidationError("Paste a job description before analyzing.")
        if len(description) < 20:
            raise forms.ValidationError(
                "The job description is too short to analyze reliably."
            )
        if len(description) > 20000:
            raise forms.ValidationError(
                "The job description cannot exceed 20,000 characters."
            )
        return description

    def clean_resume_file(self):
        return validate_resume_upload(self.cleaned_data.get("resume_file"))

    def clean(self):
        cleaned_data = super().clean()
        uploaded = cleaned_data.get("resume_file")
        existing = cleaned_data.get("existing_application")
        if "resume_source" in self.errors:
            return cleaned_data
        if hasattr(self.data, "getlist") and len(
            self.data.getlist("resume_source")
        ) > 1:
            self.add_error("resume_source", "Choose only one resume source.")
            return cleaned_data

        source = cleaned_data.get("resume_source") or (
            "application" if existing else "upload"
        )
        cleaned_data["resume_source"] = source
        if uploaded and existing:
            raise forms.ValidationError(
                "Choose a new upload or an existing resume, not both."
            )

        if source == "profile":
            if uploaded or existing:
                raise forms.ValidationError("Choose only one resume source.")
            if not self.profile or not self.profile.resume:
                self.add_error(
                    "resume_source",
                    "Your profile has no resume. Upload one on your profile page first.",
                )
            else:
                # Only the authenticated user's relationship supplies this file.
                # Check through storage, never a path or URL supplied by a client.
                try:
                    with self.profile.resume.open("rb") as resume:
                        validate_resume_upload(resume)
                except forms.ValidationError as exc:
                    self.add_error("resume_source", exc)
                except (OSError, ValueError, SuspiciousFileOperation):
                    self.add_error(
                        "resume_source",
                        "Your profile resume could not be opened. Upload it again on your profile page.",
                    )
        elif source == "upload":
            if existing:
                raise forms.ValidationError("Choose only one resume source.")
            if not uploaded:
                self.add_error("resume_file", "Upload a PDF or DOCX resume.")
        elif source == "application":
            if uploaded:
                raise forms.ValidationError("Choose only one resume source.")
            if not existing:
                self.add_error("existing_application", "Choose an existing resume.")
        return cleaned_data


class JobPreferenceForm(forms.ModelForm):
    """Persist explicit discovery preferences as bounded JSON lists."""

    target_roles = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Python Developer, Data Analyst"}),
        help_text="Separate roles with commas or new lines.",
    )
    locations = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Bengaluru, Mumbai"}),
    )
    countries = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "in, us, gb"}),
        help_text="Use country names or two-letter provider codes.",
    )
    employment_types = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Full-time, Internship"}),
    )
    excluded_terms = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "night shift, commission"}),
        help_text="Listings containing these terms are excluded.",
    )

    class Meta:
        model = JobPreference
        fields = [
            "target_roles",
            "locations",
            "countries",
            "remote_scope",
            "work_mode",
            "experience_level",
            "employment_types",
            "salary_min",
            "salary_currency",
            "excluded_terms",
        ]

    LIST_FIELDS = (
        "target_roles",
        "locations",
        "countries",
        "employment_types",
        "excluded_terms",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.LIST_FIELDS:
            value = self.instance.__dict__.get(name) or []
            self.initial[name] = ", ".join(str(item) for item in value)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    @staticmethod
    def _split(value: str) -> list[str]:
        values = []
        for item in value.replace("\n", ",").split(","):
            item = " ".join(item.split()).strip()
            if item and item not in values:
                values.append(item)
        if len(values) > 30:
            raise forms.ValidationError("Please provide no more than 30 values.")
        return values

    def clean_target_roles(self):
        return self._split(self.cleaned_data.get("target_roles", ""))

    def clean_locations(self):
        return self._split(self.cleaned_data.get("locations", ""))

    def clean_countries(self):
        return [item.casefold() for item in self._split(self.cleaned_data.get("countries", ""))]

    def clean_employment_types(self):
        return self._split(self.cleaned_data.get("employment_types", ""))

    def clean_excluded_terms(self):
        return self._split(self.cleaned_data.get("excluded_terms", ""))

    def save(self, commit=True):
        instance = super().save(commit=False)
        for name in self.LIST_FIELDS:
            setattr(instance, name, self.cleaned_data.get(name, []))
        if commit:
            instance.save()
        return instance


class JobMatchesFilterForm(forms.Form):
    query = forms.CharField(required=False, label="Search")
    work_mode = forms.ChoiceField(
        required=False,
        choices=[("", "All work modes"), ("remote", "Remote"), ("hybrid", "Hybrid"), ("onsite", "On-site")],
    )
    country = forms.CharField(required=False)
    source = forms.ChoiceField(
        required=False,
        choices=[
            ("", "All sources"),
            ("Adzuna", "Adzuna"),
            ("Greenhouse", "Greenhouse"),
            ("Ashby", "Ashby"),
            ("Jooble", "Jooble"),
            ("Lever", "Lever"),
            ("Demo fixtures", "Demo data"),
        ],
    )
    saved = forms.BooleanField(required=False)
    minimum_score = forms.DecimalField(required=False, min_value=0, max_value=100)
