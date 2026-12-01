#!/bin/sh
set -e

echo "[core] Running database migrations..."
python manage.py migrate --noinput

echo "[core] Loading idempotent seed data..."
python manage.py seed_data

echo "[core] Starting Gunicorn server on :8000..."
exec gunicorn core_project.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers 2 \
    --threads 4 \
    --timeout 60
