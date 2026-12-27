from email.utils import parseaddr
import logging
import secrets
from urllib.parse import urlencode
import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from applications.models import JobApplication, SOURCE_CHOICES
from .models import EmailAccount, EmailReviewItem, JobApplicationEmailEvent, ProcessedEmail
from .services.email_sync import EmailSyncService
from .services.status_mapper import StatusMapper
from .services.token_manager import TokenManager, encrypt_token

logger = logging.getLogger(__name__)
VALID_SOURCES = {choice[0] for choice in SOURCE_CHOICES}

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
SCOPES = "https://www.googleapis.com/auth/gmail.readonly email openid"


def get_oauth_redirect_uri(request) -> str:
    """Build the callback URI using settings or request host."""
    configured = getattr(settings, "GOOGLE_OAUTH_REDIRECT_URI", "")
    if configured and configured.strip():
        return configured.strip()
    return request.build_absolute_uri(reverse("email_integration:callback"))


class EmailDashboardView(LoginRequiredMixin, View):
    """View connection status, recent email ingestion activity, and review queue."""

    def get(self, request, *args, **kwargs):
        account = EmailAccount.objects.filter(user=request.user, provider="gmail").first()
        recent_emails = []
        review_items = []
        user_applications = list(JobApplication.objects.filter(user=request.user).order_by("-applied_date")[:50])

        if account:
            recent_emails = ProcessedEmail.objects.filter(email_account=account).order_by("-received_at")[:30]
            review_items = EmailReviewItem.objects.filter(
                user=request.user,
                resolution_status="pending",
            ).select_related("processed_email", "candidate_application")

        client_configured = bool(
            getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
            and getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")
        )

        context = {
            "account": account,
            "recent_emails": recent_emails,
            "review_items": review_items,
            "user_applications": user_applications,
            "client_configured": client_configured,
        }
        return render(request, "email_integration/dashboard.html", context)


class GmailConnectView(LoginRequiredMixin, View):
    """Initiates Google OAuth 2.0 authorization with CSRF state protection."""

    def get(self, request, *args, **kwargs):
        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        if not client_id:
            messages.error(
                request,
                "Gmail integration is not configured yet. Missing GOOGLE_OAUTH_CLIENT_ID.",
            )
            return redirect("email_integration:dashboard")

        # Generate secure random state and store in session
        state = secrets.token_urlsafe(32)
        request.session["gmail_oauth_state"] = state

        redirect_uri = get_oauth_redirect_uri(request)

        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        auth_redirect_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
        return redirect(auth_redirect_url)


class GmailCallbackView(LoginRequiredMixin, View):
    """Handles Google OAuth 2.0 callback, exchanges code for tokens, and creates EmailAccount."""

    def get(self, request, *args, **kwargs):
        error = request.GET.get("error")
        if error:
            messages.warning(request, f"Google authorization was cancelled or denied: {error}")
            return redirect("email_integration:dashboard")

        code = request.GET.get("code")
        state = request.GET.get("state")
        expected_state = request.session.pop("gmail_oauth_state", None)

        if not state or not expected_state or not secrets.compare_digest(str(state), str(expected_state)):
            messages.error(request, "Invalid or expired OAuth state parameter. Please try connecting again.")
            return redirect("email_integration:dashboard")

        if not code:
            messages.error(request, "No authorization code received from Google.")
            return redirect("email_integration:dashboard")

        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        client_secret = getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")
        redirect_uri = get_oauth_redirect_uri(request)

        token_payload = {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }

        try:
            token_resp = requests.post(GOOGLE_TOKEN_URL, data=token_payload, timeout=15)
        except requests.RequestException as exc:
            logger.error("Token exchange network error: %s", exc)
            messages.error(request, "Network error exchanging code for OAuth tokens. Please try again.")
            return redirect("email_integration:dashboard")

        if token_resp.status_code != 200:
            logger.error("Token exchange failed with status %s", token_resp.status_code)
            messages.error(request, "Failed to authenticate with Google. Please verify your client credentials.")
            return redirect("email_integration:dashboard")

        try:
            token_data = token_resp.json()
        except (ValueError, requests.exceptions.JSONDecodeError):
            logger.warning("Google token exchange returned an invalid response")
            messages.error(request, "Google returned an invalid authentication response. Please try connecting again.")
            return redirect("email_integration:dashboard")
        refresh_token = token_data.get("refresh_token")
        access_token = token_data.get("access_token")
        granted_scope = token_data.get("scope", "")
        granted_scopes = set(granted_scope.split())
        if not access_token or "https://www.googleapis.com/auth/gmail.readonly" not in granted_scopes:
            messages.error(request, "Google did not grant the Gmail read permission required for synchronization.")
            return redirect("email_integration:dashboard")

        # Bind the mailbox to Google's verified identity. Never substitute the
        # application's login email when the identity lookup fails.
        try:
            userinfo_resp = requests.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            userinfo = userinfo_resp.json() if userinfo_resp.status_code == 200 else {}
        except Exception as exc:
            logger.warning("Could not retrieve userinfo: %s", exc)
            userinfo = {}

        email_address = (userinfo.get("email") or "").strip().lower()
        if not email_address or userinfo.get("email_verified") is not True:
            messages.error(request, "Google could not confirm a verified mailbox address. Please try connecting again.")
            return redirect("email_integration:dashboard")

        existing_account = EmailAccount.objects.filter(
            user=request.user,
            email_address__iexact=email_address,
            provider="gmail",
        ).first()
        if not refresh_token and not (existing_account and existing_account.encrypted_refresh_token):
            messages.error(request, "Google did not provide ongoing access for Gmail synchronization. Please reconnect and approve offline access.")
            return redirect("email_integration:dashboard")

        # Google may omit a refresh token when the user reconnects an already
        # authorized app. Keep the stored token in that case.
        encrypted_rt = encrypt_token(refresh_token) if refresh_token else existing_account.encrypted_refresh_token

        account, created = EmailAccount.objects.get_or_create(
            user=request.user,
            email_address=email_address,
            provider="gmail",
            defaults={
                "encrypted_refresh_token": encrypted_rt,
                "granted_scopes": granted_scope,
                "is_active": True,
            },
        )
        if not created:
            account.is_active = True
            if encrypted_rt:
                account.encrypted_refresh_token = encrypted_rt
            account.granted_scopes = granted_scope
            account.last_sync_error = ""
            account.save(update_fields=["is_active", "encrypted_refresh_token", "granted_scopes", "last_sync_error"])

        messages.success(request, f"Successfully connected Gmail account ({email_address})!")
        return redirect("email_integration:dashboard")


