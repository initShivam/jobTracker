from django.urls import path
from .views import (
    EmailDashboardView,
    EmailReprocessView,
    EmailReviewActionView,
    EmailSyncNowView,
    GmailCallbackView,
    GmailConnectView,
    GmailDisconnectView,
)

app_name = "email_integration"

urlpatterns = [
    path("", EmailDashboardView.as_view(), name="dashboard"),
    path("connect/", GmailConnectView.as_view(), name="connect"),
    path("callback/", GmailCallbackView.as_view(), name="callback"),
    path("disconnect/", GmailDisconnectView.as_view(), name="disconnect"),
    path("sync-now/", EmailSyncNowView.as_view(), name="sync_now"),
    path("review/<int:pk>/", EmailReviewActionView.as_view(), name="review_action"),
    path("reprocess/<int:pk>/", EmailReprocessView.as_view(), name="reprocess_email"),
    path("reprocess/all/", EmailReprocessView.as_view(), name="reprocess_all"),
]
