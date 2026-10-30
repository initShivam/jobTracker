from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, UpdateView
from .forms import RegisterForm, ProfileForm, ProfileResumeReviewForm
from .models import Profile
from applications.services.resume_profile_import import extract_profile_suggestions
from applications.services.resume_ai import ResumeAnalysisError
from applications.services.resume_extractor import ResumeExtractionError

class RegisterView(CreateView):
    form_class = RegisterForm
    template_name = "accounts/register.html"
    success_url = reverse_lazy("dashboard")

    def dispatch(self, request, *args, **kwargs):
        # Already-authenticated users must not be able to register a second account.
        if request.user.is_authenticated:
            return redirect("dashboard")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.save()

        login(self.request, user)

        messages.success(
            self.request,
            "Account created successfully."
        )

        return redirect("dashboard")

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Please correct the errors below."
        )

        return super().form_invalid(form)

class UserLoginView(LoginView):
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def get_success_url(self):
        return reverse_lazy("dashboard")

    def form_valid(self, form):
        user = form.get_user()

        messages.success(
            self.request,
            f"Welcome back, {user.first_name or user.username}!"
        )

        return super().form_valid(form)

    def form_invalid(self, form):

        messages.error(
            self.request,
            "Invalid username or password."
        )

        return super().form_invalid(form)
from django.http import HttpResponseNotAllowed

class UserLogoutView(LogoutView):

    http_method_names = ["post"]  # Only allow POST

    next_page = reverse_lazy("landing")

    def get(self, request, *args, **kwargs):
        # Disallow GET to prevent CSRF bypass
        return HttpResponseNotAllowed(["POST"])
from applications.models import JobApplication

class ProfileView(LoginRequiredMixin, UpdateView):
    model = Profile
    form_class = ProfileForm
    template_name = "accounts/profile.html"
    success_url = reverse_lazy("profile")

    def get_object(self):
        profile = self.request.user.profile
        self.current_resume_filename = profile.resume_filename
        return profile

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["current_resume_filename"] = self.current_resume_filename

        applications = JobApplication.objects.filter(
            user=self.request.user
        )

        context["total_applications"] = applications.count()

        context["applied_count"] = applications.filter(
            status="Applied"
        ).count()

        context["interview_count"] = applications.filter(
            status="Interview"
        ).count()

        context["offer_count"] = applications.filter(
            status="Offer"
        ).count()

        context["accepted_count"] = applications.filter(
            status="Accepted"
        ).count()

        context["rejected_count"] = applications.filter(
            status="Rejected"
        ).count()

        return context

    def form_valid(self, form):
        messages.success(
            self.request,
            "Profile updated successfully."
        )

        return super().form_valid(form)


class ProfileResumeImportView(LoginRequiredMixin, View):
    """Extract suggestions from only the signed-in user's existing resume."""

    def get(self, request, *args, **kwargs):
        return redirect("profile")

    def post(self, request, *args, **kwargs):
        try:
            profile = request.user.profile
            if not profile.resume:
                messages.info(request, "Upload a PDF or DOCX resume on your profile first.")
                return redirect("profile")
            with profile.resume.open("rb") as resume_file:
                suggestions = extract_profile_suggestions(resume_file)
        except (Profile.DoesNotExist, OSError, SuspiciousFileOperation):
            messages.error(request, "Your saved resume could not be opened. Upload it again or edit your profile manually.")
            return redirect("profile")
        except (ResumeAnalysisError, ResumeExtractionError) as exc:
            messages.error(request, f"We couldn't read profile information from this resume: {exc}")
            return redirect("profile")
        except Exception:
            messages.error(request, "Resume extraction is temporarily unavailable. You can still edit your profile manually.")
            return redirect("profile")

        if not any(suggestions.values()):
            messages.info(request, "No supported profile details were found. You can still edit your profile manually.")
            return redirect("profile")
        form = ProfileResumeReviewForm(user=request.user, profile=profile, suggestions=suggestions)
        return render(request, "accounts/profile_resume_review.html", {
            "form": form,
            "review_rows": form.review_rows,
            "profile": profile,
        })


class ProfileResumeImportConfirmView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        profile = request.user.profile
        form = ProfileResumeReviewForm(request.POST, user=request.user, profile=profile)
        if not form.is_valid():
            return render(request, "accounts/profile_resume_review.html", {
                "form": form,
                "review_rows": form.review_rows,
                "profile": profile,
            }, status=400)

        user_fields = {"first_name", "last_name", "email"}
        profile_fields = {"phone_number", "address", "headline", "linkedin", "github", "portfolio", "other_links"}
        accepted = []
        for name, _label, _kind in ProfileResumeReviewForm.FIELD_LABELS:
            if request.POST.get(f"accept_{name}") != "1":
                continue
            value = form.cleaned_data[name]
            if not value:
                continue
            if name in user_fields:
                setattr(request.user, name, value)
                accepted.append(name)
            elif name in profile_fields:
                setattr(profile, name, value)
                accepted.append(name)
        if user_fields.intersection(accepted):
            request.user.save(update_fields=list(user_fields.intersection(accepted)))
        if profile_fields.intersection(accepted):
            profile.save(update_fields=list(profile_fields.intersection(accepted) | {"updated_at"}))
        messages.success(request, f"Profile updated with {len(accepted)} approved resume suggestion(s)." if accepted else "No resume suggestions were applied.")
        return redirect("profile")

class ProfileResumeDownloadView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        try:
            profile = request.user.profile
            if not profile.resume:
                raise Http404("Resume not found.")
            resume = profile.resume.open("rb")
        except (Profile.DoesNotExist, OSError, ValueError, SuspiciousFileOperation):
            raise Http404("Resume not found.") from None

        return FileResponse(
            resume,
            as_attachment=True,
            filename=profile.resume_filename,
            content_type="application/octet-stream",
        )


class UserPasswordChangeView(LoginRequiredMixin, PasswordChangeView):
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("profile")

    def form_valid(self, form):
        messages.success(
            self.request,
            "Password changed successfully."
        )

        return super().form_valid(form)
