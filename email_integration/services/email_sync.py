import re
import datetime
from email.utils import parseaddr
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
from .email_normalizer import EmailNormalizer, NormalizedEmail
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
        reprocess_ignored: bool = False,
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
            "failed": 0,
        }

        try:
            # Optional: re-evaluate previously ignored emails if requested
            if reprocess_ignored:
                ignored_qs = ProcessedEmail.objects.filter(
                    email_account=email_account,
                    processing_status="ignored",
                )
                for ignored_proc in ignored_qs:
                    cls.reprocess_processed_email(ignored_proc, stats=stats)
            message_ids_to_fetch, discovery_truncated = cls._discover_new_message_ids_with_state(
                client=client,
                email_account=email_account,
                max_messages=max_messages,
                lookback_days=lookback_days,
            )

            # Process discovered messages
            had_fetch_error = False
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
                    had_fetch_error = True
                    logger.warning("Failed retrieving message %s: %s", msg_id, fetch_err)
                    continue

                try:
                    cls._process_single_message(
                        email_account=email_account,
                        raw_msg=raw_msg,
                        stats=stats,
                    )
                except Exception as msg_err:
                    cls._handle_single_message_failure(
                        email_account=email_account,
                        msg_id=msg_id,
                        raw_msg=raw_msg,
                        exc=msg_err,
                        stats=stats,
                    )

            # Only advance the incremental history cursor when the entire discovered batch
            # was fetched without truncation or transient retrieval errors.
            if not discovery_truncated and not had_fetch_error:
                try:
                    prof = client.get_profile()
                    new_cursor = str(prof.get("historyId", ""))
                    if new_cursor:
                        email_account.sync_cursor = new_cursor
                except Exception as prof_err:
                    logger.debug("Could not fetch profile historyId: %s", prof_err)
            else:
                logger.info(
                    "Holding sync cursor for account %s (truncated=%s, fetch_error=%s)",
                    email_account.pk,
                    discovery_truncated,
                    had_fetch_error,
                )

            email_account.last_synced_at = timezone.now()
            if stats.get("failed", 0) > 0 and stats["messages_processed"] == 0:
                email_account.last_sync_status = "failed"
                email_account.last_sync_error = f"{stats['failed']} message(s) failed during processing."
                stats["status"] = "failed"
                stats["error"] = email_account.last_sync_error
            elif stats.get("failed", 0) > 0:
                email_account.last_sync_status = "partial"
                email_account.last_sync_error = (
                    f"Processed {stats['messages_processed']} message(s); "
                    f"{stats['failed']} message(s) failed."
                )
                stats["status"] = "partial"
            else:
                email_account.last_sync_status = "success"
                email_account.last_sync_error = ""
                stats["status"] = "success"

            email_account.emails_processed_count += stats["messages_processed"]
            email_account.applications_imported_count += stats["applications_created"]
            email_account.updates_detected_count += stats["updates_detected"]
            email_account.save(
                update_fields=[
                    "last_synced_at",
                    "last_sync_status",
                    "last_sync_error",
                    "sync_cursor",
                    "emails_processed_count",
                    "applications_imported_count",
                    "updates_detected_count",
                ]
            )

            return stats

        except TokenRevokedError as tok_err:
            email_account.is_active = False
            email_account.last_sync_status = "failed"
            email_account.last_sync_error = str(tok_err)
            email_account.save(update_fields=["is_active", "last_sync_status", "last_sync_error"])
            return {"status": "failed", "error": str(tok_err)}

        except TokenError as tok_err:
            # Keep the account active for transient token refresh failures (e.g. network/5xx).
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
    def _handle_single_message_failure(
        cls,
        email_account: EmailAccount,
        msg_id: str,
        raw_msg: Dict[str, Any],
        exc: Exception,
        stats: Dict[str, int],
    ):
        """Logs detailed diagnosis for a failed message and marks it failed to prevent sync stalls."""
        stats["failed"] = stats.get("failed", 0) + 1

        payload = (raw_msg.get("payload") if isinstance(raw_msg, dict) else None) or {}
        headers_list = payload.get("headers") or []
        headers_map = {h.get("name", "").lower(): h.get("value", "") for h in headers_list if isinstance(h, dict)}
        safe_sender = headers_map.get("from", "")[:500]
        safe_subject = headers_map.get("subject", "")
        safe_snippet = (raw_msg.get("snippet", "") if isinstance(raw_msg, dict) else "")

        failed_field = "unknown"
        actual_length = "unknown"
        expected_max_length = "unknown"

        exc_str = str(exc)
        m_var = re.search(r"character varying\((\d+)\)", exc_str)
        if m_var:
            expected_max_length = int(m_var.group(1))

        # Check candidate values if field overflow occurred
        try:
            normalized = EmailNormalizer.parse_gmail_message(raw_msg)
            extracted = JobDataExtractor.extract(normalized)
            field_checks = [
                ("JobApplication.job_link", extracted.get("job_url"), 1000),
                ("JobApplication.company", extracted.get("company_name"), 255),
                ("JobApplication.role", extracted.get("job_title") or extracted.get("job_role"), 500),
                ("JobApplication.location", extracted.get("job_location"), 255),
                ("JobApplication.recruiter_name", extracted.get("recruiter_name"), 255),
                ("ProcessedEmail.detected_company", extracted.get("company_name"), 255),
                ("ProcessedEmail.detected_role", extracted.get("job_title") or extracted.get("job_role"), 500),
                ("ProcessedEmail.sender", normalized.sender, 500),
                ("ProcessedEmail.provider_message_id", normalized.message_id, 255),
                ("ProcessedEmail.provider_thread_id", normalized.thread_id, 255),
            ]
            for f_name, f_val, f_max in field_checks:
                if f_val and isinstance(f_val, str) and len(f_val) > f_max:
                    failed_field = f_name
                    actual_length = len(f_val)
                    expected_max_length = f_max
                    break
        except Exception:
            pass

        # Detailed logging without sensitive authentication tokens or email bodies
        logger.error(
            "Email sync processing failed: UID=%s | Sender=%s | Subject=%s | FailedField=%s | ActualLength=%s | ExpectedMaxLength=%s | Error=%s",
            msg_id,
            safe_sender,
            safe_subject[:200],
            failed_field,
            actual_length,
            expected_max_length,
            exc_str[:400],
            exc_info=True,
        )

        try:
            with transaction.atomic():
                ProcessedEmail.objects.update_or_create(
                    email_account=email_account,
                    provider_message_id=str(msg_id)[:255],
                    defaults={
                        "provider_thread_id": str(raw_msg.get("threadId", "") if isinstance(raw_msg, dict) else "")[:255],
                        "sender": safe_sender[:500],
                        "subject": safe_subject,
                        "snippet": safe_snippet,
                        "processing_status": "failed",
                        "processing_error": f"Failed: {exc_str[:300]} (Field: {failed_field})",
                        "processed_at": timezone.now(),
                    },
                )
        except Exception as save_err:
            logger.warning("Could not persist failed ProcessedEmail for UID %s: %s", msg_id, save_err)

    @classmethod
    def _discover_new_message_ids(
        cls,
        client: GmailClient,
        email_account: EmailAccount,
        max_messages: int,
        lookback_days: int,
    ) -> List[Dict[str, str]]:
        """List relevant new message IDs using incremental history or bounded search query."""
        messages, _ = cls._discover_new_message_ids_with_state(
            client=client,
            email_account=email_account,
            max_messages=max_messages,
            lookback_days=lookback_days,
        )
        return messages

    @classmethod
    def _discover_new_message_ids_with_state(
        cls,
        client: GmailClient,
        email_account: EmailAccount,
        max_messages: int,
        lookback_days: int,
    ) -> tuple[List[Dict[str, str]], bool]:
        """Return (message_items, is_truncated) without advancing cursor past unseen mail."""
        is_truncated = False
        # 1. Try incremental history if cursor exists
        if email_account.sync_cursor:
            try:
                seen_ids = set()
                added_messages: List[Dict[str, str]] = []
                page_token = None
                latest_cursor = None
                pages_fetched = 0
                max_history_pages = 10

                while pages_fetched < max_history_pages:
                    history_records, next_page, page_latest_cursor = client.list_history(
                        start_history_id=email_account.sync_cursor,
                        max_results=max(max_messages, 50),
                        page_token=page_token,
                    )
                    pages_fetched += 1
                    if page_latest_cursor:
                        latest_cursor = page_latest_cursor
                    for rec in history_records:
                        for added in rec.get("messagesAdded", []):
                            m = added.get("message")
                            mid = m.get("id") if m else None
                            if mid and mid not in seen_ids:
                                seen_ids.add(mid)
                                added_messages.append({"id": mid, "threadId": m.get("threadId", "")})
                    if not next_page:
                        break
                    page_token = next_page
                else:
                    is_truncated = True

                # Filter out already-ingested message IDs before applying max_messages so
                # processed noise never blocks newer job emails behind the cursor.
                existing_ids = set(
                    ProcessedEmail.objects.filter(
                        email_account=email_account,
                        provider_message_id__in=[item["id"] for item in added_messages],
                    ).values_list("provider_message_id", flat=True)
                )
                unprocessed = [item for item in added_messages if item["id"] not in existing_ids]
                if len(unprocessed) > max_messages:
                    return unprocessed[:max_messages], True
                if not is_truncated and latest_cursor:
                    email_account.sync_cursor = latest_cursor
                return unprocessed, is_truncated
            except GmailHistoryExpiredError:
                logger.info("Gmail history cursor expired for account %s; performing bounded fallback.", email_account.pk)
                email_account.sync_cursor = ""
                is_truncated = False

        # 2. Bounded search query for initial sync or expired cursor
        cutoff_date = (timezone.now() - datetime.timedelta(days=lookback_days)).strftime("%Y/%m/%d")
        # Target job-related terms to avoid scanning irrelevant mail
        query = f"after:{cutoff_date} (application OR interview OR offer OR job OR applied OR recruiter OR career OR hiring)"
        messages, _, _ = client.list_messages(query=query, max_results=max_messages)
        return messages, False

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

        msg_id = normalized.message_id
        if not msg_id:
            return

        with transaction.atomic():
            processed_email, created = ProcessedEmail.objects.get_or_create(
                email_account=email_account,
                provider_message_id=str(msg_id)[:255],
                defaults={
                    "provider_thread_id": str(normalized.thread_id or "")[:255],
                    "received_at": normalized.received_at,
                    "sender": normalized.sender[:500],
                    "subject": normalized.subject,
                    "snippet": normalized.snippet,
                    "event_type": extracted.get("event_type", "UNKNOWN"),
                    "detected_company": (extracted.get("company_name") or "")[:255],
                    "detected_role": (extracted.get("job_title") or extracted.get("job_role") or "")[:500],
                    "classification_confidence": extracted.get("confidence", 0.5),
                    "processed_at": timezone.now(),
                },
            )
            if not created:
                return

            cls._apply_pipeline_rules(
                email_account=email_account,
                processed_email=processed_email,
                normalized=normalized,
                extracted=extracted,
                stats=stats,
            )

    @classmethod
    def reprocess_processed_email(
        cls,
        processed_email: ProcessedEmail,
        stats: Optional[Dict[str, int]] = None,
    ) -> Dict[str, Any]:
        """Re-evaluates a previously ingested email with current classification & extraction rules."""
        if stats is None:
            stats = {
                "messages_checked": 1,
                "messages_processed": 0,
                "applications_created": 0,
                "updates_detected": 0,
                "reviews_queued": 0,
                "ignored": 0,
            }

        email_account = processed_email.email_account
        raw_msg = None

        if email_account.is_active:
            try:
                client = GmailClient(email_account)
                raw_msg = client.get_message(processed_email.provider_message_id)
            except Exception as exc:
                logger.debug("Could not fetch message %s from Gmail: %s", processed_email.provider_message_id, exc)

        if raw_msg:
            normalized = EmailNormalizer.parse_gmail_message(raw_msg)
        else:
            sender_name, sender_email = parseaddr(processed_email.sender)
            normalized = NormalizedEmail(
                message_id=processed_email.provider_message_id,
                thread_id=processed_email.provider_thread_id,
                subject=processed_email.subject,
                sender=processed_email.sender,
                sender_email=sender_email,
                sender_name=sender_name,
                received_at=processed_email.received_at,
                snippet=processed_email.snippet,
                clean_text=f"{processed_email.subject}\n\n{processed_email.snippet}",
            )

        extracted = JobDataExtractor.extract(normalized)

        with transaction.atomic():
            processed_email.event_type = extracted.get("event_type", "UNKNOWN")
            processed_email.detected_company = (extracted.get("company_name") or "")[:255]
            processed_email.detected_role = (extracted.get("job_title") or extracted.get("job_role") or "")[:500]
            processed_email.classification_confidence = extracted.get("confidence", 0.5)
            processed_email.processed_at = timezone.now()
            processed_email.processing_error = ""

            cls._apply_pipeline_rules(
                email_account=email_account,
                processed_email=processed_email,
                normalized=normalized,
                extracted=extracted,
                stats=stats,
            )

        return {
            "status": "success",
            "processing_status": processed_email.processing_status,
            "event_type": processed_email.event_type,
            "detected_company": processed_email.detected_company,
            "detected_role": processed_email.detected_role,
            "processing_error": processed_email.processing_error,
            "applications_created": stats.get("applications_created", 0),
            "updates_detected": stats.get("updates_detected", 0),
        }

    @classmethod
    def _apply_pipeline_rules(
        cls,
        email_account: EmailAccount,
        processed_email: ProcessedEmail,
        normalized: NormalizedEmail,
        extracted: Dict[str, Any],
        stats: Dict[str, int],
    ):
        """Applies classification outcome, matching, status progression, and application creation."""
        stats["messages_processed"] += 1
        is_app_event = extracted.get("is_application_event", False)
        event_type = extracted.get("event_type", "UNKNOWN")

        # Ignore noise, newsletters, job alert digests, and non-job platform notifications
        if not is_app_event or event_type in ("JOB_ALERT", "MARKETING", "UNRELATED_NOTIFICATION", "UNKNOWN"):
            reason = "Not recognized as a job application event"
            if event_type == "JOB_ALERT":
                reason = "Identified as job alert recommendation digest"
            elif event_type == "MARKETING":
                reason = "Identified as promotional or marketing email"
            elif event_type == "UNRELATED_NOTIFICATION":
                reason = "Identified as social network or platform notification"
            elif event_type == "UNKNOWN":
                reason = f"Unrecognized event type (confidence={extracted.get('confidence', 0):.2f})"
            elif not is_app_event:
                reason = f"Event type {event_type} marked as non-application event"

            processed_email.processing_status = "ignored"
            processed_email.processing_error = f"Ignored: {reason}"
            processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])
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

            if not JobApplicationEmailEvent.objects.filter(
                application=matched_app,
                processed_email=processed_email,
            ).exists():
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
            processed_email.processing_error = ""
            processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])
            stats["updates_detected"] += 1
            return

        # Case B: Ambiguous match -> Queue for user review
        if match_status == "ambiguous":
            processed_email.processing_status = "review_required"
            processed_email.processing_error = "Queued for user review: ambiguous application match"
            processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])

            _, review_created = EmailReviewItem.objects.get_or_create(
                user=user,
                processed_email=processed_email,
                resolution_status="pending",
                defaults={
                    "candidate_application": matched_app,
                    "review_reason": "ambiguous_application_match",
                    "extracted_data": extracted,
                },
            )
            if review_created:
                stats["reviews_queued"] += 1
            return

        # Case C: Confirmed application event (new application or duplicate prevention)
        if event_type in ("APPLICATION_CONFIRMATION", "APPLICATION_SUBMITTED") and extracted.get("company_name"):
            company = extracted["company_name"].strip()[:255]
            role = (extracted.get("job_title") or extracted.get("job_role") or "Applicant").strip()[:500]
            source = extracted.get("source_platform") or extracted.get("source")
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
                if not existing_app.job_link and extracted.get("job_url"):
                    existing_app.job_link = (extracted["job_url"] or "")[:1000]
                if not existing_app.recruiter_email and normalized.sender_email:
                    existing_app.recruiter_email = (normalized.sender_email or "")[:254]
                if hasattr(existing_app, "last_email_update_at"):
                    existing_app.last_email_update_at = timezone.now()
                existing_app.save()

                if not JobApplicationEmailEvent.objects.filter(
                    application=existing_app,
                    processed_email=processed_email,
                ).exists():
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
                processed_email.processing_error = ""
                processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])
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
                company=company[:255],
                role=role[:500],
                status="Applied",
                application_source=source,
                applied_date=app_date,
                location=(extracted.get("job_location") or "")[:255],
                job_link=(extracted.get("job_url") or "")[:1000],
                recruiter_name=(extracted.get("recruiter_name") or "")[:255],
                recruiter_email=(normalized.sender_email or "")[:254],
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
            processed_email.processing_error = ""
            processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])
            stats["applications_created"] += 1
            return

        # Status event without matching application (e.g. rejection or interview with unknown job)
        processed_email.processing_status = "review_required"
        processed_email.processing_error = "Queued for user review: status update without matching application"
        processed_email.save(update_fields=["processing_status", "processing_error", "event_type", "detected_company", "detected_role", "classification_confidence", "processed_at"])

        _, review_created = EmailReviewItem.objects.get_or_create(
            user=user,
            processed_email=processed_email,
            resolution_status="pending",
            defaults={
                "candidate_application": None,
                "review_reason": "status_update_without_matching_application",
                "extracted_data": extracted,
            },
        )
        if review_created:
            stats["reviews_queued"] += 1
