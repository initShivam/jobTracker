"""Clearly labelled development fixtures; never presented as live provider data."""

from __future__ import annotations

from datetime import datetime, timezone

from ..base import JobRecord, ProviderPage


class FixtureAdapter:
    source_name = "Demo fixtures"
    documentation_url = ""
    attribution_url = ""
    is_demo = True

    def search(
        self,
        query: str,
        *,
        country: str,
        page: int = 1,
        page_size: int = 25,
    ) -> ProviderPage:
        now = datetime.now(timezone.utc)
        records = (
            JobRecord(
                source_name=self.source_name,
                source_job_id="demo-python-backend-001",
                title="Python Backend Developer",
                company_name="Demo Cloud Systems",
                description=(
                    "Build Python and Django backend services with PostgreSQL and REST APIs. "
                    "Required: Python, Django, SQL. 1+ years experience. Remote friendly."
                ),
                original_url="https://example.com/demo/python-backend-001",
                location="Bengaluru, India",
                country="in",
                work_mode="remote",
                employment_type="Full-time",
                experience_level="entry",
                salary_currency="INR",
                posted_at=now,
            ),
            JobRecord(
                source_name=self.source_name,
                source_job_id="demo-data-analyst-002",
                title="Data Analyst Intern",
                company_name="Demo Insights Lab",
                description=(
                    "Analyze product data with Python, SQL, Pandas, and Excel. "
                    "Preferred: Power BI. Internship for students and freshers."
                ),
                original_url="https://example.com/demo/data-analyst-002",
                location="Mumbai, India",
                country="in",
                work_mode="hybrid",
                employment_type="Internship",
                experience_level="internship",
                salary_currency="INR",
                posted_at=now,
            ),
            JobRecord(
                source_name=self.source_name,
                source_job_id="demo-ml-remote-003",
                title="Remote Machine Learning Engineer",
                company_name="Demo Global AI",
                description=(
                    "Develop machine learning systems using Python and TensorFlow. "
                    "Required: Python, machine learning. Preferred: Docker and AWS. "
                    "Remote role open worldwide."
                ),
                original_url="https://example.com/demo/ml-remote-003",
                location="Worldwide remote",
                country="us",
                work_mode="remote",
                employment_type="Full-time",
                experience_level="mid",
                salary_currency="USD",
                posted_at=now,
            ),
        )
        query_text = query.casefold().strip()
        if query_text:
            records = tuple(
                record
                for record in records
                if query_text in record.title.casefold()
                or query_text in record.description.casefold()
            )
        records = tuple(
            record for record in records if not country or record.country == country
        )
        start = max(0, (page - 1) * page_size)
        selected = records[start : start + min(page_size, 50)]
        return ProviderPage(
            jobs=selected,
            page=page,
            has_more=start + len(selected) < len(records),
        )
