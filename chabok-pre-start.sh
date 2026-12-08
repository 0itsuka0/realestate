#!/usr/bin/env bash
set -euo pipefail

# Run only committed migrations; never generate migrations on the production host.
python manage.py migrate --noinput

# Ensure the owner can still enter the admin after a completely fresh database is created.
# This is a no-op whenever an active superuser already exists.
python manage.py ensure_recovery_superuser

python manage.py collectstatic --noinput
