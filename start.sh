#!/bin/sh
set -eu

python manage.py migrate --noinput

exec gunicorn job_tracker.wsgi:application --bind "0.0.0.0:${PORT:-8080}"
