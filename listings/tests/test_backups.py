import io
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from listings.backup_service import (
    BackupError,
    build_arvan_inventory_text,
    create_backup_download_package,
    create_encrypted_backup,
    decrypt_file,
    extract_and_validate_backup,
    workspace_for,
)


class BackupArchiveTests(SimpleTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.database_dir = self.root / "persistent" / "database"
        self.media_dir = self.root / "persistent" / "media"
        self.database_dir.mkdir(parents=True)
        self.media_dir.mkdir(parents=True)
        self.database_path = self.database_dir / "db.sqlite3"
        connection = sqlite3.connect(self.database_path)
        try:
            connection.execute("CREATE TABLE django_migrations (id INTEGER PRIMARY KEY)")
            connection.execute("CREATE TABLE auth_user (id INTEGER PRIMARY KEY)")
            connection.execute("INSERT INTO django_migrations (id) VALUES (1)")
            connection.commit()
        finally:
            connection.close()
        (self.media_dir / "sample.txt").write_text(
            "local-media-backup-check", encoding="utf-8"
        )
        self.override = override_settings(
            PERSISTENT_ROOT=self.root / "persistent",
            MEDIA_ROOT=self.media_dir,
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": self.database_path,
                }
            },
        )
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        self.temporary.cleanup()

    def test_backup_is_encrypted_and_restores_database_and_local_media_to_staging(self):
        password = "safe-backup-password-2026"
        encrypted_path, workspace, summary = create_encrypted_backup(password)
        try:
            self.assertTrue(encrypted_path.read_bytes().startswith(b"REALBK1\n"))
            self.assertEqual(summary["media_file_count"], 1)
            self.assertTrue((workspace / "arvan-object-inventory.txt").is_file())
            decrypted = workspace / "restored.zip"
            decrypt_file(encrypted_path, decrypted, password)
            extracted = workspace / "verified"
            report = extract_and_validate_backup(decrypted, extracted)
            self.assertEqual(report["media_file_count"], 1)
            self.assertEqual(
                (extracted / "media" / "sample.txt").read_text(encoding="utf-8"),
                "local-media-backup-check",
            )
            self.assertTrue((extracted / "database" / "db.sqlite3").is_file())
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_wrong_password_is_rejected(self):
        encrypted_path, workspace, _summary = create_encrypted_backup(
            "correct-password-2026"
        )
        try:
            with self.assertRaises(BackupError):
                decrypt_file(
                    encrypted_path,
                    workspace / "wrong-password.zip",
                    "incorrect-password-2026",
                )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_non_project_database_is_rejected(self):
        other = self.root / "not-the-project.sqlite3"
        connection = sqlite3.connect(other)
        connection.execute("CREATE TABLE arbitrary (id INTEGER)")
        connection.close()
        with self.assertRaises(BackupError):
            from listings.backup_service import _check_sqlite

            _check_sqlite(other)



    def test_arvan_inventory_uses_file_keys_from_database_snapshot_without_s3_calls(self):
        from listings.models import PropertyImage

        table = PropertyImage._meta.db_table
        file_fields = [
            field
            for field in PropertyImage._meta.concrete_fields
            if field.get_internal_type() in {"FileField", "ImageField"}
        ]
        property_field = PropertyImage._meta.get_field("property")
        columns = [PropertyImage._meta.pk.column, property_field.column]
        columns.extend(field.column for field in file_fields)
        definitions = []
        for column in columns:
            definition = f'"{column}" '
            definition += (
                "INTEGER PRIMARY KEY"
                if column == PropertyImage._meta.pk.column
                else "TEXT"
            )
            definitions.append(definition)

        snapshot = self.root / "inventory-snapshot.sqlite3"
        connection = sqlite3.connect(snapshot)
        try:
            connection.execute(
                f'CREATE TABLE "{table}" ({", ".join(definitions)})'
            )
            values = [71, "42"]
            expected_keys = {}
            for field in file_fields:
                key = f"properties/test/{field.name}-71.webp"
                values.append(key)
                expected_keys[field.name] = key
            placeholders = ", ".join("?" for _ in columns)
            quoted_columns = ", ".join(f'"{column}"' for column in columns)
            connection.execute(
                f'INSERT INTO "{table}" ({quoted_columns}) VALUES ({placeholders})',
                values,
            )
            connection.commit()
        finally:
            connection.close()

        with override_settings(
            MEDIA_STORAGE_BACKEND="s3",
            AWS_STORAGE_BUCKET_NAME="realestate-test-bucket",
        ):
            inventory, reference_count, unique_count = build_arvan_inventory_text(snapshot)

        self.assertEqual(reference_count, len(file_fields))
        self.assertEqual(unique_count, len(expected_keys))
        self.assertIn("realestate-test-bucket", inventory)
        self.assertIn("وجود فیزیکی هر کلید در Bucket", inventory)
        for key in expected_keys.values():
            self.assertIn(key, inventory)

    def test_arvan_inventory_handles_file_fields_without_property_relation(self):
        from listings.models import SiteSettings

        file_fields = [
            field
            for field in SiteSettings._meta.concrete_fields
            if field.get_internal_type() in {"FileField", "ImageField"}
        ]
        columns = [SiteSettings._meta.pk.column]
        columns.extend(field.column for field in file_fields)
        definitions = []
        for column in columns:
            definition = f'"{column}" '
            definition += (
                "INTEGER PRIMARY KEY"
                if column == SiteSettings._meta.pk.column
                else "TEXT"
            )
            definitions.append(definition)

        snapshot = self.root / "site-settings-inventory-snapshot.sqlite3"
        connection = sqlite3.connect(snapshot)
        expected_keys = {}
        try:
            connection.execute(
                f'CREATE TABLE "{SiteSettings._meta.db_table}" ({", ".join(definitions)})'
            )
            values = [1]
            for field in file_fields:
                key = f"site/test/{field.name}-1.webp"
                values.append(key)
                expected_keys[field.name] = key
            placeholders = ", ".join("?" for _ in columns)
            quoted_columns = ", ".join(f'"{column}"' for column in columns)
            connection.execute(
                f'INSERT INTO "{SiteSettings._meta.db_table}" ({quoted_columns}) '
                f'VALUES ({placeholders})',
                values,
            )
            connection.commit()
        finally:
            connection.close()

        with override_settings(
            MEDIA_STORAGE_BACKEND="s3",
            AWS_STORAGE_BUCKET_NAME="realestate-test-bucket",
        ):
            inventory, reference_count, unique_count = build_arvan_inventory_text(snapshot)

        self.assertEqual(reference_count, len(file_fields))
        self.assertEqual(unique_count, len(expected_keys))
        self.assertIn('"model": "listings.SiteSettings"', inventory)
        self.assertIn('"property_id": null', inventory)
        for key in expected_keys.values():
            self.assertIn(key, inventory)

    def test_download_package_keeps_inventory_as_a_sibling_of_encrypted_backup(self):
        encrypted_path, workspace, _summary = create_encrypted_backup(
            "download-package-password-2026"
        )
        try:
            inventory_path = workspace / "arvan-object-inventory.txt"
            package_path = workspace / "download-package.zip"
            create_backup_download_package(
                encrypted_path,
                inventory_path,
                package_path,
                "realestate-backup-test.rebackup",
                "realestate-backup-test-arvan-files.txt",
            )
            with zipfile.ZipFile(package_path, "r") as package:
                self.assertEqual(
                    package.namelist(),
                    [
                        "realestate-backup-test.rebackup",
                        "realestate-backup-test-arvan-files.txt",
                    ],
                )
                encrypted_copy = workspace / "package-copy.rebackup"
                encrypted_copy.write_bytes(
                    package.read("realestate-backup-test.rebackup")
                )
            decrypted = workspace / "package-backup.zip"
            decrypt_file(encrypted_copy, decrypted, "download-package-password-2026")
            with zipfile.ZipFile(decrypted, "r") as backup_archive:
                self.assertNotIn("arvan-object-inventory.txt", backup_archive.namelist())
        finally:
            shutil.rmtree(workspace, ignore_errors=True)


    def test_backup_rejects_database_and_media_above_uncompressed_limit(self):
        with override_settings(BACKUP_MAX_UNCOMPRESSED_BYTES=1024):
            with self.assertRaises(BackupError):
                create_encrypted_backup("uncompressed-limit-test-2026")

    def test_backup_rejects_compressed_output_above_upload_limit(self):
        import os

        (self.media_dir / "random-large.bin").write_bytes(os.urandom(4096))
        with override_settings(BACKUP_MAX_UPLOAD_BYTES=1024):
            with self.assertRaises(BackupError):
                create_encrypted_backup("compressed-limit-test-2026")

    def test_restore_counts_manifest_bytes_in_uncompressed_limit(self):
        from listings.backup_service import _validate_manifest

        manifest = {
            "format": "realestate-local-backup",
            "version": 1,
            "database": {
                "path": "database/db.sqlite3",
                "size": 500,
                "sha256": "0" * 64,
            },
            "media": {"file_count": 0, "total_bytes": 0, "files": []},
        }
        database_info = zipfile.ZipInfo("database/db.sqlite3")
        database_info.file_size = 500
        database_info.compress_size = 500
        database_info.compress_type = zipfile.ZIP_STORED
        manifest_info = zipfile.ZipInfo("manifest.json")
        manifest_info.file_size = 600
        manifest_info.compress_size = 600
        manifest_info.compress_type = zipfile.ZIP_STORED

        with override_settings(BACKUP_MAX_UNCOMPRESSED_BYTES=1024):
            with self.assertRaises(BackupError):
                _validate_manifest(manifest, [database_info, manifest_info])

    def _create_verified_restore_source(self, password):
        encrypted_path, workspace, _summary = create_encrypted_backup(password)
        decrypted = workspace / "backup.zip"
        decrypt_file(encrypted_path, decrypted, password)
        verified = workspace / "verified"
        extract_and_validate_backup(decrypted, verified)
        decrypted.unlink(missing_ok=True)
        encrypted_path.unlink(missing_ok=True)
        return workspace, verified

    def test_apply_restore_replaces_database_and_media(self):
        from listings.backup_service import apply_restore

        workspace, verified = self._create_verified_restore_source(
            "restore-test-password-2026"
        )
        try:
            connection = sqlite3.connect(self.database_path)
            try:
                connection.execute("CREATE TABLE current_only (id INTEGER PRIMARY KEY)")
                connection.execute("INSERT INTO current_only (id) VALUES (1)")
                connection.commit()
            finally:
                connection.close()
            (self.media_dir / "sample.txt").write_text(
                "changed-after-backup", encoding="utf-8"
            )
            (self.media_dir / "current-only.txt").write_text(
                "must-be-removed", encoding="utf-8"
            )

            with patch("listings.backup_service._migrate_staged_database"):
                apply_restore(verified)

            self.assertEqual(
                (self.media_dir / "sample.txt").read_text(encoding="utf-8"),
                "local-media-backup-check",
            )
            self.assertFalse((self.media_dir / "current-only.txt").exists())
            connection = sqlite3.connect(self.database_path)
            try:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            finally:
                connection.close()
            self.assertNotIn("current_only", tables)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_failed_restore_swap_rolls_back_previous_database_and_media(self):
        import os
        from unittest.mock import patch

        from listings.backup_service import apply_restore

        workspace, verified = self._create_verified_restore_source(
            "rollback-test-password-2026"
        )
        try:
            connection = sqlite3.connect(self.database_path)
            try:
                connection.execute("CREATE TABLE current_only (id INTEGER PRIMARY KEY)")
                connection.execute("INSERT INTO current_only (id) VALUES (7)")
                connection.commit()
            finally:
                connection.close()
            (self.media_dir / "sample.txt").write_text(
                "current-state-before-restore", encoding="utf-8"
            )

            real_replace = os.replace

            def fail_new_media_install(source, destination):
                source_path = Path(source)
                destination_path = Path(destination)
                if (
                    source_path.name == "media"
                    and ".realestate-restore-stage-" in str(source_path)
                    and destination_path == self.media_dir
                ):
                    raise OSError("simulated media directory swap failure")
                return real_replace(source, destination)

            with patch(
                "listings.backup_service.os.replace",
                side_effect=fail_new_media_install,
            ):
                with self.assertRaises(BackupError):
                    with patch("listings.backup_service._migrate_staged_database"):
                        apply_restore(verified)

            self.assertEqual(
                (self.media_dir / "sample.txt").read_text(encoding="utf-8"),
                "current-state-before-restore",
            )
            connection = sqlite3.connect(self.database_path)
            try:
                row = connection.execute("SELECT id FROM current_only").fetchone()
            finally:
                connection.close()
            self.assertEqual(row[0], 7)
            self.assertFalse(
                (self.root / "persistent" / ".realestate-restore-journal.json").exists()
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)


class BackupAdminAccessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="backupowner",
            email="backupowner@example.com",
            password="Backup-Owner-Password-2026!",
        )
        self.manager = User.objects.create_user(
            username="backupmanager",
            password="Backup-Manager-Password-2026!",
            is_staff=True,
        )


    def _start_upload(self, client, size=1, filename="manual-backup.rebackup"):
        response = client.post(
            reverse("backup_upload_start"),
            {"filename": filename, "size": str(size)},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["upload_id"]

    def test_owner_downloads_package_with_separate_inventory_file(self):
        client = Client()
        client.force_login(self.owner)
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            encrypted_path = workspace / "backup.rebackup"
            inventory_path = workspace / "arvan-object-inventory.txt"
            encrypted_path.write_bytes(b"encrypted-backup-placeholder")
            inventory_path.write_text("object_key\tproperties/images/example.webp\n", encoding="utf-8")
            summary = {
                "database_size": 123,
                "arvan_inventory_references": 2,
            }
            with patch(
                "listings.backup_views.create_encrypted_backup",
                return_value=(encrypted_path, workspace, summary),
            ):
                response = client.post(
                    reverse("backup_download"),
                    {
                        "password": "download-test-password-2026",
                        "password_confirm": "download-test-password-2026",
                        "download_id": "c1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19",
                    },
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(
                response.cookies["backup_download_result"].value.startswith(
                    "c1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19|success|"
                )
            )
            self.assertEqual(response["Content-Type"], "application/zip")
            self.assertEqual(response["X-Backup-Arvan-Object-References"], "2")
            payload = b"".join(response.streaming_content)
            response.close()

            with zipfile.ZipFile(io.BytesIO(payload), "r") as package:
                names = package.namelist()
                self.assertEqual(len(names), 2)
                backup_name = next(name for name in names if name.endswith(".rebackup"))
                inventory_name = next(name for name in names if name.endswith(".txt"))
                self.assertEqual(package.read(backup_name), b"encrypted-backup-placeholder")
                self.assertIn("properties/images/example.webp", package.read(inventory_name).decode("utf-8"))

    def test_backup_download_rejects_mismatched_password_confirmation(self):
        client = Client()
        client.force_login(self.owner)
        response = client.post(
            reverse("backup_download"),
            {
                "password": "download-test-password-2026",
                "password_confirm": "different-password-2026",
                "download_id": "c1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(
            response.cookies["backup_download_result"].value.startswith(
                "c1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19|error|"
            )
        )

    def test_backup_download_reports_unexpected_creation_error(self):
        client = Client()
        client.force_login(self.owner)
        with patch(
            "listings.backup_views.create_encrypted_backup",
            side_effect=RuntimeError("private internal details"),
        ):
            response = client.post(
                reverse("backup_download"),
                {
                    "password": "download-test-password-2026",
                    "password_confirm": "download-test-password-2026",
                    "download_id": "a1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19",
                },
            )
        self.assertEqual(response.status_code, 500)
        self.assertTrue(
            response.cookies["backup_download_result"].value.startswith(
                "a1b65c2d-ffbe-4d3e-83c0-22f0e9f1fb19|error|"
            )
        )
        self.assertNotContains(response, "private internal details", status_code=500)

    def test_upload_start_rejects_invalid_extension_and_oversized_file(self):
        client = Client()
        client.force_login(self.owner)
        invalid = client.post(
            reverse("backup_upload_start"),
            {"filename": "backup.zip", "size": "1"},
        )
        self.assertEqual(invalid.status_code, 400)

        with override_settings(BACKUP_MAX_UPLOAD_BYTES=1024):
            oversized = client.post(
                reverse("backup_upload_start"),
                {"filename": "backup.rebackup", "size": "1025"},
            )
        self.assertEqual(oversized.status_code, 400)

    def test_non_owner_cannot_start_backup_upload(self):
        client = Client()
        client.force_login(self.manager)
        response = client.post(
            reverse("backup_upload_start"),
            {"filename": "backup.rebackup", "size": "1"},
        )
        self.assertEqual(response.status_code, 403)

    def test_upload_chunk_requires_ordered_complete_chunk_and_abort_cleans_workspace(self):
        client = Client()
        client.force_login(self.owner)
        upload_id = self._start_upload(client, size=1)

        out_of_order = client.post(
            reverse("backup_upload_chunk"),
            {
                "upload_id": upload_id,
                "index": "1",
                "chunk": SimpleUploadedFile("chunk.bin", b"x"),
            },
        )
        self.assertEqual(out_of_order.status_code, 409)

        accepted = client.post(
            reverse("backup_upload_chunk"),
            {
                "upload_id": upload_id,
                "index": "0",
                "chunk": SimpleUploadedFile("chunk.bin", b"x"),
            },
        )
        self.assertEqual(accepted.status_code, 200)
        upload_path = workspace_for(upload_id) / "upload.rebackup.part"
        self.assertEqual(upload_path.read_bytes(), b"x")

        aborted = client.post(
            reverse("backup_upload_abort"), {"upload_id": upload_id}
        )
        self.assertEqual(aborted.status_code, 200)
        self.assertFalse(upload_path.parent.exists())

    def test_upload_verify_rejects_incomplete_or_invalid_backup(self):
        client = Client()
        client.force_login(self.owner)
        incomplete_id = self._start_upload(client, size=1)
        incomplete = client.post(
            reverse("backup_upload_verify"),
            {"upload_id": incomplete_id, "password": "valid-password-2026"},
        )
        self.assertEqual(incomplete.status_code, 400)
        client.post(reverse("backup_upload_abort"), {"upload_id": incomplete_id})

        invalid_id = self._start_upload(client, size=1)
        client.post(
            reverse("backup_upload_chunk"),
            {
                "upload_id": invalid_id,
                "index": "0",
                "chunk": SimpleUploadedFile("chunk.bin", b"x"),
            },
        )
        invalid = client.post(
            reverse("backup_upload_verify"),
            {"upload_id": invalid_id, "password": "valid-password-2026"},
        )
        self.assertEqual(invalid.status_code, 400)
        client.post(reverse("backup_upload_abort"), {"upload_id": invalid_id})

    def test_restore_apply_requires_verified_upload(self):
        client = Client()
        client.force_login(self.owner)
        upload_id = self._start_upload(client, size=1)
        response = client.post(
            reverse("backup_restore_apply"), {"upload_id": upload_id}
        )
        self.assertEqual(response.status_code, 409)
        client.post(reverse("backup_upload_abort"), {"upload_id": upload_id})

    def test_owner_can_open_backup_center(self):
        client = Client()
        client.force_login(self.owner)
        response = client.get(reverse("backup_center"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تهیه نسخه پشتیبان")
        self.assertContains(response, "بازیابی نسخه پشتیبان")
        self.assertContains(response, 'id="backup-operation-notifications"', html=False)
        self.assertContains(response, 'name="backup-download-frame"', html=False)
        self.assertContains(response, 'name="download_id"', html=False)

    def test_restore_apply_success_reports_completion_and_flushes_session(self):
        import time

        from listings.backup_views import SESSION_KEY

        client = Client()
        client.force_login(self.owner)
        upload_id = self._start_upload(client, size=1)
        session = client.session
        session[SESSION_KEY] = {
            "id": upload_id,
            "created_at": time.time(),
            "status": "verified",
            "size": 1,
            "received": 1,
            "next_index": 1,
            "filename": "verified.rebackup",
        }
        session.save()

        with patch("listings.backup_views.apply_restore") as apply_restore_mock:
            response = client.post(
                reverse("backup_restore_apply"),
                {"upload_id": upload_id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertIn("با موفقیت انجام شد", response.json()["message"])
        self.assertEqual(response.json()["login_url"], "/admin/login/")
        apply_restore_mock.assert_called_once()
        self.assertNotIn(SESSION_KEY, client.session)

    def test_regular_staff_manager_cannot_open_backup_center(self):
        client = Client()
        client.force_login(self.manager)
        response = client.get(reverse("backup_center"))
        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_cannot_open_backup_center(self):
        response = Client().get(reverse("backup_center"))
        self.assertEqual(response.status_code, 302)
