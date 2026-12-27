import logging
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.models import User
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import SuspiciousFileOperation
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.views import View
from django.views.generic import CreateView, UpdateView, TemplateView
from .forms import RegisterForm, LoginForm, ProfileForm, ProfileResumeReviewForm
from .models import Profile
from .tokens import email_verification_token_generator
from .emails import send_verification_email
from applications.services.resume_profile_import import (
    _valid_phone,
    _valid_url,
    extract_profile_suggestions,
)
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from applications.services.resume_ai import ResumeAnalysisError
from applications.services.resume_extractor import ResumeExtractionError

logger = logging.getLogger(__name__)

class RegisterView(CreateView):
    form_class = RegisterForm
    template_name = "accounts/register.html"
    success_url = reverse_lazy("email_verification_sent")

    def dispatch(self, request, *args, **kwargs):
        # Already-authenticated users must not be able to register a second account.
        if request.user.is_authenticated:
            return redirect("dashboard")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.save(commit=False)
        user.is_active = False
        user.save()
        sent = send_verification_email(self.request, user)
        self.request.session["verification_email"] = user.email
        if sent:
            messages.success(
                self.request,
                "Verification email sent. Please verify your email address before signing in.",
            )
        else:
            messages.warning(
                self.request,
                "Account created, but the verification email could not be sent right now. Please request a new verification link before signing in.",
            )
        return redirect(self.success_url)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Please correct the errors below."
        )

        return super().form_invalid(form)


class EmailVerificationSentView(TemplateView):
    template_name = "accounts/email_verification_sent.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["email"] = self.request.GET.get(
            "email", self.request.session.get("verification_email", "")
        )
        return context


class VerifyEmailView(View):
    def get(self, request, uidb64, token, *args, **kwargs):
        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            user = None

        if user is not None and email_verification_token_generator.check_token(user, token):
            if not user.is_active:
                user.is_active = True
                user.save(update_fields=["is_active"])
            if hasattr(user, "profile"):
                user.profile.email_verified = True
                user.profile.save(update_fields=["email_verified", "updated_at"])

            login(request, user)
            messages.success(
                request,
                "Your email has been successfully verified! Welcome to Nexaris."
            )
            return redirect("dashboard")

        if user is not None and user.is_active and getattr(
            getattr(user, "profile", None), "email_verified", False
        ):
            messages.info(
                request,
                "Your email is already verified. Please sign in to your account."
            )
            return redirect("login")

        return render(request, "accounts/email_verification_invalid.html", {"user": user})


class ResendVerificationEmailView(View):
    template_name = "accounts/resend_verification_email.html"

    def get(self, request, *args, **kwargs):
        email = request.GET.get(
            "email", request.session.get("verification_email", "")
        )
        return render(request, self.template_name, {"email": email})

    def post(self, request, *args, **kwargs):
        email = request.POST.get("email", "").strip().lower()
        if not email:
            messages.error(request, "Please enter your email address.")
            return render(request, self.template_name, {"email": email})

        user = User.objects.filter(email__iexact=email).first()
        if user:
            if not user.is_active or not getattr(
                getattr(user, "profile", None), "email_verified", False
            ):
                sent = send_verification_email(request, user)
                request.session["verification_email"] = user.email
                if sent:
                    messages.success(
                        request,
                        f"A verification link has been sent to {user.email}. Please verify your email address before signing in."
                    )
                else:
                    messages.warning(
                        request,
                        "Could not send email right now. Please try again shortly."
                    )
                return redirect("email_verification_sent")
            else:
                messages.info(
                    request,
                    "This account is already verified. You can log in directly."
                )
                return redirect("login")

        # Safe response to prevent account enumeration
        messages.info(
            request,
            "If an account exists with this email address, a verification link has been sent."
        )
        return redirect("email_verification_sent")


class UserLoginView(LoginView):
    form_class = LoginForm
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
        inactive = False
        for error in form.non_field_errors():
            if "verified" in str(error).lower() or "inactive" in str(error).lower():
                inactive = True
                break
        if inactive:
            messages.error(
                self.request,
                "Your email has not been verified yet. Please check your inbox or request a new verification link below."
            )
        else:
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
        response = super().form_valid(form)

        # If a resume was uploaded or changed, refresh candidate matching evidence
        if "resume" in form.changed_data and form.instance.resume:
            try:
                from applications.services.job_discovery.profile_evidence import refresh_candidate_snapshot
                from applications.job_views import _queue_user_recommendation_refresh
                refresh_candidate_snapshot(self.request.user)
                _queue_user_recommendation_refresh(self.request.user)
            except Exception as exc:
                logger.warning(
                    "Could not refresh candidate matching evidence for user %s: %s",
                    self.request.user.pk,
                    exc,
                )

        messages.success(
            self.request,
            "Profile updated successfully."
        )

        return response


