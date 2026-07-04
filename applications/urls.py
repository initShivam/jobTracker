from django.urls import path

from .views import (
    LandingPageView,
    DashboardView,
    ApplicationListView,
    ApplicationDetailView,
    ApplicationCreateView,
    ApplicationUpdateView,
    ApplicationDeleteView,
)

urlpatterns = [
    path("", LandingPageView.as_view(), name="landing"),

    path("dashboard/", DashboardView.as_view(), name="dashboard"),

    path("applications/", ApplicationListView.as_view(), name="application_list"),

    path("applications/add/", ApplicationCreateView.as_view(), name="application_create"),

    path("applications/<int:pk>/", ApplicationDetailView.as_view(), name="application_detail"),

    path("applications/<int:pk>/edit/", ApplicationUpdateView.as_view(), name="application_update"),

    path("applications/<int:pk>/delete/", ApplicationDeleteView.as_view(), name="application_delete"),
]