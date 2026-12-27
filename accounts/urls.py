from django.urls import path, reverse_lazy

from .views import (
    RegisterView,
    UserLoginView,
    UserLogoutView,
    EmailVerificationSentView,
    VerifyEmailView,
    ResendVerificationEmailView,
    ProfileView,
    ProfileResumeDownloadView,
    ProfileResumeImportView,
    ProfileResumeImportConfirmView,
    UserPasswordChangeView,
    DeleteAccountView,
)
from django.contrib.auth.views import (
    PasswordResetView,
    PasswordResetDoneView,
    PasswordResetConfirmView,
    PasswordResetCompleteView,
)


urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    path("verify-email/sent/", EmailVerificationSentView.as_view(), name="email_verification_sent"),
    path("verify-email/resend/", ResendVerificationEmailView.as_view(), name="resend_verification_email"),
    path("verify-email/<uidb64>/<token>/", VerifyEmailView.as_view(), name="verify_email"),
    path("login/", UserLoginView.as_view(), name="login"),
    path("logout/", UserLogoutView.as_view(), name="logout"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("profile/import-resume/", ProfileResumeImportView.as_view(), name="profile_resume_import"),
    path("profile/import-resume/confirm/", ProfileResumeImportConfirmView.as_view(), name="profile_resume_import_confirm"),
    path(
        "profile/resume/",
        ProfileResumeDownloadView.as_view(),
        name="profile_resume_download",
    ),
    path("password-change/", UserPasswordChangeView.as_view(), name="password_change"),
    path("profile/delete/", DeleteAccountView.as_view(), name="delete_account"),
    path(
    "password-reset/",
    PasswordResetView.as_view(
        template_name="accounts/password_reset.html",
        email_template_name="accounts/password_reset_email.html",
        success_url=reverse_lazy("password_reset_done"),
    ),
    name="password_reset",
),

path(
    "password-reset/done/",
    PasswordResetDoneView.as_view(
        template_name="accounts/password_reset_done.html",
    ),
    name="password_reset_done",
),

path(
    "reset/<uidb64>/<token>/",
    PasswordResetConfirmView.as_view(
        template_name="accounts/password_reset_confirm.html",
        success_url=reverse_lazy("password_reset_complete"),
    ),
    name="password_reset_confirm",
),

path(
    "reset/done/",
    PasswordResetCompleteView.as_view(
        template_name="accounts/password_reset_complete.html",
    ),
    name="password_reset_complete",
),
]
