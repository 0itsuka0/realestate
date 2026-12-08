import shutil
import sqlite3
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from listings.backup_service import (
    BackupError,
    create_encrypted_backup,
    decrypt_file,
    extract_and_validate_backup,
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

    def test_owner_can_open_backup_center(self):
        client = Client()
        client.force_login(self.owner)
        response = client.get(reverse("backup_center"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تهیه نسخه پشتیبان")
        self.assertContains(response, "بازیابی نسخه پشتیبان")

    def test_regular_staff_manager_cannot_open_backup_center(self):
        client = Client()
        client.force_login(self.manager)
        response = client.get(reverse("backup_center"))
        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_cannot_open_backup_center(self):
        response = Client().get(reverse("backup_center"))
        self.assertEqual(response.status_code, 302)