class GmailDisconnectView(LoginRequiredMixin, View):
    """Disconnects and revokes stored Gmail OAuth tokens."""

    def post(self, request, *args, **kwargs):
        account = EmailAccount.objects.filter(user=request.user, provider="gmail").first()
        if account:
            TokenManager.revoke_account(account)
            messages.success(request, f"Disconnected Gmail account ({account.email_address}).")
        else:
            messages.info(request, "No Gmail account was connected.")
        return redirect("email_integration:dashboard")


class EmailSyncNowView(LoginRequiredMixin, View):
    """Triggers an immediate bounded sync of the connected Gmail account."""

    def post(self, request, *args, **kwargs):
        account = EmailAccount.objects.filter(user=request.user, provider="gmail", is_active=True).first()
        if not account:
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                return JsonResponse({"status": "error", "message": "No active Gmail account connected."}, status=400)
            messages.error(request, "No active Gmail account connected.")
            return redirect("email_integration:dashboard")

        lookback_days = int(getattr(settings, "GMAIL_INITIAL_LOOKBACK_DAYS", 30))
        result = EmailSyncService.sync_account(account, max_messages=30, lookback_days=lookback_days)

        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse(result)

        if result.get("status") == "success":
            messages.success(
                request,
                f"Sync completed! Processed {result.get('messages_processed', 0)} messages: "
                f"{result.get('applications_created', 0)} new applications created, "
                f"{result.get('updates_detected', 0)} updates detected.",
            )
        elif result.get("status") == "partial":
            messages.warning(request, f"Sync partial: {result.get('error', 'Rate limited')}")
        else:
            err_msg = result.get('error', 'Please check connection settings.')
            if "decrypt" in err_msg.lower() or "reconnect" in err_msg.lower() or "revoked" in err_msg.lower():
                messages.error(request, f"Sync failed: {err_msg} Please reconnect your Gmail account.")
            else:
                messages.error(request, f"Sync failed: {err_msg}")

        return redirect("email_integration:dashboard")


