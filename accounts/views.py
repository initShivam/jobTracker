from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, UpdateView
from .forms import RegisterForm, ProfileForm
from .models import Profile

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
