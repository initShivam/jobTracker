from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from applications.validators import validate_resume_upload

from .models import Profile


class RegisterForm(UserCreationForm):
    first_name = forms.CharField(
        max_length=150,
        required=True
    )

    last_name = forms.CharField(
        max_length=150,
        required=True
    )

    email = forms.EmailField(
        required=True
    )

    class Meta:
        model = User

        fields = (
            "first_name",
            "last_name",
            "username",
            "email",
            "password1",
            "password2",
        )

    def clean_email(self):
        email = self.cleaned_data["email"]

        if User.objects.filter(email=email).exists():
            raise forms.ValidationError(
                "An account with this email already exists."
            )

        return email

    def save(self, commit=True):
        user = super().save(commit=False)

        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.email = self.cleaned_data["email"]

        if commit:
            user.save()

        return user

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"


class ProfileForm(forms.ModelForm):

    class Meta:
        model = Profile

        fields = [
            "profile_picture",
            "resume",
            "phone_number",
            "date_of_birth",
            "address",
            "linkedin",
            "github",
            "portfolio",
            "bio",
        ]

        widgets = {
            "resume": forms.FileInput(attrs={"accept": ".pdf,.docx"}),
            "date_of_birth": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "form-control",
                }
            ),
            "address": forms.Textarea(
                attrs={
                    "rows": 3,
                    "class": "form-control",
                }
            ),
            "bio": forms.Textarea(
                attrs={
                    "rows": 4,
                    "class": "form-control",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for name, field in self.fields.items():

            if name not in ["date_of_birth", "address", "bio"]:
                field.widget.attrs["class"] = "form-control"

    def clean_resume(self):
        resume = self.cleaned_data.get("resume")
        # Editing other profile details must not reopen an existing upload.
        if "resume" in self.changed_data:
            return validate_resume_upload(resume)
        return resume