class EmailReviewActionView(LoginRequiredMixin, View):
    """Handles user decisions on pending email review items."""

    def post(self, request, pk: int, *args, **kwargs):
        review_item = get_object_or_404(EmailReviewItem, pk=pk, user=request.user)
        if review_item.resolution_status != "pending":
            messages.info(request, "This review item has already been resolved.")
            return redirect("email_integration:dashboard")
        action = request.POST.get("action")

        if action == "dismiss":
            review_item.resolution_status = "dismissed"
            review_item.resolved_at = timezone.now()
            review_item.save(update_fields=["resolution_status", "resolved_at"])
            messages.info(request, "Review item dismissed.")
            return redirect("email_integration:dashboard")

        elif action == "confirm_new":
            company = (
                request.POST.get("company_name", "").strip()
                or (review_item.extracted_data.get("company_name") or "").strip()
            )[:255]
            role = (
                request.POST.get("job_role", "").strip()
                or (review_item.extracted_data.get("job_role") or "").strip()
                or "Applicant"
            )[:500]
            source = review_item.extracted_data.get("source_platform") or "Other"
            if source not in VALID_SOURCES:
                source = "Other"

            if not company:
                messages.error(request, "Company name is required to create an application.")
                return redirect("email_integration:dashboard")

            _, sender_email = parseaddr(review_item.processed_email.sender or "")
            app = JobApplication.objects.create(
                user=request.user,
                company=company,
                role=role,
                status="Applied",
                application_source=source,
                applied_date=timezone.now().date(),
                recruiter_email=sender_email.strip().lower()[:255],
                notes=f"Created via Review Queue from email: {review_item.processed_email.subject}",
            )

            JobApplicationEmailEvent.objects.create(
                application=app,
                processed_email=review_item.processed_email,
                event_type=review_item.processed_email.event_type or "APPLICATION_CONFIRMATION",
                detected_status="Applied",
                event_timestamp=review_item.processed_email.received_at or timezone.now(),
                confidence=1.0,
                evidence_summary="Confirmed by user from review queue.",
            )

            review_item.resolution_status = "confirmed"
            review_item.candidate_application = app
            review_item.resolved_at = timezone.now()
            review_item.save(update_fields=["resolution_status", "candidate_application", "resolved_at"])

            review_item.processed_email.processing_status = "processed"
            review_item.processed_email.save(update_fields=["processing_status"])

            messages.success(request, f"Created new application for {company} - {role}!")
            return redirect("email_integration:dashboard")

        elif action == "merge_existing":
            raw_app_id = request.POST.get("application_id", "")
            try:
                app_id = int(raw_app_id)
            except (TypeError, ValueError):
                messages.error(request, "Please select a valid application to attach.")
                return redirect("email_integration:dashboard")
            app = get_object_or_404(JobApplication, pk=app_id, user=request.user)

            event_type = review_item.processed_email.event_type or "APPLICATION_UPDATE"
            target_status = StatusMapper.map_event_to_status(event_type)

            if target_status:
                can_update, _ = StatusMapper.should_update_status(app.status, target_status)
                if can_update:
                    app.status = target_status
                    app.save(update_fields=["status"])

            JobApplicationEmailEvent.objects.create(
                application=app,
                processed_email=review_item.processed_email,
                event_type=event_type,
                detected_status=target_status or "",
                event_timestamp=review_item.processed_email.received_at or timezone.now(),
                confidence=1.0,
                evidence_summary="Attached by user from review queue.",
            )

            review_item.resolution_status = "merged"
            review_item.candidate_application = app
            review_item.resolved_at = timezone.now()
            review_item.save(update_fields=["resolution_status", "candidate_application", "resolved_at"])

            review_item.processed_email.processing_status = "processed"
            review_item.processed_email.save(update_fields=["processing_status"])

            messages.success(request, f"Attached email event to {app.company} - {app.role}!")
            return redirect("email_integration:dashboard")

        messages.warning(request, "Unknown action.")
        return redirect("email_integration:dashboard")


class EmailReprocessView(LoginRequiredMixin, View):
    """Allows retrying/reprocessing of ignored or failed emails with updated classification rules."""

    def post(self, request, pk=None, *args, **kwargs):
        if pk is None or str(pk).lower() == "all":
            # Bulk reprocess all ignored or failed emails for user
            ignored_emails = ProcessedEmail.objects.filter(
                email_account__user=request.user,
                processing_status__in=["ignored", "failed"],
            ).select_related("email_account")

            count = 0
            created_apps = 0
            updates = 0
            for proc in ignored_emails:
                res = EmailSyncService.reprocess_processed_email(proc)
                count += 1
                created_apps += res.get("applications_created", 0)
                updates += res.get("updates_detected", 0)

            if count > 0:
                messages.success(
                    request,
                    f"Reprocessed {count} emails: {created_apps} applications created, {updates} updates detected.",
                )
            else:
                messages.info(request, "No ignored or failed emails to reprocess.")
            return redirect("email_integration:dashboard")

        processed_email = get_object_or_404(
            ProcessedEmail,
            pk=pk,
            email_account__user=request.user,
        )

        result = EmailSyncService.reprocess_processed_email(processed_email)
        status = result.get("processing_status")
        company = result.get("detected_company")
        role = result.get("detected_role")

        if result.get("applications_created", 0) > 0:
            messages.success(
                request,
                f"Successfully reprocessed! Created new job application for {company or 'Company'} - {role or 'Role'}.",
            )
        elif result.get("updates_detected", 0) > 0:
            messages.success(
                request,
                f"Successfully reprocessed! Attached email event to existing application for {company or 'Company'}.",
            )
        elif status == "review_required":
            messages.warning(
                request,
                f"Email reprocessed and queued in Review Required: {result.get('processing_error') or 'Needs user confirmation'}.",
            )
        elif status == "ignored":
            messages.info(
                request,
                f"Email reprocessed: Ignored ({result.get('processing_error') or 'Not recognized as job application'}).",
            )
        else:
            messages.info(request, f"Email reprocessed with status: {status}.")

        return redirect("email_integration:dashboard")
