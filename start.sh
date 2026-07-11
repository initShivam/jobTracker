#!/bin/sh

python manage.py migrate --noinput
python manage.py collectstatic --noinput

exec gunicorn job_tracker.wsgi:application --bind 0.0.0.0:$PORT