import shutil
import sqlite3
import tempfile
import uuid
from pathlib import Path

from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, override_settings

from listings.backup_service import BackupError, _migrate_staged_database, apply_restore


class BackupMigrationCompatibilityTests(SimpleTestCase):
    databases = "__all__"

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        connections.close_all()
        self.temporary.cleanup()

    def _register_database_alias(self, database_path):
        alias = f"_backup_migration_test_{uuid.uuid4().hex}"
        config = connections.databases["default"].copy()
        config["NAME"] = str(database_path)
        connections.databases[alias] = config
        return alias

    def _remove_database_alias(self, alias):
        try:
            connections[alias].close()
        except Exception:
            pass
        try:
            delattr(connections._connections, alias)
        except AttributeError:
            pass
        connections.databases.pop(alias, None)

    def _create_legacy_database(self, database_path, target_migration, property_values=None):
        database_path.parent.mkdir(parents=True, exist_ok=True)
        alias = self._register_database_alias(database_path)
        try:
            connection = connections[alias]
            executor = MigrationExecutor(connection)
            targets = [("listings", target_migration)]
            executor.migrate(targets)

            historical_apps = executor.loader.project_state(targets).apps
            HistoricalProperty = historical_apps.get_model("listings", "Property")
            values = {
                "title": "ملک ثبت‌شده در نسخه قدیمی",
                "property_type": "apartment",
            }
            values.update(property_values or {})
            legacy_property = HistoricalProperty.objects.using(alias).create(**values)
            return legacy_property.pk
        finally:
            self._remove_database_alias(alias)

    @staticmethod
    def _create_live_database(database_path):
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database_path)
        try:
            connection.execute(
                "CREATE TABLE django_migrations ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "app varchar(255) NOT NULL, "
                "name varchar(255) NOT NULL, "
                "applied datetime NOT NULL)"
            )
            connection.execute("CREATE TABLE auth_user (id INTEGER PRIMARY KEY)")
            connection.execute("CREATE TABLE live_marker (value TEXT NOT NULL)")
            connection.execute(
                "INSERT INTO live_marker (value) VALUES ('keep-current-state')"
            )
            connection.commit()
        finally:
            connection.close()

    def _prepare_verified_directory(self, database_path, media_text="backup-media"):
        verified = self.root / "verified"
        (verified / "database").mkdir(parents=True)
        (verified / "media").mkdir()
        shutil.copy2(database_path, verified / "database" / "db.sqlite3")
        (verified / "media" / "backup.txt").write_text(media_text, encoding="utf-8")
        return verified

    def test_restore_upgrades_a_pre_presale_and_pre_ground_floor_backup(self):
        legacy_database = self.root / "legacy" / "db.sqlite3"
        property_id = self._create_legacy_database(
            legacy_database,
            "0015_add_choice_integrity_constraints",
        )
        verified = self._prepare_verified_directory(legacy_database)

        persistent_root = self.root / "persistent"
        live_database = persistent_root / "database" / "db.sqlite3"
        media_root = persistent_root / "media"
        self._create_live_database(live_database)
        media_root.mkdir(parents=True)
        (media_root / "live.txt").write_text("current-live-media", encoding="utf-8")

        with override_settings(
            PERSISTENT_ROOT=persistent_root,
            MEDIA_ROOT=media_root,
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": str(live_database),
                }
            },
        ):
            apply_restore(verified)

            from listings.models import Property

            restored_property = Property.objects.using("default").get(pk=property_id)
            self.assertEqual(restored_property.title, "ملک ثبت‌شده در نسخه قدیمی")
            self.assertEqual(restored_property.deal_type, "sale")
            self.assertFalse(restored_property.is_ground_floor)

            # The upgraded database must support both newly deployed features.
            presale_property = Property.objects.using("default").create(
                title="ملک پیش‌فروش پس از بازیابی",
                deal_type="pre_sale",
                property_type="apartment",
            )
            self.assertEqual(presale_property.deal_type, "pre_sale")
            restored_property.is_ground_floor = True
            restored_property.save(update_fields=["is_ground_floor"])
            restored_property.refresh_from_db(using="default")
            self.assertTrue(restored_property.is_ground_floor)

        connection = sqlite3.connect(live_database)
        try:
            applied = {
                name
                for app, name in connection.execute(
                    "SELECT app, name FROM django_migrations WHERE app = 'listings'"
                )
            }
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info('listings_property')")
            }
        finally:
            connection.close()

        self.assertIn("0016_add_presale_deal_type", applied)
        self.assertIn("0017_add_ground_floor_feature", applied)
        self.assertIn("is_ground_floor", columns)
        self.assertTrue((media_root / "backup.txt").is_file())
        self.assertFalse((media_root / "live.txt").exists())

    def test_failed_migration_does_not_replace_live_database_or_media(self):
        legacy_database = self.root / "invalid-legacy" / "db.sqlite3"
        self._create_legacy_database(
            legacy_database,
            "0013_add_upload_and_input_validators",
            property_values={"price": -123},
        )
        verified = self._prepare_verified_directory(legacy_database)

        persistent_root = self.root / "persistent-failure"
        live_database = persistent_root / "database" / "db.sqlite3"
        media_root = persistent_root / "media"
        self._create_live_database(live_database)
        media_root.mkdir(parents=True)
        (media_root / "live.txt").write_text("must-remain", encoding="utf-8")
        original_database_bytes = live_database.read_bytes()

        with override_settings(
            PERSISTENT_ROOT=persistent_root,
            MEDIA_ROOT=media_root,
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": str(live_database),
                }
            },
        ):
            with self.assertRaises(BackupError):
                apply_restore(verified)

        self.assertEqual(live_database.read_bytes(), original_database_bytes)
        self.assertEqual(
            (media_root / "live.txt").read_text(encoding="utf-8"),
            "must-remain",
        )
        self.assertFalse((persistent_root / ".realestate-restore-journal.json").exists())
        self.assertFalse(
            any(p.name.startswith(".realestate-restore-stage-") for p in persistent_root.iterdir())
        )
        self.assertFalse(
            any(p.name.startswith(".realestate-restore-rollback-") for p in persistent_root.iterdir())
        )

    def test_backup_from_unknown_future_migration_is_rejected(self):
        future_database = self.root / "future" / "db.sqlite3"
        future_database.parent.mkdir(parents=True)
        connection = sqlite3.connect(future_database)
        try:
            connection.execute(
                "CREATE TABLE django_migrations ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "app varchar(255) NOT NULL, "
                "name varchar(255) NOT NULL, "
                "applied datetime NOT NULL)"
            )
            connection.execute(
                "INSERT INTO django_migrations (app, name, applied) "
                "VALUES ('listings', '9999_future_migration', CURRENT_TIMESTAMP)"
            )
            connection.commit()
        finally:
            connection.close()

        with self.assertRaisesRegex(BackupError, "نسخه‌ای جدیدتر"):
            _migrate_staged_database(future_database)