class ProfileResumeImportView(LoginRequiredMixin, View):
    """Automatically extract and save details from the signed-in user's resume."""

    def get(self, request, *args, **kwargs):
        return redirect("profile")

    def post(self, request, *args, **kwargs):
        profile = getattr(request.user, "profile", None)
        if not profile:
            messages.error(request, "Your profile could not be found.")
            return redirect("profile")

        suggestions = {}
        resume_source_found = False

        if profile.resume:
            try:
                with profile.resume.open("rb") as resume_file:
                    suggestions = extract_profile_suggestions(resume_file)
                    resume_source_found = True
            except (OSError, SuspiciousFileOperation):
                logger.warning("Could not open profile.resume for user %s", request.user.pk)
            except (ResumeAnalysisError, ResumeExtractionError) as exc:
                logger.warning("Resume analysis error for user %s: %s", request.user.pk, exc)
            except Exception as exc:
                logger.warning("Unexpected error extracting resume for user %s: %s", request.user.pk, exc)

        # Fallback: check saved Resume models under applications for this user
        if not any(suggestions.values()):
            user_resumes = getattr(request.user, "resumes", None)
            if user_resumes and user_resumes.exists():
                latest_app_resume = user_resumes.order_by("-updated_at").first()
                if latest_app_resume and isinstance(latest_app_resume.content, dict):
                    c = latest_app_resume.content
                    personal = c.get("personal") or {}
                    name_parts = (personal.get("name") or "").strip().split()
                    raw_email = (personal.get("email") or "").strip()
                    try:
                        validate_email(raw_email)
                    except DjangoValidationError:
                        raw_email = ""
                    raw_other_links = personal.get("other_links") or []
                    valid_other_links = []
                    if isinstance(raw_other_links, list):
                        for item in raw_other_links:
                            if not isinstance(item, str):
                                continue
                            normalized_url = _valid_url(item)
                            if normalized_url and normalized_url not in valid_other_links:
                                valid_other_links.append(normalized_url)
                            if len(valid_other_links) >= 10:
                                break
                    suggestions = {
                        "first_name": name_parts[0][:150] if name_parts else "",
                        "last_name": " ".join(name_parts[1:])[:150] if len(name_parts) > 1 else "",
                        "email": raw_email,
                        "phone_number": _valid_phone(personal.get("phone")),
                        "address": " ".join((personal.get("location") or "").split())[:500],
                        "headline": " ".join((latest_app_resume.target_role or personal.get("headline") or "").split())[:200],
                        "linkedin": _valid_url(personal.get("linkedin") or personal.get("linkedin_url")),
                        "github": _valid_url(personal.get("github") or personal.get("github_url")),
                        "portfolio": _valid_url(
                            personal.get("portfolio")
                            or personal.get("portfolio_url")
                            or personal.get("website")
                        ),
                        "other_links": valid_other_links,
                    }
                    if any(suggestions.values()):
                        resume_source_found = True

        if not resume_source_found and not profile.resume:
            messages.info(request, "Upload a PDF or DOCX resume on your profile first.")
            return redirect("profile")

        if not any(suggestions.values()):
            messages.info(
                request,
                "No supported profile details were found in your resume. You can still edit your profile manually.",
            )
            return redirect("profile")

        # Validate and apply all extracted fields automatically without manual review.
        user_updates = []
        profile_updates = []
        updated_labels = []
        skipped_email_conflict = False

        first_name = (suggestions.get("first_name") or "").strip()[:150]
        if first_name:
            request.user.first_name = first_name
            user_updates.append("first_name")
            updated_labels.append("First name")

        last_name = (suggestions.get("last_name") or "").strip()[:150]
        if last_name:
            request.user.last_name = last_name
            user_updates.append("last_name")
            updated_labels.append("Last name")

        candidate_email = (suggestions.get("email") or "").strip().lower()
        if candidate_email:
            try:
                validate_email(candidate_email)
            except DjangoValidationError:
                candidate_email = ""
        if candidate_email:
            if User.objects.filter(email__iexact=candidate_email).exclude(pk=request.user.pk).exists():
                skipped_email_conflict = True
            else:
                if candidate_email != (request.user.email or "").strip().lower():
                    profile.email_verified = False
                    profile_updates.append("email_verified")
                request.user.email = candidate_email
                user_updates.append("email")
                updated_labels.append("Email")

        phone_number = _valid_phone(suggestions.get("phone_number"))
        if phone_number:
            profile.phone_number = phone_number[:15]
            profile_updates.append("phone_number")
            updated_labels.append("Phone number")

        address = " ".join(str(suggestions.get("address") or "").split())[:500]
        if address:
            profile.address = address
            profile_updates.append("address")
            updated_labels.append("Location")

        headline = " ".join(str(suggestions.get("headline") or "").split())[:200]
        if headline:
            profile.headline = headline
            profile_updates.append("headline")
            updated_labels.append("Headline")

        for field_name, label in (
            ("linkedin", "LinkedIn"),
            ("github", "GitHub"),
            ("portfolio", "Portfolio"),
        ):
            clean_url = _valid_url(suggestions.get(field_name))
            if clean_url:
                setattr(profile, field_name, clean_url[:200])
                profile_updates.append(field_name)
                updated_labels.append(label)

        raw_links = suggestions.get("other_links") or []
        if isinstance(raw_links, list):
            clean_links = []
            for item in raw_links:
                if not isinstance(item, str):
                    continue
                normalized_url = _valid_url(item)
                if normalized_url and normalized_url not in clean_links:
                    clean_links.append(normalized_url)
                if len(clean_links) >= 10:
                    break
            if clean_links:
                profile.other_links = clean_links
                profile_updates.append("other_links")
                updated_labels.append("Other links")

        if user_updates:
            request.user.save(update_fields=user_updates)
        if profile_updates:
            profile.save(update_fields=list(dict.fromkeys(profile_updates + ["updated_at"])))

        if updated_labels:
            messages.success(
                request,
                f"Profile updated automatically from your resume: {', '.join(updated_labels)}.",
            )
            if skipped_email_conflict:
                messages.warning(
                    request,
                    "Skipped updating email because the address in your resume is already used by another account.",
                )
        elif skipped_email_conflict:
            messages.warning(
                request,
                "Skipped updating email because the address in your resume is already used by another account.",
            )
        else:
            messages.info(
                request,
                "No supported profile details were found in your resume. You can still edit your profile manually.",
            )

        return redirect("profile")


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
        email_changed = False
        for name, _label, _kind in ProfileResumeReviewForm.FIELD_LABELS:
            if request.POST.get(f"accept_{name}") != "1":
                continue
            value = form.cleaned_data[name]
            if not value:
                continue
            if name in user_fields:
                if name == "email" and value.strip().lower() != (request.user.email or "").strip().lower():
                    email_changed = True
                setattr(request.user, name, value)
                accepted.append(name)
            elif name in profile_fields:
                setattr(profile, name, value)
                accepted.append(name)
        if user_fields.intersection(accepted):
            request.user.save(update_fields=list(user_fields.intersection(accepted)))
        profile_update_fields = list(profile_fields.intersection(accepted))
        if email_changed:
            profile.email_verified = False
            profile_update_fields.append("email_verified")
        if profile_update_fields:
            profile.save(update_fields=profile_update_fields + ["updated_at"])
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


