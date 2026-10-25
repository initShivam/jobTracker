"""Read-only diagnostics for configured job discovery providers."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError

from applications.models import JobProviderSync
from applications.services.job_discovery.adapters._common import board_entries
from applications.services.job_discovery.adapters.jooble import JoobleAdapter
from applications.services.job_discovery.sync import (
    _provider_countries,
    _provider_names,
    get_global_sync_preferences,
)


PROVIDERS = {
    "greenhouse": ("Greenhouse",),
    "lever": ("Lever",),
    "ashby": ("Ashby",),
    "adzuna": ("Adzuna",),
    "jooble": ("Jooble",),
}


def _configured_provider(provider: str) -> tuple[bool, list[str], str]:
    """Return readiness, missing setting names, and non-secret detail."""

    missing: list[str] = []
    detail = ""
    if provider == "greenhouse":
        entries = board_entries(getattr(settings, "GREENHOUSE_BOARD_TOKENS", ""))
        if not entries:
            missing.append("GREENHOUSE_BOARD_TOKENS")
        detail = f"board entries={len(entries)}"
    elif provider == "lever":
        entries = board_entries(getattr(settings, "LEVER_SITE_NAMES", ""))
        if not entries:
            missing.append("LEVER_SITE_NAMES")
        detail = f"site entries={len(entries)}"
    elif provider == "ashby":
        entries = board_entries(getattr(settings, "ASHBY_JOB_BOARD_NAMES", ""))
        if not entries:
            missing.append("ASHBY_JOB_BOARD_NAMES")
        detail = f"board entries={len(entries)}"
    elif provider == "adzuna":
        if not getattr(settings, "ADZUNA_APP_ID", ""):
            missing.append("ADZUNA_APP_ID")
        if not getattr(settings, "ADZUNA_APP_KEY", ""):
            missing.append("ADZUNA_APP_KEY")
    elif provider == "jooble":
        api_keys = JoobleAdapter._parse_api_keys(
            getattr(settings, "JOOBLE_API_KEYS", "")
        )
        single_key = getattr(settings, "JOOBLE_API_KEY", "")
        single_country = str(
            getattr(settings, "JOOBLE_API_COUNTRY", "us")
        ).casefold().strip()
        if single_key:
            api_keys.setdefault(single_country, single_key)

        countries = _provider_countries(get_global_sync_preferences())
        missing_countries = [
            country for country in countries if not api_keys.get(country)
        ]
        if not api_keys:
            missing.append("JOOBLE_API_KEY or JOOBLE_API_KEYS")
        if missing_countries:
            missing.append(
                "JOOBLE_API_KEYS (missing country keys: "
                + ", ".join(
                    country if re.fullmatch(r"[a-z]{2}", country) else "invalid-country"
                    for country in missing_countries
                )
                + ")"
            )
        if not getattr(settings, "JOB_DISCOVERY_SYNC_ROLES", ()):
            missing.append("JOB_DISCOVERY_SYNC_ROLES (Jooble requires keywords)")
        coverage = [
            f"{country if re.fullmatch(r'[a-z]{2}', country) else 'invalid-country'}="
            f"{'configured' if api_keys.get(country) else 'missing'}"
            for country in countries
        ]
        detail = "country key coverage=" + ", ".join(coverage)
    return not missing, missing, detail


def _recent_syncs(provider_names: tuple[str, ...]) -> dict[str, JobProviderSync]:
    """Fetch the most recent audit row for each provider without exposing errors."""

    latest: dict[str, JobProviderSync] = {}
    if not provider_names:
        return latest
    rows = JobProviderSync.objects.filter(provider_name__in=provider_names).order_by(
        "provider_name", "-started_at"
    )
    for row in rows:
        latest.setdefault(row.provider_name.casefold(), row)
    return latest


class Command(BaseCommand):
    help = "Report job provider configuration and recent sync results without making provider requests."

    def handle(self, *args, **options):
        selected = list(
            dict.fromkeys(
                name.strip() for name in _provider_names() if name.strip()
            )
        )
        known_selected = [
            name
            for name in selected
            if name in PROVIDERS or name in {"fixture", "demo"}
        ]
        unknown_selection_count = len(selected) - len(known_selected)
        self.stdout.write(
            f"Automatic discovery enabled: {bool(getattr(settings, 'JOB_DISCOVERY_ENABLED', False))}"
        )
        self.stdout.write(
            "Selected providers: "
            + (", ".join(known_selected) if known_selected else "none")
        )
        if unknown_selection_count:
            self.stdout.write(
                f"Unsupported/invalid provider selections omitted: {unknown_selection_count}"
            )
        countries = _provider_countries(get_global_sync_preferences())
        roles = get_global_sync_preferences().target_roles
        safe_countries = [
            country for country in countries if re.fullmatch(r"[a-z]{2}", country)
        ]
        invalid_country_count = len(countries) - len(safe_countries)
        country_summary = ", ".join(safe_countries) or "none"
        if invalid_country_count:
            country_summary += f"; invalid entries omitted={invalid_country_count}"
        self.stdout.write("Global sync countries: " + country_summary)
        self.stdout.write(
            "Global role queries: "
            + (f"{len(roles)} configured" if roles else "none configured")
        )

        for provider, (label,) in PROVIDERS.items():
            configured, missing, detail = _configured_provider(provider)
            selected_label = "yes" if provider in selected else "no"
            readiness = "yes" if configured else "no"
            fields = [
                f"selected={selected_label}",
                f"fully configured={readiness}",
            ]
            if missing:
                fields.append("missing=" + "; ".join(missing))
            if detail:
                fields.append(detail)
            self.stdout.write(f"{label}: " + " | ".join(fields))

        if any(name in {"fixture", "demo"} for name in selected):
            self.stdout.write("Demo fixtures: development-only; not a live provider")

        try:
            latest = _recent_syncs(tuple(label for label, in PROVIDERS.values()))
        except DatabaseError:
            self.stdout.write("Recent provider sync history: unavailable (database read failed)")
            return

        self.stdout.write("Recent provider syncs:")
        for provider, (label,) in PROVIDERS.items():
            row = latest.get(label.casefold())
            if row is None:
                self.stdout.write(f"  {label}: none recorded")
                continue
            status = (
                row.status
                if row.status in {"running", "succeeded", "partial", "failed"}
                else "unknown"
            )
            self.stdout.write(
                "  %s: status=%s started=%s fetched=%d created=%d updated=%d expired=%d rejected=%d"
                % (
                    label,
                    status,
                    row.started_at.isoformat(),
                    row.fetched,
                    row.created,
                    row.updated,
                    row.expired,
                    row.rejected,
                )
            )
