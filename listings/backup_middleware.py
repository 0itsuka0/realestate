"""Temporarily stop new site requests while a database/media restore is applied."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse

from .backup_service import BackupError, recover_interrupted_restore, restore_file_lock

_state_lock = threading.Lock()
_active_requests = 0
_maintenance_active = False
_RESTORE_PATH = "/admin/backup-restore/apply/"


def _cooperative_sleep(seconds: float) -> None:
    try:
        from gevent import sleep

        sleep(seconds)
    except ImportError:
        time.sleep(seconds)


def start_maintenance(timeout: int = 30) -> None:
    global _maintenance_active
    with _state_lock:
        if _maintenance_active:
            raise BackupError("سایت در حال حاضر در حالت تعمیرات است.")
        _maintenance_active = True

    deadline = time.monotonic() + timeout
    while True:
        with _state_lock:
            active = _active_requests
        if active == 0:
            return
        if time.monotonic() >= deadline:
            stop_maintenance()
            raise BackupError("درخواست‌های فعال سایت در زمان مجاز پایان نیافتند؛ بازیابی انجام نشد.")
        _cooperative_sleep(0.1)


def stop_maintenance() -> None:
    global _maintenance_active
    with _state_lock:
        _maintenance_active = False


def _begin_request() -> bool:
    global _active_requests
    with _state_lock:
        if _maintenance_active:
            return False
        _active_requests += 1
        return True


def _finish_request() -> None:
    global _active_requests
    with _state_lock:
        _active_requests = max(0, _active_requests - 1)


def _recover_before_request() -> bool:
    root = Path(settings.PERSISTENT_ROOT).resolve()
    journal = root / ".realestate-restore-journal.json"
    if not journal.exists():
        return True
    try:
        with restore_file_lock():
            recover_interrupted_restore()
            stop_maintenance()
        return True
    except BackupError:
        return False
    except Exception:
        return False


class BackupRestoreMaintenanceMiddleware:
    """Block new requests during restore and recover interrupted transactions on boot."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == _RESTORE_PATH:
            return self.get_response(request)

        if not _recover_before_request():
            return HttpResponse(
                "سامانه موقتاً در حال بازیابی اطلاعات است. لطفاً کمی بعد دوباره تلاش کنید.",
                status=503,
                content_type="text/plain; charset=utf-8",
                headers={"Retry-After": "10", "Cache-Control": "no-store"},
            )
        if not _begin_request():
            return HttpResponse(
                "سامانه موقتاً در حال بازیابی اطلاعات است. لطفاً کمی بعد دوباره تلاش کنید.",
                status=503,
                content_type="text/plain; charset=utf-8",
                headers={"Retry-After": "10", "Cache-Control": "no-store"},
            )

        try:
            response = self.get_response(request)
        except Exception:
            _finish_request()
            raise

        if response.streaming:
            original_content = response.streaming_content

            def tracked_content():
                try:
                    yield from original_content
                finally:
                    _finish_request()

            response.streaming_content = tracked_content()
        else:
            _finish_request()
        return response
