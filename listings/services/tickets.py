import hashlib

from django.conf import settings
from django.core.cache import cache


def is_contact_submission_rate_limited(request):
    """
    Throttle public contact-form POST attempts by the connecting IP.

    Only a one-way hash of REMOTE_ADDR is used as the cache key. Forwarded
    headers are intentionally ignored because they are user-controllable
    unless a trusted-proxy chain is configured explicitly.
    """
    remote_addr = request.META.get("REMOTE_ADDR", "").strip() or "unknown"
    address_digest = hashlib.sha256(remote_addr.encode("utf-8")).hexdigest()
    cache_key = f"public-contact:submit:v1:{address_digest}"

    limit = settings.CONTACT_SUBMISSION_LIMIT
    window_seconds = settings.CONTACT_SUBMISSION_WINDOW_SECONDS

    if cache.add(cache_key, 1, timeout=window_seconds):
        return False

    try:
        current_count = cache.incr(cache_key)
    except (ValueError, NotImplementedError):
        # The normal local-memory backend supports atomic incr. This fallback
        # keeps compatibility with simpler custom cache backends.
        current_count = cache.get(cache_key, 0) + 1
        cache.set(cache_key, current_count, timeout=window_seconds)

    return current_count > limit
