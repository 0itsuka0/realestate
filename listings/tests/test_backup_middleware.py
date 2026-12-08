import tempfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from django.http import HttpResponse, StreamingHttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from listings import backup_middleware
from listings.backup_service import BackupError


class BackupRestoreMiddlewareTests(SimpleTestCase):
    def setUp(self):
        backup_middleware._active_requests = 0
        backup_middleware._maintenance_active = False
        self.factory = RequestFactory()

    def tearDown(self):
        backup_middleware._active_requests = 0
        backup_middleware._maintenance_active = False

    def test_normal_request_is_passed_through_and_request_count_is_released(self):
        with tempfile.TemporaryDirectory() as temporary:
            middleware = backup_middleware.BackupRestoreMaintenanceMiddleware(
                lambda request: HttpResponse("ok")
            )
            with override_settings(PERSISTENT_ROOT=Path(temporary)):
                response = middleware(self.factory.get("/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(backup_middleware._active_requests, 0)

    def test_requests_are_blocked_during_maintenance(self):
        backup_middleware._maintenance_active = True
        with tempfile.TemporaryDirectory() as temporary:
            middleware = backup_middleware.BackupRestoreMaintenanceMiddleware(
                lambda request: HttpResponse("must not execute")
            )
            with override_settings(PERSISTENT_ROOT=Path(temporary)):
                response = middleware(self.factory.get("/"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(backup_middleware._active_requests, 0)

    def test_streaming_request_stays_active_until_stream_is_consumed(self):
        with tempfile.TemporaryDirectory() as temporary:
            middleware = backup_middleware.BackupRestoreMaintenanceMiddleware(
                lambda request: StreamingHttpResponse(iter(["one", "two"]))
            )
            with override_settings(PERSISTENT_ROOT=Path(temporary)):
                response = middleware(self.factory.get("/"))
                self.assertEqual(backup_middleware._active_requests, 1)
                self.assertEqual(list(response.streaming_content), [b"one", b"two"])
        self.assertEqual(backup_middleware._active_requests, 0)

    def test_maintenance_timeout_resets_maintenance_state(self):
        backup_middleware._active_requests = 1
        with self.assertRaises(BackupError):
            backup_middleware.start_maintenance(timeout=0)
        self.assertFalse(backup_middleware._maintenance_active)

    def test_interrupted_restore_journal_is_recovered_before_serving_request(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".realestate-restore-journal.json").write_text("{}", encoding="utf-8")
            middleware = backup_middleware.BackupRestoreMaintenanceMiddleware(
                lambda request: HttpResponse("recovered")
            )
            with (
                override_settings(PERSISTENT_ROOT=root),
                patch(
                    "listings.backup_middleware.restore_file_lock",
                    return_value=nullcontext(),
                ),
                patch(
                    "listings.backup_middleware.recover_interrupted_restore"
                ) as recover,
            ):
                response = middleware(self.factory.get("/"))
        recover.assert_called_once_with()
        self.assertEqual(response.status_code, 200)


