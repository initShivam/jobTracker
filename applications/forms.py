from django import forms
from django.db import models
import os

from .models import JobApplication, ResumeAnalysis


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
        if user is not None:
            self.fields["existing_application"].queryset = (
                JobApplication.objects.filter(user=user)
                .filter(
                    models.Q(resume__iendswith=".pdf")
                    | models.Q(resume__iendswith=".docx")
                )
                .order_by("-applied_date")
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
        resume = self.cleaned_data.get("resume_file")
        if not resume:
            return resume

        extension = os.path.splitext(resume.name)[1].lower()
        if extension not in {".pdf", ".docx"}:
            raise forms.ValidationError("Only PDF and DOCX resumes are supported.")
        if resume.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Resume size cannot exceed 5 MB.")

        # Cheap content checks catch renamed files before they reach a parser.
        initial_bytes = resume.read(8)
        resume.seek(0)
        if extension == ".pdf" and not initial_bytes.lstrip().startswith(b"%PDF"):
            raise forms.ValidationError("The selected file is not a valid PDF.")
        if extension == ".docx" and not initial_bytes.startswith(b"PK"):
            raise forms.ValidationError("The selected file is not a valid DOCX file.")
        return resume

    def clean(self):
        cleaned_data = super().clean()
        uploaded = cleaned_data.get("resume_file")
        existing = cleaned_data.get("existing_application")
        if uploaded and existing:
            raise forms.ValidationError(
                "Choose a new upload or an existing resume, not both."
            )
        if not uploaded and not existing:
            raise forms.ValidationError(
                "Upload a PDF or DOCX resume, or choose an existing resume."
            )
        return cleaned_data
