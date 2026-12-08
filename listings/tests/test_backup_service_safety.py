import json
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from pathlib import Path
from unittest import TestCase

from django.test import override_settings

from listings.backup_service import (
    BackupError,
    FORMAT_NAME,
    FORMAT_VERSION,
    _safe_root_paths,
    _validate_manifest,
    _validate_member_name,
    apply_restore,
    recover_interrupted_restore,
    restore_file_lock,
)


def _zip_info(name, size=1, compressed_size=1):
    info = zipfile.ZipInfo(name)
    info.file_size = size
    info.compress_size = compressed_size
    info.compress_type = zipfile.ZIP_STORED
    return info


def _valid_manifest_fixture():
    media_record = {
        "path": "media/sample.bin",
        "size": 1,
        "sha256": "b" * 64,
    }
    manifest = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "database": {
            "path": "database/db.sqlite3",
            "size": 1,
            "sha256": "a" * 64,
        },
        "media": {
            "file_count": 1,
            "total_bytes": 1,
            "files": [media_record],
        },
    }
    infos = [
        _zip_info("database/db.sqlite3"),
        _zip_info("media/sample.bin"),
        _zip_info("manifest.json", size=128, compressed_size=128),
    ]
    return manifest, infos


def _create_project_database(path, marker):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE django_migrations (id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE auth_user (id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE restore_marker (value TEXT)")
        connection.execute("INSERT INTO restore_marker (value) VALUES (?)", (marker,))
        connection.commit()
    finally:
        connection.close()


def _read_project_marker(path):
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT value FROM restore_marker").fetchone()[0]
    finally:
        connection.close()


class BackupManifestSafetyTests(TestCase):
    def test_member_names_reject_traversal_absolute_paths_and_backslashes(self):
        for name in ("", "../escape", "media/../escape", "/absolute/path", "media\\escape"):
            with self.subTest(name=name), self.assertRaises(BackupError):
                _validate_member_name(name)

    def test_valid_manifest_and_archive_metadata_are_accepted(self):
        manifest, infos = _valid_manifest_fixture()

        result = _validate_manifest(manifest, infos)

        self.assertEqual(result["database"]["path"], "database/db.sqlite3")
        self.assertEqual(len(result["media_files"]), 1)
        self.assertEqual(result["media_total_bytes"], 1)

    def test_manifest_rejects_invalid_format_count_path_size_digest_and_totals(self):
        mutations = (
            lambda item: item.update(format="other-format"),
            lambda item: item["media"].update(file_count=2),
            lambda item: item["media"]["files"][0].update(path="media/../escape"),
            lambda item: item["media"]["files"][0].update(size=-1),
            lambda item: item["media"]["files"][0].update(sha256="not-a-digest"),
            lambda item: item["media"].update(total_bytes=99),
        )

        for mutate in mutations:
            with self.subTest(mutation=mutate):
                manifest, infos = _valid_manifest_fixture()
                mutate(manifest)
                with self.assertRaises(BackupError):
                    _validate_manifest(manifest, infos)

    def test_manifest_rejects_duplicate_file_records(self):
        manifest, infos = _valid_manifest_fixture()
        manifest["media"]["files"].append(dict(manifest["media"]["files"][0]))
        manifest["media"]["file_count"] = 2
        manifest["media"]["total_bytes"] = 2

        with self.assertRaises(BackupError):
            _validate_manifest(manifest, infos)

    def test_archive_rejects_symlinks_encrypted_entries_directories_and_duplicates(self):
        cases = ("symlink", "encrypted", "directory", "duplicate")

        for case in cases:
            with self.subTest(case=case):
                manifest, infos = _valid_manifest_fixture()
                media_info = next(info for info in infos if info.filename == "media/sample.bin")
                if case == "symlink":
                    media_info.external_attr = (stat.S_IFLNK | 0o777) << 16
                elif case == "encrypted":
                    media_info.flag_bits |= 0x1
                elif case == "directory":
                    infos.append(zipfile.ZipInfo("media/"))
                else:
                    infos.append(_zip_info("media/sample.bin"))

                with self.assertRaises(BackupError):
                    _validate_manifest(manifest, infos)

    def test_archive_rejects_extreme_compression_ratios_and_unsupported_methods(self):
        manifest, infos = _valid_manifest_fixture()
        media_record = manifest["media"]["files"][0]
        media_record["size"] = 2001
        manifest["media"]["total_bytes"] = 2001
        media_info = next(info for info in infos if info.filename == "media/sample.bin")
        media_info.file_size = 2001
        media_info.compress_size = 1

        with self.assertRaises(BackupError):
            _validate_manifest(manifest, infos)

        manifest, infos = _valid_manifest_fixture()
        media_info = next(info for info in infos if info.filename == "media/sample.bin")
        media_info.compress_type = zipfile.ZIP_BZIP2

        with self.assertRaises(BackupError):
            _validate_manifest(manifest, infos)

    def test_archive_member_sizes_must_match_manifest(self):
        manifest, infos = _valid_manifest_fixture()
        media_info = next(info for info in infos if info.filename == "media/sample.bin")
        media_info.file_size = 2

        with self.assertRaises(BackupError):
            _validate_manifest(manifest, infos)


class InterruptedRestoreRecoveryTests(TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "persistent"
        self.database_path = self.root / "database" / "db.sqlite3"
        self.media_path = self.root / "media"
        self.rollback = self.root / ".realestate-restore-rollback-test"
        self.stage = self.root / ".realestate-restore-stage-test"
        self.journal_path = self.root / ".realestate-restore-journal.json"
        self.root.mkdir(parents=True)
        self.rollback.mkdir()
        self.stage.mkdir()
        _create_project_database(self.database_path, "current-state")
        (self.media_path / "item.txt").parent.mkdir(parents=True)
        (self.media_path / "item.txt").write_text("current-media", encoding="utf-8")
        _create_project_database(self.rollback / "database.sqlite3", "previous-state")
        (self.rollback / "media").mkdir()
        (self.rollback / "media" / "item.txt").write_text(
            "previous-media", encoding="utf-8"
        )
        self.override = override_settings(
            PERSISTENT_ROOT=self.root,
            MEDIA_ROOT=self.media_path,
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

    def _write_journal(self, **overrides):
        journal = {
            "version": 1,
            "status": "in_progress",
            "rollback_dir": self.rollback.name,
            "stage_dir": self.stage.name,
            "old_media_exists": True,
        }
        journal.update(overrides)
        self.journal_path.write_text(json.dumps(journal), encoding="utf-8")

    def test_interrupted_restore_recovers_previous_database_and_media(self):
        self._write_journal()

        recover_interrupted_restore()

        self.assertEqual(_read_project_marker(self.database_path), "previous-state")
        self.assertEqual(
            (self.media_path / "item.txt").read_text(encoding="utf-8"),
            "previous-media",
        )
        self.assertFalse(self.journal_path.exists())
        self.assertFalse(self.rollback.exists())
        self.assertFalse(self.stage.exists())

    def test_interrupted_restore_without_previous_media_removes_new_media(self):
        shutil.rmtree(self.rollback / "media")
        self._write_journal(old_media_exists=False)

        recover_interrupted_restore()

        self.assertEqual(_read_project_marker(self.database_path), "previous-state")
        self.assertFalse(self.media_path.exists())
        self.assertFalse(self.journal_path.exists())

    def test_committed_restore_keeps_new_data_and_only_cleans_temporary_files(self):
        self._write_journal(status="committed")

        recover_interrupted_restore()

        self.assertEqual(_read_project_marker(self.database_path), "current-state")
        self.assertEqual(
            (self.media_path / "item.txt").read_text(encoding="utf-8"),
            "current-media",
        )
        self.assertFalse(self.journal_path.exists())
        self.assertFalse(self.rollback.exists())
        self.assertFalse(self.stage.exists())

    def test_recovery_rejects_untrusted_journal_paths_and_preserves_journal(self):
        self._write_journal(rollback_dir="../outside")

        with self.assertRaises(BackupError):
            recover_interrupted_restore()

        self.assertTrue(self.journal_path.exists())
        self.assertTrue(self.database_path.exists())

    def test_recovery_rejects_malformed_journal_and_preserves_it(self):
        self.journal_path.write_text("{invalid-json", encoding="utf-8")

        with self.assertRaises(BackupError):
            recover_interrupted_restore()

        self.assertTrue(self.journal_path.exists())

    def test_safe_root_rejects_database_outside_persistent_root(self):
        external_database = Path(self.temporary.name) / "outside.sqlite3"
        _create_project_database(external_database, "outside")

        with override_settings(
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": external_database,
                }
            }
        ):
            with self.assertRaises(BackupError):
                _safe_root_paths()

    def test_restore_refuses_to_start_while_recovery_journal_exists(self):
        verified = Path(self.temporary.name) / "verified"
        _create_project_database(verified / "database" / "db.sqlite3", "verified")
        (verified / "media").mkdir(parents=True)
        self.journal_path.write_text("{}", encoding="utf-8")

        with self.assertRaises(BackupError):
            apply_restore(verified)

        self.assertEqual(_read_project_marker(self.database_path), "current-state")

    def test_restore_file_lock_rejects_a_second_concurrent_lock(self):
        with restore_file_lock():
            with self.assertRaises(BackupError):
                with restore_file_lock():
                    pass
