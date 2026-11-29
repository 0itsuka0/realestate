import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Copy the legacy project-root SQLite database and media directory "
        "into the configured persistent storage directory without deleting sources."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report the planned copy operations without changing any files.",
        )

    def handle(self, *args, dry_run=False, **options):
        base_dir = Path(settings.BASE_DIR)
        database_config = settings.DATABASES["default"]

        if database_config["ENGINE"] != "django.db.backends.sqlite3":
            raise CommandError(
                "This command only supports the project's SQLite database configuration."
            )

        database_name = database_config["NAME"]
        if str(database_name) == ":memory:" or str(database_name).startswith("file:"):
            raise CommandError("The configured SQLite database must use a filesystem path.")

        target_database = Path(database_name)
        if not target_database.is_absolute():
            target_database = base_dir / target_database
        target_database = target_database.resolve()

        legacy_database = (base_dir / "db.sqlite3").resolve()
        legacy_media = (base_dir / "media").resolve()
        target_media = Path(settings.MEDIA_ROOT).resolve()

        has_legacy_database = (
            legacy_database.is_file() and legacy_database != target_database
        )
        has_legacy_media = (
            legacy_media.is_dir()
            and legacy_media != target_media
            and any(legacy_media.iterdir())
        )

        target_media_has_content = (
            target_media.exists()
            and (
                not target_media.is_dir()
                or any(target_media.iterdir())
            )
        )

        # Preflight every destination before writing anything.
        if has_legacy_database and target_database.exists():
            raise CommandError(
                f"Destination database already exists: {target_database}. "
                "Nothing was copied or overwritten."
            )
        if has_legacy_media and target_media_has_content:
            raise CommandError(
                f"Destination media directory is not empty: {target_media}. "
                "Nothing was copied or overwritten."
            )

        if not has_legacy_database and not has_legacy_media:
            self.stdout.write(
                self.style.SUCCESS("No legacy database or media files were found. Nothing to do.")
            )
            return

        if dry_run:
            if has_legacy_database:
                self.stdout.write(f"Would copy SQLite database to: {target_database}")
            if has_legacy_media:
                self.stdout.write(f"Would copy media directory to: {target_media}")
            self.stdout.write("Dry run complete; no files were changed.")
            return

        target_database.parent.mkdir(parents=True, exist_ok=True)
        database_created = False

        try:
            if has_legacy_database:
                self._copy_database(legacy_database, target_database)
                database_created = True
                self.stdout.write(f"Copied SQLite database to: {target_database}")

            if has_legacy_media:
                self._copy_media(legacy_media, target_media)
                self.stdout.write(f"Copied media directory to: {target_media}")

        except Exception as exc:
            # If media copying fails after the database copy, roll back only
            # the new database file created by this invocation. Source files
            # remain untouched.
            if database_created:
                target_database.unlink(missing_ok=True)
                for suffix in ("-journal", "-wal", "-shm"):
                    Path(f"{target_database}{suffix}").unlink(missing_ok=True)
            raise CommandError(
                f"Persistent data copy failed: {exc}. Legacy source files were retained."
            ) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "Persistent data copy completed. Original database and media files were kept."
            )
        )

    @staticmethod
    def _copy_database(source: Path, destination: Path):
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".migration-tmp",
            dir=destination.parent,
        )
        os.close(descriptor)
        temporary_database = Path(temporary_name)

        try:
            source_connection = sqlite3.connect(str(source), timeout=30)
            target_connection = sqlite3.connect(str(temporary_database), timeout=30)
            try:
                source_connection.backup(target_connection)
                integrity_result = target_connection.execute(
                    "PRAGMA integrity_check"
                ).fetchone()
                if not integrity_result or integrity_result[0] != "ok":
                    raise sqlite3.DatabaseError(
                        f"SQLite integrity check failed: {integrity_result!r}"
                    )
            finally:
                target_connection.close()
                source_connection.close()

            # The temporary file is in the destination directory, so replace
            # is an atomic same-filesystem rename.
            os.replace(temporary_database, destination)
        finally:
            temporary_database.unlink(missing_ok=True)

    @staticmethod
    def _copy_media(source: Path, destination: Path):
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_media = Path(
            tempfile.mkdtemp(
                prefix=f".{destination.name}.",
                suffix=".migration-tmp",
                dir=destination.parent,
            )
        )

        try:
            shutil.copytree(source, temporary_media, dirs_exist_ok=True)

            # Settings create an empty MEDIA_ROOT at startup. Replace only
            # that empty directory; non-empty destinations were rejected
            # during preflight.
            if destination.exists():
                destination.rmdir()
            os.replace(temporary_media, destination)
        finally:
            if temporary_media.exists():
                shutil.rmtree(temporary_media)
