#!/bin/sh
set -eu

# Chabokan installs requirements from requirements.txt before starting the app.
# Keep this command focused on the production WSGI server.
# This intentionally omits --reload, which is a development-only Gunicorn option.
exec /usr/local/bin/gunicorn config.wsgi:application \
    --bind 0.0.0.0:3000 \
    --worker-class gevent \
    --workers 1 \
    --timeout 30 \
    --log-level info \
    --worker-connections 1000 \
    --max-requests 500 \
    --max-requests-jitter 100
