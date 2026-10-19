FROM python:3.13-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends gcc libpq-dev && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN SECRET_KEY=build-only-key DB_NAME=build-only-db ALLOWED_HOSTS=localhost python manage.py collectstatic --noinput

EXPOSE 8080

CMD ["/bin/sh", "/app/start.sh"]
