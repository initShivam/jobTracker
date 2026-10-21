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
]
