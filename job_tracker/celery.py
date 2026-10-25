"""Celery application for scheduled Django background work."""

import os

from celery import Celery


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "job_tracker.settings")

app = Celery("job_tracker")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
