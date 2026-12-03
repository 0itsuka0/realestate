#!/usr/bin/env bash
set -euo pipefail

# Run only committed migrations; never generate migrations on the production host.
python manage.py migrate --noinput
python manage.py collectstatic --noinput
