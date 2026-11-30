from django.urls import path

from .views import (
    LandingPageView,
    DashboardView,
    ApplicationListView,
    ApplicationDetailView,
    ApplicationCreateView,
    ApplicationUpdateView,
    ApplicationDeleteView,
    resume_download_view,
    ResumeAnalysisView,
    ResumeAnalysisSubmitView,
    ResumeAnalysisDetailView,
    ResumeAnalysisDeleteView,
    ResumeBuilderView,
    ResumeBuilderDeleteView,
    ResumePreviewView,
    ResumeImportView,
    resume_duplicate_view,
    resume_ai_suggest_view,
)
from .job_views import (
    ApiJobListView,
    ApiJobMatchDetailView,
    ApiJobPreferenceView,
    ApiJobRefreshView,
    ApiJobSaveView,
    JobMatchDetailView,
    JobMatchesRefreshView,
    JobMatchesView,
    JobPreferenceView,
)
from .company_views import (
    ApiCompanyDetailView,
    ApiCompanyEvidenceView,
    ApiCompanyExternalSearchView,
    ApiCompanyFromJobView,
    ApiCompanyImportView,
    ApiCompanyListView,
    ApiCompanyRefreshView,
    ApiCompanyResearchStatusView,
    ApiCompanyResearchView,
    ApiCompanySaveView,
    ApiUserActivityLogView,
    ApiUserCompanyIntelDetailView,
    ApiUserCompanyIntelListView,
    ApiUserSearchHistoryView,
    CompanyDetailView,
    CompanyListView,
)


urlpatterns = [
    path("", LandingPageView.as_view(), name="landing"),

    path("dashboard/", DashboardView.as_view(), name="dashboard"),

    path("applications/", ApplicationListView.as_view(), name="application_list"),

    path("applications/add/", ApplicationCreateView.as_view(), name="application_create"),

    path("applications/<int:pk>/", ApplicationDetailView.as_view(), name="application_detail"),

    path("applications/<int:pk>/edit/", ApplicationUpdateView.as_view(), name="application_update"),

    path("applications/<int:pk>/resume/", resume_download_view, name="resume_download"),
    path("applications/<int:pk>/delete/", ApplicationDeleteView.as_view(), name="application_delete"),
    path("resume-analysis/", ResumeAnalysisView.as_view(), name="resume_analysis"),
    path("resumes/", ResumeBuilderView.as_view(), name="resume_builder"),
    path("resumes/new/", ResumeBuilderView.as_view(), name="resume_builder_new"),
    path("resumes/import/", ResumeImportView.as_view(), name="resume_builder_import"),
    path("resumes/<int:pk>/edit/", ResumeBuilderView.as_view(), name="resume_builder_edit"),
    path("resumes/<int:pk>/delete/", ResumeBuilderDeleteView.as_view(), name="resume_builder_delete"),
    path("resumes/<int:pk>/duplicate/", resume_duplicate_view, name="resume_builder_duplicate"),
    path("resumes/<int:pk>/preview/", ResumePreviewView.as_view(), name="resume_builder_preview"),
    path("resumes/<int:pk>/ai-suggest/", resume_ai_suggest_view, name="resume_builder_ai_suggest"),
    path(
        "resume-analysis/analyze/",
        ResumeAnalysisSubmitView.as_view(),
        name="resume_analysis_submit",
    ),
    path(
        "resume-analysis/<int:pk>/",
        ResumeAnalysisDetailView.as_view(),
        name="resume_analysis_detail",
    ),
    path(
        "resume-analysis/<int:pk>/delete/",
        ResumeAnalysisDeleteView.as_view(),
        name="resume_analysis_delete",
    ),
    path("job-matches/", JobMatchesView.as_view(), name="job_matches"),
    path(
        "job-matches/preferences/",
        JobPreferenceView.as_view(),
        name="job_preferences",
    ),
    path(
        "job-matches/refresh/",
        JobMatchesRefreshView.as_view(),
        name="job_matches_refresh",
    ),
    path(
        "job-matches/<int:pk>/",
        JobMatchDetailView.as_view(),
        name="job_match_detail",
    ),
    path("api/jobs/", ApiJobListView.as_view(), name="api_jobs"),
    path(
        "api/jobs/recommended/",
        ApiJobListView.as_view(),
        {"recommended": True},
        name="api_recommended_jobs",
    ),
    path(
        "api/jobs/refresh/",
        ApiJobRefreshView.as_view(),
        name="api_jobs_refresh",
    ),
    path(
        "api/jobs/<int:pk>/match-details/",
        ApiJobMatchDetailView.as_view(),
        name="api_job_match_details",
    ),
    path(
        "api/jobs/<int:pk>/save/",
        ApiJobSaveView.as_view(),
        name="api_job_save",
    ),
    path(
        "api/job-preferences/",
        ApiJobPreferenceView.as_view(),
        name="api_job_preferences",
    ),
    # Company Technology Intelligence
    path("companies/", CompanyListView.as_view(), name="company_list"),
    path("companies/<int:pk>/", CompanyDetailView.as_view(), name="company_detail"),
    path("api/companies/", ApiCompanyListView.as_view(), name="api_companies"),
    path("api/companies/search-external/", ApiCompanyExternalSearchView.as_view(), name="api_companies_search_external"),
    path("api/companies/import/", ApiCompanyImportView.as_view(), name="api_companies_import"),
    path("api/companies/<int:pk>/", ApiCompanyDetailView.as_view(), name="api_company_detail"),
    path("api/companies/<int:pk>/save/", ApiCompanySaveView.as_view(), name="api_company_save"),
    path("api/company-intel/", ApiUserCompanyIntelListView.as_view(), name="api_company_intel_list"),
    path("api/company-intel/<int:pk>/", ApiUserCompanyIntelDetailView.as_view(), name="api_company_intel_detail"),
    path("api/activities/", ApiUserActivityLogView.as_view(), name="api_user_activities"),
    path("api/search-history/", ApiUserSearchHistoryView.as_view(), name="api_user_search_history"),
    path("api/companies/<int:pk>/research/", ApiCompanyResearchView.as_view(), name="api_company_research"),
    path("api/companies/<int:pk>/research-status/", ApiCompanyResearchStatusView.as_view(), name="api_company_research_status"),
    path("api/companies/<int:pk>/evidence/", ApiCompanyEvidenceView.as_view(), name="api_company_evidence"),
    path("api/companies/<int:pk>/refresh/", ApiCompanyRefreshView.as_view(), name="api_company_refresh"),
    path("api/companies/from-job/<int:job_id>/", ApiCompanyFromJobView.as_view(), name="api_company_from_job"),
]
