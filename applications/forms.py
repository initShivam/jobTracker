from django import forms
import os

from .models import JobApplication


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