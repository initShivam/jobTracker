from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count, Q
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import (
    TemplateView,
    ListView,
    DetailView,
    CreateView,
    UpdateView,
    DeleteView,
)

from .forms import JobApplicationForm
from .models import JobApplication


# ==========================================
# Landing Page
# ==========================================

class LandingPageView(TemplateView):
    template_name = "applications/landing.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("dashboard")

        return super().dispatch(request, *args, **kwargs)


# ==========================================
# Dashboard
# ==========================================

class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "applications/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        applications = JobApplication.objects.filter(
            user=self.request.user
        )

        context["total_applications"] = applications.count()
        context["applied_count"] = applications.filter(status="Applied").count()
        context["interview_count"] = applications.filter(status="Interview").count()
        context["offer_count"] = applications.filter(status="Offer").count()
        context["accepted_count"] = applications.filter(status="Accepted").count()
        context["rejected_count"] = applications.filter(status="Rejected").count()

        context["recent_applications"] = applications.order_by(
            "-created_at"
        )[:5]

        context["recent_activity"] = applications.order_by(
            "-updated_at"
        )[:5]

        context["upcoming_interviews"] = applications.filter(
            status="Interview",
            interview_date__isnull=False,
        ).order_by("interview_date")[:5]

        chart_data = (
            applications
            .values("status")
            .annotate(total=Count("id"))
            .order_by("status")
        )

        context["chart_labels"] = [
            item["status"] for item in chart_data
        ]

        context["chart_values"] = [
            item["total"] for item in chart_data
        ]

        return context


# ==========================================
# Application List
# ==========================================

class ApplicationListView(LoginRequiredMixin, ListView):
    model = JobApplication
    template_name = "applications/application_list.html"
    context_object_name = "applications"
    paginate_by = 10

    def get_queryset(self):

        queryset = JobApplication.objects.filter(
            user=self.request.user
        ).order_by("-applied_date")

        # Search
        query = self.request.GET.get("q", "")

        if query:
            queryset = queryset.filter(
                Q(company__icontains=query) |
                Q(role__icontains=query) |
                Q(location__icontains=query)
            )

        # Status Filter
        status = self.request.GET.get("status", "")

        if status:
            queryset = queryset.filter(status=status)

        # Employment Type Filter
        employment_type = self.request.GET.get(
            "employment_type",
            ""
        )

        if employment_type:
            queryset = queryset.filter(
                employment_type=employment_type
            )

        # Source Filter
        source = self.request.GET.get("source", "")

        if source:
            queryset = queryset.filter(
                application_source=source
            )

        return queryset

    def get_context_data(self, **kwargs):

        context = super().get_context_data(**kwargs)

        context["query"] = self.request.GET.get("q", "")
        context["status"] = self.request.GET.get("status", "")
        context["employment_type"] = self.request.GET.get(
            "employment_type",
            ""
        )
        context["source"] = self.request.GET.get("source", "")

        return context


# ==========================================
# Application Detail
# ==========================================

class ApplicationDetailView(LoginRequiredMixin, DetailView):
    model = JobApplication
    template_name = "applications/application_detail.html"
    context_object_name = "application"

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )


# ==========================================
# Create Application
# ==========================================

class ApplicationCreateView(LoginRequiredMixin, CreateView):
    model = JobApplication
    form_class = JobApplicationForm
    template_name = "applications/application_form.html"
    success_url = reverse_lazy("application_list")

    def form_valid(self, form):
        form.instance.user = self.request.user

        messages.success(
            self.request,
            "Application added successfully."
        )

        return super().form_valid(form)


# ==========================================
# Update Application
# ==========================================

class ApplicationUpdateView(LoginRequiredMixin, UpdateView):
    model = JobApplication
    form_class = JobApplicationForm
    template_name = "applications/application_form.html"
    success_url = reverse_lazy("application_list")

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )

    def form_valid(self, form):

        messages.success(
            self.request,
            "Application updated successfully."
        )

        return super().form_valid(form)


# ==========================================
# Delete Application
# ==========================================

class ApplicationDeleteView(LoginRequiredMixin, DeleteView):
    model = JobApplication
    template_name = "applications/application_confirm_delete.html"
    context_object_name = "object"
    success_url = reverse_lazy("application_list")

    def get_queryset(self):
        return JobApplication.objects.filter(
            user=self.request.user
        )

    def form_valid(self, form):

        messages.success(
            self.request,
            "Application deleted successfully."
        )

        return super().form_valid(form)