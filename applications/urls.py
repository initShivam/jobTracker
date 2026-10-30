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
]
