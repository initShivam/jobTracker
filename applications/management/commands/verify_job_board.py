"""Verify an explicitly supplied public Greenhouse, Lever, or Ashby board."""

from django.core.management.base import BaseCommand, CommandError

from applications.services.job_discovery.board_discovery import (
    BoardCandidate,
    candidate_from_public_url,
    verify_board,
)


class Command(BaseCommand):
    help = "Verify one public ATS board without fetching or storing job postings."

    def add_arguments(self, parser):
        parser.add_argument("--url", required=True)
        parser.add_argument("--company", default="")
        parser.add_argument("--timeout", type=float, default=15)

    def handle(self, *args, **options):
        try:
            candidate = candidate_from_public_url(
                options["url"],
                company_name=options["company"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        result = verify_board(candidate, timeout=options["timeout"])
        label = result.candidate.company_name or result.candidate.slug
        if result.verified:
            self.stdout.write(
                self.style.SUCCESS(
                    f"verified {label} ({result.candidate.ats}/{result.candidate.slug}); "
                    f"{result.jobs_count} published postings"
                )
            )
            return

        status = f" HTTP {result.status_code}" if result.status_code else ""
        raise CommandError(f"could not verify {label}:{status} {result.message}")
