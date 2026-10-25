"""Run a bounded, explicit job provider synchronization."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from applications.services.job_discovery.sync import (
    get_configured_adapters,
    get_global_sync_preferences,
    acquire_job_discovery_lock,
    get_job_preference,
    rebuild_recommendations,
    release_job_discovery_lock,
    sync_global_postings,
    sync_configured_postings,
)


class Command(BaseCommand):
    help = "Synchronize permitted job postings and optionally rebuild one user's recommendations."

    def add_arguments(self, parser):
        parser.add_argument("--provider", default=None)
        parser.add_argument("--user", dest="username", default=None)
        parser.add_argument("--max-pages", type=int, default=1)
        parser.add_argument("--page-size", type=int, default=25)

    def handle(self, *args, **options):
        User = get_user_model()
        user = None
        username = options.get("username")
        if username:
            try:
                user = User.objects.get(username=username)
            except User.DoesNotExist as exc:
                raise CommandError("The requested user does not exist.") from exc

        if user is None and options.get("provider") is None:
            lock_token = acquire_job_discovery_lock()
            if lock_token is None:
                raise CommandError("A job synchronization is already running.")
            try:
                result = sync_global_postings(
                    max_pages=options["max_pages"],
                    page_size=options["page_size"],
                )
            finally:
                release_job_discovery_lock(lock_token)
            for error in result.configuration_errors:
                self.stdout.write(self.style.WARNING(f"provider-error: {error}"))
            if not result.outcomes and result.configuration_errors:
                raise CommandError("No configured provider completed synchronization.")
            for outcome in result.outcomes:
                self.stdout.write(
                    self.style.SUCCESS(
                        "provider=%s status=%s fetched=%d created=%d updated=%d expired=%d"
                        % (
                            outcome.provider,
                            outcome.status,
                            outcome.fetched,
                            outcome.created,
                            outcome.updated,
                            outcome.expired,
                        )
                    )
                )
                for error in outcome.errors:
                    self.stdout.write(self.style.WARNING(f"provider-error: {error}"))
            return

        adapters, configuration_errors = get_configured_adapters(options.get("provider"))
        if not adapters:
            raise CommandError("; ".join(configuration_errors) or "No permitted provider is configured.")
        preferences = get_job_preference(user) if user else None
        if preferences is None:
            preferences = get_global_sync_preferences()
        lock_token = acquire_job_discovery_lock()
        if lock_token is None:
            raise CommandError("A job synchronization is already running.")
        try:
            result = sync_configured_postings(
                preferences,
                adapters=adapters,
                max_pages=options["max_pages"],
                page_size=options["page_size"],
            )
            if user:
                try:
                    result.recommendations = rebuild_recommendations(user)
                except Exception as exc:
                    result.errors.append(str(exc))
        finally:
            release_job_discovery_lock(lock_token)
        skipped = max(
            result.fetched - result.created - result.updated - result.rejected,
            0,
        )
        provider_status = (
            "succeeded"
            if result.completed
            else "partial"
            if result.fetched or result.created or result.updated
            else "failed"
        )
        self.stdout.write(
            self.style.SUCCESS(
                "provider=%s demo=%s status=%s fetched=%d created=%d updated=%d skipped=%d failed=%d recommendations=%d"
                % (
                    result.provider,
                    result.is_demo,
                    provider_status,
                    result.fetched,
                    result.created,
                    result.updated,
                    skipped,
                    result.rejected,
                    result.recommendations,
                )
            )
        )
        for error in result.errors:
            self.stdout.write(self.style.WARNING(f"provider-error: {error}"))
