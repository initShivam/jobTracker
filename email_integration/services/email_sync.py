import datetime
import logging
from typing import Any, Dict, List, Optional
from django.db import transaction
from django.utils import timezone
from applications.models import SOURCE_CHOICES, JobApplication
from email_integration.models import (
    EmailAccount,
    EmailReviewItem,
    JobApplicationEmailEvent,
    ProcessedEmail,
)
from .application_matcher import ApplicationMatcher
from .email_classifier import RuleBasedClassifier
from .email_normalizer import EmailNormalizer
from .gmail_client import (
    GmailApiError,
    GmailClient,
    GmailHistoryExpiredError,
    GmailRateLimitError,
)
from .job_data_extractor import JobDataExtractor
from .status_mapper import StatusMapper
from .token_manager import TokenError, TokenRevokedError

logger = logging.getLogger(__name__)

VALID_SOURCES = {c[0] for c in SOURCE_CHOICES}


class EmailSyncService:
    """Orchestrates Gmail synchronization, message ingestion, deduplication, and application mapping."""

    @classmethod
    def sync_account(
        cls,
        email_account: EmailAccount,
        max_messages: int = 30,
        lookback_days: int = 30,
    ) -> Dict[str, Any]:
        """Perform bounded or incremental synchronization for an EmailAccount."""
        if not email_account.is_active:
            return {"status": "inactive", "message": "Email account is deactivated."}

        email_account.last_sync_status = "running"
        email_account.last_sync_error = ""
        email_account.save(update_fields=["last_sync_status", "last_sync_error"])

        client = GmailClient(email_account)
        stats = {
            "messages_checked": 0,
            "messages_processed": 0,
            "applications_created": 0,
            "updates_detected": 0,
            "reviews_queued": 0,
            "ignored": 0,
        }

        try:
            message_ids_to_fetch = cls._discover_new_message_ids(
                client=client,
                email_account=email_account,
                max_messages=max_messages,
                lookback_days=lookback_days,
            )

            # Process discovered messages
            for msg_item in message_ids_to_fetch:
                msg_id = msg_item.get("id")
                if not msg_id:
                    continue

                stats["messages_checked"] += 1
                # Deduplication check: have we already recorded this message ID?
                if ProcessedEmail.objects.filter(
                    email_account=email_account,
                    provider_message_id=msg_id,
                ).exists():
                    continue

                try:
                    raw_msg = client.get_message(msg_id)
                except Exception as fetch_err:
                    logger.warning("Failed retrieving message %s: %s", msg_id, fetch_err)
                    continue

                cls._process_single_message(
                    email_account=email_account,
                    raw_msg=raw_msg,
                    stats=stats,
                )

            # Update latest history cursor from profile
            try:
                prof = client.get_profile()
                new_cursor = str(prof.get("historyId", ""))
                if new_cursor:
                    email_account.sync_cursor = new_cursor
            except Exception as prof_err:
                logger.debug("Could not fetch profile historyId: %s", prof_err)

            email_account.last_synced_at = timezone.now()
            email_account.last_sync_status = "success"
            email_account.emails_processed_count += stats["messages_processed"]
            email_account.applications_imported_count += stats["applications_created"]
            email_account.updates_detected_count += stats["updates_detected"]
            email_account.save(
                update_fields=[
                    "last_synced_at",
                    "last_sync_status",
                    "sync_cursor",
                    "emails_processed_count",
                    "applications_imported_count",
                    "updates_detected_count",
                ]
            )

            stats["status"] = "success"
            return stats

        except (TokenRevokedError, TokenError) as tok_err:
            email_account.last_sync_status = "failed"
            email_account.last_sync_error = str(tok_err)
            email_account.save(update_fields=["last_sync_status", "last_sync_error"])
            return {"status": "failed", "error": str(tok_err)}

        except GmailRateLimitError as rate_err:
            email_account.last_sync_status = "partial"
            email_account.last_sync_error = "Gmail rate limit reached. Synchronization will resume later."
            email_account.save(update_fields=["last_sync_status", "last_sync_error"])
            return {"status": "partial", "error": str(rate_err)}

        except Exception as exc:
            logger.error("Unexpected sync error on account %s: %s", email_account.pk, exc, exc_info=True)
            email_account.last_sync_status = "failed"
            email_account.last_sync_error = "An error occurred during synchronization."
            email_account.save(update_fields=["last_sync_status", "last_sync_error"])
            return {"status": "failed", "error": str(exc)}

    @classmethod
    def _discover_new_message_ids(
        cls,
        client: GmailClient,
        email_account: EmailAccount,
        max_messages: int,
        lookback_days: int,
    ) -> List[Dict[str, str]]:
        """List relevant new message IDs using incremental history or bounded search query."""
        # 1. Try incremental history if cursor exists
        if email_account.sync_cursor:
            try:
                history_records, _, latest_cursor = client.list_history(
                    start_history_id=email_account.sync_cursor,
                    max_results=max_messages,
                )
                added_messages = []
                for rec in history_records:
                    for added in rec.get("messagesAdded", []):
                        m = added.get("message")
                        if m and m.get("id"):
                            added_messages.append({"id": m["id"], "threadId": m.get("threadId", "")})
                if latest_cursor:
                    email_account.sync_cursor = latest_cursor
                return added_messages[:max_messages]
            except GmailHistoryExpiredError:
                logger.info("Gmail history cursor expired for account %s; performing bounded fallback.", email_account.pk)
                email_account.sync_cursor = ""

        # 2. Bounded search query for initial sync or expired cursor
        cutoff_date = (timezone.now() - datetime.timedelta(days=lookback_days)).strftime("%Y/%m/%d")
        # Target job-related terms to avoid scanning irrelevant mail
        query = f"after:{cutoff_date} (application OR interview OR offer OR job OR applied OR recruiter OR career OR hiring)"
        messages, _, _ = client.list_messages(query=query, max_results=max_messages)
        return messages

    @classmethod
    def _process_single_message(
        cls,
        email_account: EmailAccount,
        raw_msg: Dict[str, Any],
        stats: Dict[str, int],
    ):
        """Parse, classify, extract, and associate a single email inside a transaction."""
        normalized = EmailNormalizer.parse_gmail_message(raw_msg)
        extracted = JobDataExtractor.extract(normalized)

        with transaction.atomic():
            processed_email, created = ProcessedEmail.objects.get_or_create(
                email_account=email_account,
                provider_message_id=normalized.message_id,
                defaults={
                    "provider_thread_id": normalized.thread_id,
                    "received_at": normalized.received_at,
                    "sender": normalized.sender[:255],
                    "subject": normalized.subject[:500],
                    "snippet": normalized.snippet[:500],
                    "event_type": extracted.get("event_type", "UNKNOWN"),
                    "detected_company": (extracted.get("company_name") or "")[:200],
                    "detected_role": (extracted.get("job_role") or "")[:200],
                    "classification_confidence": extracted.get("confidence", 0.5),
                    "processed_at": timezone.now(),
                },
            )
            if not created:
                return

            stats["messages_processed"] += 1
            is_app_event = extracted.get("is_application_event", False)
            event_type = extracted.get("event_type", "UNKNOWN")

            # Ignore noise, newsletters, and job alert digests
            if not is_app_event or event_type in ("JOB_ALERT", "MARKETING", "UNKNOWN"):
                reason = "Not recognized as a job application event"
                if event_type == "JOB_ALERT":
                    reason = "Identified as job alert recommendation digest"
                elif event_type == "MARKETING":
                    reason = "Identified as promotional or marketing email"
                elif event_type == "UNKNOWN":
                    reason = f"Unrecognized event type (confidence={extracted.get('confidence', 0):.2f})"
                elif not is_app_event:
                    reason = f"Event type {event_type} marked as non-application event"

                processed_email.processing_status = "ignored"
                processed_email.processing_error = f"Ignored: {reason}"
                processed_email.save(update_fields=["processing_status", "processing_error"])
                logger.info(
                    "Email %s ignored for account %s: %s",
                    normalized.message_id,
                    email_account.email_address,
                    reason,
                )
                stats["ignored"] += 1
                return

            user = email_account.user
            # Match against existing applications
            matched_app, match_status, score, candidates = ApplicationMatcher.match(
                user=user,
                extracted=extracted,
                email=normalized,
            )

            evidence_text = "\n".join(extracted.get("evidence", []))

            # Case A: High-confidence match to existing application
            if match_status == "high_confidence" and matched_app:
                target_status = StatusMapper.map_event_to_status(event_type)
                last_event = matched_app.email_events.order_by("-event_timestamp").first()
                last_ts = last_event.event_timestamp if last_event else None

                can_update, reason = StatusMapper.should_update_status(
                    current_status=matched_app.status,
                    new_status=target_status,
                    event_timestamp=normalized.received_at,
                    last_event_timestamp=last_ts,
                )

                if can_update and target_status:
                    matched_app.status = target_status

                # If interview date detected and application has no interview date yet
                interview_str = extracted.get("interview_date")
                if interview_str and not matched_app.interview_date:
                    try:
                        # Attempt to parse date or datetime
                        parsed_dt = datetime.datetime.fromisoformat(interview_str)
                        if timezone.is_naive(parsed_dt):
                            parsed_dt = timezone.make_aware(parsed_dt)
                        matched_app.interview_date = parsed_dt
                    except Exception:
                        pass

                # If recruiter email is absent, enrich it
                if not matched_app.recruiter_email and normalized.sender_email:
                    matched_app.recruiter_email = normalized.sender_email

                if getattr(matched_app, "last_email_update_at", None) is not None or hasattr(matched_app, "last_email_update_at"):
                    matched_app.last_email_update_at = timezone.now()

                matched_app.save()

                JobApplicationEmailEvent.objects.create(
                    application=matched_app,
                    processed_email=processed_email,
                    event_type=event_type,
                    detected_status=target_status or "",
                    event_timestamp=normalized.received_at or timezone.now(),
                    confidence=extracted.get("confidence", 0.8),
                    evidence_summary=evidence_text[:1000],
                )

                processed_email.processing_status = "processed"
                processed_email.save(update_fields=["processing_status"])
                stats["updates_detected"] += 1
                return

            # Case B: Ambiguous match -> Queue for user review
            if match_status == "ambiguous":
                processed_email.processing_status = "review_required"
                processed_email.save(update_fields=["processing_status"])

                EmailReviewItem.objects.create(
                    user=user,
                    processed_email=processed_email,
                    candidate_application=matched_app,
                    review_reason="ambiguous_application_match",
                    extracted_data=extracted,
                )
                stats["reviews_queued"] += 1
                return

            # Case C: No match found
            if event_type == "APPLICATION_CONFIRMATION" and extracted.get("company_name"):
                # Confirmed new application event!
                company = extracted["company_name"].strip()
                role = (extracted.get("job_role") or "Applicant").strip()
                source = extracted.get("source_platform")
                if source not in VALID_SOURCES:
                    source = "Other"

                # Duplicate Prevention: Check if user already has an application for this company & role
                existing_app = JobApplication.objects.filter(
                    user=user,
                    company__iexact=company,
                    role__iexact=role,
                ).first()

                if existing_app:
                    logger.info(
                        "Application already exists for %s - %s (ID: %s). Attaching email event to prevent duplicate.",
                        company,
                        role,
                        existing_app.pk,
                    )
                    # Enrich missing fields if available
                    if not existing_app.job_link and extracted.get("job_url"):
                        existing_app.job_link = extracted["job_url"]
                    if not existing_app.recruiter_email and normalized.sender_email:
                        existing_app.recruiter_email = normalized.sender_email
                    if hasattr(existing_app, "last_email_update_at"):
                        existing_app.last_email_update_at = timezone.now()
                    existing_app.save()

                    JobApplicationEmailEvent.objects.create(
                        application=existing_app,
                        processed_email=processed_email,
                        event_type=event_type,
                        detected_status="Applied",
                        event_timestamp=normalized.received_at or timezone.now(),
                        confidence=extracted.get("confidence", 0.9),
                        evidence_summary=evidence_text[:1000],
                    )
                    processed_email.processing_status = "processed"
                    processed_email.save(update_fields=["processing_status"])
                    stats["updates_detected"] += 1
                    return

                app_date = timezone.now().date()
                if extracted.get("application_date"):
                    try:
                        app_date = datetime.date.fromisoformat(extracted["application_date"])
                    except Exception:
                        pass

                new_app = JobApplication(
                    user=user,
                    company=company,
                    role=role,
                    status="Applied",
                    application_source=source,
                    applied_date=app_date,
                    location=extracted.get("job_location") or "",
                    job_link=extracted.get("job_url") or "",
                    recruiter_name=extracted.get("recruiter_name") or "",
                    recruiter_email=normalized.sender_email or "",
                    notes=f"Auto-imported from email: {normalized.subject}\n{evidence_text}".strip(),
                )
                if hasattr(new_app, "created_via"):
                    new_app.created_via = "email"
                if hasattr(new_app, "last_email_update_at"):
                    new_app.last_email_update_at = timezone.now()

                new_app.save()

                JobApplicationEmailEvent.objects.create(
                    application=new_app,
                    processed_email=processed_email,
                    event_type=event_type,
                    detected_status="Applied",
                    event_timestamp=normalized.received_at or timezone.now(),
                    confidence=extracted.get("confidence", 0.9),
                    evidence_summary=evidence_text[:1000],
                )

                processed_email.processing_status = "processed"
                processed_email.save(update_fields=["processing_status"])
                stats["applications_created"] += 1
                return

            # Status event without matching application (e.g. rejection or interview with unknown job)
            processed_email.processing_status = "review_required"
            processed_email.save(update_fields=["processing_status"])

            EmailReviewItem.objects.create(
                user=user,
                processed_email=processed_email,
                candidate_application=None,
                review_reason="status_update_without_matching_application",
                extracted_data=extracted,
            )
            stats["reviews_queued"] += 1