class DeleteAccountView(LoginRequiredMixin, View):
    """Permanently delete the signed-in user's account and all associated data."""

    http_method_names = ["post"]

    def get(self, request, *args, **kwargs):
        return HttpResponseNotAllowed(["POST"])

    def post(self, request, *args, **kwargs):
        user = request.user
        user_pk = user.pk

        # Collect uploaded files before cascading delete so they can be removed after commit.
        files_to_delete = []
        try:
            profile = user.profile
        except Profile.DoesNotExist:
            profile = None
        if profile:
            if profile.profile_picture:
                files_to_delete.append(profile.profile_picture)
            if profile.resume:
                files_to_delete.append(profile.resume)

        from applications.models import ResumeAnalysis

        for app in (
            JobApplication.objects.filter(user=user)
            .exclude(resume="")
            .exclude(resume__isnull=True)
        ):
            files_to_delete.append(app.resume)

        for analysis in (
            ResumeAnalysis.objects.filter(user=user)
            .exclude(resume="")
            .exclude(resume__isnull=True)
        ):
            files_to_delete.append(analysis.resume)

        # Best-effort revocation of connected Gmail OAuth tokens before removing rows.
        try:
            from email_integration.models import EmailAccount
            from email_integration.services.token_manager import TokenManager

            for email_account in EmailAccount.objects.filter(user=user, is_active=True):
                try:
                    TokenManager.revoke_account(email_account)
                except Exception as exc:
                    logger.warning(
                        "Failed to revoke email account %s during deletion of user %s: %s",
                        email_account.pk,
                        user_pk,
                        exc,
                    )
        except Exception as exc:
            logger.warning(
                "Skipping email token revocation during deletion of user %s: %s",
                user_pk,
                exc,
            )

        with transaction.atomic():
            user.delete()

        # Flush session before attaching the confirmation message so the message survives redirect.
        logout(request)

        for file_field in files_to_delete:
            try:
                file_field.delete(save=False)
            except Exception as exc:
                logger.warning(
                    "Failed to delete stored file during deletion of user %s: %s",
                    user_pk,
                    exc,
                )

        messages.success(request, "Your account has been permanently deleted.")
        return redirect("landing")
