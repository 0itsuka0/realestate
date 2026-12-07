#!/bin/sh
set -eu

# Chabokan installs requirements during its deployment/startup preparation.
# Keep the install step from the provider's recommended custom-command pattern
# so the command also works if the platform skips its automatic package step.
python -m pip install -r /app/requirements.txt

# Match the current Chabokan Django service port (3000) unless PORT is supplied.
# Preserve the existing gevent worker/runtime limits; intentionally omit --reload.
exec /usr/local/bin/gunicorn config.wsgi:application \
    --bind "0.0.0.0:${PORT:-3000}" \
    --worker-class gevent \
    --workers 1 \
    --timeout 30 \
    --log-level info \
    --worker-connections 1000 \
    --max-requests 1000
