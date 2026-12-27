from django import forms
from django.core.exceptions import SuspiciousFileOperation
from django.db import models
import os

from .models import JobApplication, JobPosting, JobPreference, Resume, ResumeAnalysis
from .validators import validate_resume_upload


class StructuredResumeForm(forms.ModelForm):
    """Resume metadata form; end users edit structured fields in the guided wizard."""

    class Meta:
        model = Resume
        fields = ["title", "target_role", "template", "status"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "target_role": forms.TextInput(attrs={"class": "form-control"}),
            "template": forms.Select(attrs={"class": "form-select"}),
            "status": forms.Select(attrs={"class": "form-select"}),
        }


class ResumeImportForm(forms.Form):
    SOURCE_CHOICES = [("profile", "Use my profile resume"), ("upload", "Upload a PDF or DOCX")]
    source = forms.ChoiceField(choices=SOURCE_CHOICES, initial="profile")
    resume_file = forms.FileField(required=False, validators=[validate_resume_upload])

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("source")
        uploaded = cleaned.get("resume_file")
        if source == "upload" and not uploaded:
            self.add_error("resume_file", "Choose a PDF or DOCX resume to import.")
        if source == "profile" and not getattr(getattr(self.user, "profile", None), "resume", None):
            self.add_error("source", "Your profile does not have a saved resume yet.")
        if source == "profile" and uploaded:
            self.add_error("resume_file", "Choose one resume source at a time.")
        return cleaned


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

        raw_name = getattr(resume, "name", "")
        if not raw_name or "\x00" in raw_name:
            raise forms.ValidationError("Filename contains invalid or unsafe characters.")

        sanitized = raw_name.replace("\\", "/")
        base_name = os.path.basename(sanitized)
        if not base_name or ".." in sanitized:
            raise forms.ValidationError("Filename attempts unsafe path traversal.")

        extension = os.path.splitext(base_name)[1].lower()
        if extension not in {".pdf", ".doc", ".docx"}:
            raise forms.ValidationError("Only PDF, DOC and DOCX files are allowed.")

        content_type = getattr(resume, "content_type", None)
        if content_type:
            ct = content_type.lower().split(";")[0].strip()
            if ct in {
                "text/html",
                "text/javascript",
                "application/javascript",
                "application/x-javascript",
                "application/x-sh",
                "application/x-executable",
                "application/x-msdos-program",
                "application/x-bat",
            }:
                raise forms.ValidationError("The selected file format is not permitted.")

        if resume.size == 0:
            raise forms.ValidationError("The uploaded file is empty.")

        if resume.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Resume size cannot exceed 5 MB.")

        if extension in {".pdf", ".docx"}:
            return validate_resume_upload(resume)

        return resume


class ResumeAnalysisForm(forms.ModelForm):
    """Form for ATS-only or job-specific analysis of an owned resume source."""

    analysis_type = forms.ChoiceField(choices=ResumeAnalysis.ANALYSIS_TYPE_CHOICES, required=False, initial="job_match")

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
        required=False,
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
    job_posting = forms.ModelChoiceField(queryset=JobPosting.objects.none(), required=False, label="Use a saved job listing", empty_label="Choose a saved job (optional)")

    class Meta:
        model = ResumeAnalysis
        fields = ["analysis_type", "job_description"]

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
            self.fields["job_posting"].queryset = JobPosting.objects.filter(
                saved_by__user=user, is_active=True
            ).exclude(description="").distinct().order_by("title", "company_name")
        self.profile_resume_filename = (
            self.profile.resume_filename if self.profile else ""
        )
        self.initial.setdefault(
            "resume_source", "profile" if self.profile_resume_filename else "upload"
        )
        if not self.is_bound:
            self.initial.setdefault("analysis_type", "job_match")
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        self.fields["job_description"].widget.attrs["class"] = "form-control"

    def clean_job_description(self):
        description = " ".join((self.cleaned_data.get("job_description") or "").split())
        return description

    def clean_resume_file(self):
        return validate_resume_upload(self.cleaned_data.get("resume_file"))

    def clean(self):
        cleaned_data = super().clean()
        analysis_type = cleaned_data.get("analysis_type") or "job_match"
        cleaned_data["analysis_type"] = analysis_type
        job_posting = cleaned_data.get("job_posting")
        description = cleaned_data.get("job_description", "")
        if analysis_type == "ats":
            # ATS scoring is intentionally blind to job requirements.
            cleaned_data["job_description"] = ""
            cleaned_data["job_posting"] = None
        elif analysis_type == "job_match":
            if job_posting:
                description = " ".join((job_posting.description or "").split())
                if len(description) < 20:
                    self.add_error("job_posting", "This saved job does not have a usable description. Paste one below.")
                else:
                    cleaned_data["job_description"] = description[:20000]
            if len(description) < 20:
                message = "Paste a job description before analyzing." if not description else "The job description is too short to analyze reliably."
                self.add_error("job_description", message)
            elif len(description) > 20000:
                self.add_error("job_description", "The job description cannot exceed 20,000 characters.")
        if analysis_type == "job_match" and job_posting and description:
            cleaned_data["job_description"] = description[:20000]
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
