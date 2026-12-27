from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
import re

from applications.validators import validate_resume_upload

from .models import Profile


class LoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        if not user.is_active:
            raise ValidationError(
                "Your email has not been verified yet. Please check your inbox or resend the verification link.",
                code="inactive",
            )
        super().confirm_login_allowed(user)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"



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
        email = self.cleaned_data["email"].strip().lower()

        if User.objects.filter(email__iexact=email).exists():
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
    other_links = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3, "placeholder": "One professional profile URL per line"}))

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
            "headline",
            "other_links",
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
            "headline": forms.TextInput(attrs={"placeholder": "e.g. Senior Product Designer"}),
            "other_links": forms.Textarea(attrs={"rows": 3, "placeholder": "One professional profile URL per line"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for name, field in self.fields.items():

            if name not in ["date_of_birth", "address", "bio"]:
                field.widget.attrs["class"] = "form-control"
        if self.instance and self.instance.pk and not self.is_bound:
            self.initial["other_links"] = "\n".join(self.instance.other_links or [])

    def clean_resume(self):
        resume = self.cleaned_data.get("resume")
        # Editing other profile details must not reopen an existing upload.
        if "resume" in self.changed_data:
            return validate_resume_upload(resume)
        return resume

    def clean_other_links(self):
        links = []
        validator = URLValidator(schemes=["http", "https"])
        for line in self.cleaned_data.get("other_links", "").splitlines():
            value = line.strip()
            if not value:
                continue
            try:
                validator(value)
            except ValidationError as exc:
                raise forms.ValidationError(f"Enter a valid http or https URL: {value}") from exc
            if value not in links:
                links.append(value)
            if len(links) > 10:
                raise forms.ValidationError("Add no more than 10 other profile links.")
        return links


class ProfileResumeReviewForm(forms.Form):
    FIELD_LABELS = (
        ("first_name", "First name", "text"),
        ("last_name", "Last name", "text"),
        ("email", "Email", "email"),
        ("phone_number", "Phone number", "text"),
        ("address", "Location", "text"),
        ("headline", "Professional headline / current role", "text"),
        ("linkedin", "LinkedIn", "url"),
        ("github", "GitHub", "url"),
        ("portfolio", "Portfolio / personal website", "url"),
        ("other_links", "Other professional profiles", "links"),
    )

    def __init__(self, *args, user, profile, suggestions=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.profile = profile
        suggestions = suggestions or {}
        current_values = {
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "phone_number": profile.phone_number,
            "address": profile.address,
            "headline": profile.headline,
            "linkedin": profile.linkedin,
            "github": profile.github,
            "portfolio": profile.portfolio,
            "other_links": "\n".join(profile.other_links or []),
        }
        self.review_rows = []
        for name, label, kind in self.FIELD_LABELS:
            suggestion = suggestions.get(name, [] if kind == "links" else "")
            if not suggestion and not self.is_bound:
                continue
            field_class = forms.URLField if kind == "url" else forms.EmailField if kind == "email" else forms.CharField
            widget = forms.Textarea(attrs={"rows": 3}) if kind == "links" else forms.TextInput(attrs={"type": kind if kind in {"email", "url"} else "text"})
            validators = [URLValidator(schemes=["http", "https"])] if kind == "url" else []
            self.fields[name] = field_class(required=False, widget=widget, validators=validators)
            self.initial.setdefault(name, "\n".join(suggestions.get(name, [])) if kind == "links" else suggestions.get(name, ""))
            if suggestion or self.is_bound:
                self.review_rows.append({
                    "name": name,
                    "label": label,
                    "current": current_values[name],
                    "suggestion": suggestion,
                    "field": self[name],
                    "accept_name": f"accept_{name}",
                    "accepted": self.data.get(f"accept_{name}") == "1" if self.is_bound else False,
                    "sensitive": name in {"phone_number", "address", "linkedin", "github", "portfolio", "other_links"},
                })

    def clean_email(self):
        value = self.cleaned_data.get("email", "").strip()
        if not value:
            return ""
        if User.objects.filter(email__iexact=value).exclude(pk=self.user.pk).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return value

    def clean_phone_number(self):
        value = self.cleaned_data.get("phone_number", "").strip()
        if not value:
            return ""
        if not re.fullmatch(r"\+?[\d\s().-]+", value):
            raise forms.ValidationError("Enter a phone number using digits and common separators.")
        digits = re.sub(r"\D", "", value)
        if not 7 <= len(digits) <= 15:
            raise forms.ValidationError("Phone numbers must contain 7 to 15 digits.")
        normalized = ("+" if value.lstrip().startswith("+") else "") + digits
        return normalized if len(normalized) <= 15 else digits

    def clean_other_links(self):
        links = []
        validator = URLValidator(schemes=["http", "https"])
        for line in self.cleaned_data.get("other_links", "").splitlines():
            value = line.strip()
            if not value:
                continue
            try:
                validator(value)
            except ValidationError as exc:
                raise forms.ValidationError(f"Enter a valid http or https URL: {value}") from exc
            if value not in links:
                links.append(value)
            if len(links) > 10:
                raise forms.ValidationError("Add no more than 10 professional links.")
        return links
