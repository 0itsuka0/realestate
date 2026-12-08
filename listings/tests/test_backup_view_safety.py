import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from listings.backup_service import BackupError, cleanup_workspace, new_workspace
from listings.backup_views import SESSION_KEY, UPLOAD_TTL_SECONDS


class BackupViewSafetyTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="viewbackupowner",
            email="viewbackupowner@example.com",
            password="View-Backup-Owner-2026!",
        )
        self.manager = User.objects.create_user(
            username="viewbackupmanager",
            password="View-Backup-Manager-2026!",
            is_staff=True,
        )
        self.client = Client()
        self.client.force_login(self.owner)
        self.upload_ids = []

    def tearDown(self):
        for upload_id in self.upload_ids:
            cleanup_workspace(upload_id)

    def _create_upload_state(
        self,
        *,
        status="uploading",
        size=1,
        received=1,
        file_bytes=b"x",
        create_file=True,
        created_at=None,
    ):
        upload_id = uuid.uuid4().hex
        workspace = new_workspace(upload_id)
        self.upload_ids.append(upload_id)
        upload_path = workspace / "upload.rebackup.part"
        if create_file:
            upload_path.write_bytes(file_bytes)

        session = self.client.session
        session[SESSION_KEY] = {
            "id": upload_id,
            "filename": "manual-backup.rebackup",
            "size": size,
            "received": received,
            "next_index": received,
            "created_at": time.time() if created_at is None else created_at,
            "status": status,
        }
        session.save()
        return upload_id, workspace, upload_path

    def test_expired_upload_session_is_discarded_and_workspace_removed(self):
        upload_id, workspace, _ = self._create_upload_state(
            created_at=time.time() - UPLOAD_TTL_SECONDS - 1
        )

        response = self.client.post(
            reverse("backup_upload_verify"),
            {"upload_id": upload_id, "password": "valid-password-2026"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(workspace.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_malformed_upload_session_is_discarded(self):
        session = self.client.session
        session[SESSION_KEY] = {"id": "not-a-uuid"}
        session.save()

        response = self.client.post(
            reverse("backup_upload_verify"),
            {"upload_id": "not-a-uuid", "password": "valid-password-2026"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_non_owner_is_denied_by_every_backup_mutation_endpoint(self):
        client = Client()
        client.force_login(self.manager)
        endpoints = (
            "backup_download",
            "backup_upload_start",
            "backup_upload_chunk",
            "backup_upload_verify",
            "backup_restore_apply",
            "backup_upload_abort",
        )

        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                response = client.post(reverse(endpoint), {})
                self.assertEqual(response.status_code, 403)

    def test_download_renders_error_when_backup_creation_fails(self):
        with patch(
            "listings.backup_views.create_encrypted_backup",
            side_effect=BackupError("simulated backup error"),
        ):
            response = self.client.post(
                reverse("backup_download"),
                {
                    "password": "valid-backup-password-2026",
                    "password_confirm": "valid-backup-password-2026",
                },
            )

        self.assertEqual(response.status_code, 400)

    def test_download_cleans_workspace_when_package_creation_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary) / "workspace"
            workspace.mkdir()
            encrypted_path = workspace / "backup.rebackup"
            encrypted_path.write_bytes(b"encrypted")
            summary = {"database_size": 1, "arvan_inventory_references": 0}
            with (
                patch(
                    "listings.backup_views.create_encrypted_backup",
                    return_value=(encrypted_path, workspace, summary),
                ),
                patch(
                    "listings.backup_views.create_backup_download_package",
                    side_effect=BackupError("simulated package error"),
                ),
            ):
                response = self.client.post(
                    reverse("backup_download"),
                    {
                        "password": "valid-backup-password-2026",
                        "password_confirm": "valid-backup-password-2026",
                    },
                )

            self.assertEqual(response.status_code, 500)
            self.assertFalse(workspace.exists())

    def test_upload_start_rejects_non_numeric_size_and_handles_workspace_error(self):
        invalid = self.client.post(
            reverse("backup_upload_start"),
            {"filename": "backup.rebackup", "size": "not-a-number"},
        )
        self.assertEqual(invalid.status_code, 400)

        with patch(
            "listings.backup_views.new_workspace",
            side_effect=OSError("simulated disk error"),
        ):
            failed = self.client.post(
                reverse("backup_upload_start"),
                {"filename": "backup.rebackup", "size": "1"},
            )
        self.assertEqual(failed.status_code, 500)

    def test_upload_chunk_rejects_missing_or_malformed_chunk_data(self):
        upload_id, _, _ = self._create_upload_state(
            size=1, received=0, file_bytes=b""
        )
        missing = self.client.post(
            reverse("backup_upload_chunk"),
            {"upload_id": upload_id, "index": "0"},
        )
        self.assertEqual(missing.status_code, 400)

        malformed_index = self.client.post(
            reverse("backup_upload_chunk"),
            {
                "upload_id": upload_id,
                "index": "invalid",
                "chunk": SimpleUploadedFile("chunk.bin", b"x"),
            },
        )
        self.assertEqual(malformed_index.status_code, 400)

    def test_upload_chunk_rejects_wrong_size_and_recovers_from_write_error(self):
        upload_id, _, upload_path = self._create_upload_state(
            size=2, received=0, file_bytes=b""
        )
        wrong_size = self.client.post(
            reverse("backup_upload_chunk"),
            {
                "upload_id": upload_id,
                "index": "0",
                "chunk": SimpleUploadedFile("chunk.bin", b"x"),
            },
        )
        self.assertEqual(wrong_size.status_code, 400)

        self.client.post(reverse("backup_upload_abort"), {"upload_id": upload_id})
        upload_id, _, upload_path = self._create_upload_state(
            size=1, received=0, file_bytes=b""
        )
        original_open = Path.open

        def fail_append(path, mode="r", *args, **kwargs):
            if path == upload_path and mode == "ab":
                raise OSError("simulated write error")
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", new=fail_append):
            failed = self.client.post(
                reverse("backup_upload_chunk"),
                {
                    "upload_id": upload_id,
                    "index": "0",
                    "chunk": SimpleUploadedFile("chunk.bin", b"x"),
                },
            )

        self.assertEqual(failed.status_code, 500)
        self.assertEqual(upload_path.read_bytes(), b"")

    def test_upload_verify_requires_password_and_existing_complete_file(self):
        upload_id, _, _ = self._create_upload_state()
        short_password = self.client.post(
            reverse("backup_upload_verify"),
            {"upload_id": upload_id, "password": "short"},
        )
        self.assertEqual(short_password.status_code, 400)

        missing_id, _, _ = self._create_upload_state(create_file=False)
        missing_file = self.client.post(
            reverse("backup_upload_verify"),
            {"upload_id": missing_id, "password": "valid-password-2026"},
        )
        self.assertEqual(missing_file.status_code, 400)

    def test_upload_verify_maps_decryption_errors_and_marks_valid_upload(self):
        failed_id, _, _ = self._create_upload_state()
        with patch(
            "listings.backup_views.decrypt_file",
            side_effect=BackupError("invalid encrypted file"),
        ):
            failed = self.client.post(
                reverse("backup_upload_verify"),
                {"upload_id": failed_id, "password": "valid-password-2026"},
            )
        self.assertEqual(failed.status_code, 400)

        io_error_id, _, _ = self._create_upload_state()
        with patch(
            "listings.backup_views.decrypt_file",
            side_effect=OSError("simulated read error"),
        ):
            io_error = self.client.post(
                reverse("backup_upload_verify"),
                {"upload_id": io_error_id, "password": "valid-password-2026"},
            )
        self.assertEqual(io_error.status_code, 500)

        valid_id, _, _ = self._create_upload_state()
        summary = {"database_size": 1, "media_file_count": 0}
        with (
            patch("listings.backup_views.decrypt_file"),
            patch(
                "listings.backup_views.extract_and_validate_backup",
                return_value=summary,
            ),
        ):
            valid = self.client.post(
                reverse("backup_upload_verify"),
                {"upload_id": valid_id, "password": "valid-password-2026"},
            )

        self.assertEqual(valid.status_code, 200)
        self.assertTrue(valid.json()["ok"])
        self.assertEqual(self.client.session[SESSION_KEY]["status"], "verified")

    def test_restore_apply_maps_errors_and_flushes_session_after_success(self):
        failed_id, _, _ = self._create_upload_state(status="verified")
        with patch(
            "listings.backup_views.apply_restore",
            side_effect=BackupError("simulated restore error"),
        ):
            failed = self.client.post(
                reverse("backup_restore_apply"), {"upload_id": failed_id}
            )
        self.assertEqual(failed.status_code, 500)

        io_error_id, _, _ = self._create_upload_state(status="verified")
        with patch(
            "listings.backup_views.apply_restore",
            side_effect=OSError("simulated filesystem error"),
        ):
            io_error = self.client.post(
                reverse("backup_restore_apply"), {"upload_id": io_error_id}
            )
        self.assertEqual(io_error.status_code, 500)

        valid_id, workspace, _ = self._create_upload_state(status="verified")
        with patch("listings.backup_views.apply_restore"):
            valid = self.client.post(
                reverse("backup_restore_apply"), {"upload_id": valid_id}
            )

        self.assertEqual(valid.status_code, 200)
        self.assertTrue(valid.json()["ok"])
        self.assertFalse(workspace.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_abort_with_wrong_id_is_safe_and_correct_id_cleans_upload(self):
        upload_id, workspace, _ = self._create_upload_state()

        wrong = self.client.post(
            reverse("backup_upload_abort"), {"upload_id": uuid.uuid4().hex}
        )
        self.assertEqual(wrong.status_code, 200)
        self.assertTrue(workspace.exists())
        self.assertIn(SESSION_KEY, self.client.session)

        correct = self.client.post(
            reverse("backup_upload_abort"), {"upload_id": upload_id}
        )
        self.assertEqual(correct.status_code, 200)
        self.assertFalse(workspace.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)
