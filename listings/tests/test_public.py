from io import StringIO
from pathlib import Path
import sqlite3
import tempfile

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse

from listings.context_processors import site_context
from listings.forms import TicketForm
from listings.models import ContactItem, ContactPage, SiteSettings, SocialLink, Ticket


class TicketFormTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_valid_ticket_is_saved(self):
        response = self.client.post(
            reverse("listings:contact"),
            {
                "name": "کاربر آزمایشی",
                "phone": "09120000000",
                "email": "test@example.com",
                "subject": "درخواست اطلاعات",
                "message": "لطفاً با من تماس بگیرید.",
                "website": "",
            },
        )
        self.assertRedirects(response, reverse("listings:contact"))
        self.assertEqual(Ticket.objects.count(), 1)

    def test_contact_confirmation_remains_visible_on_public_page(self):
        response = self.client.post(
            reverse("listings:contact"),
            {
                "name": "کاربر آزمایشی",
                "phone": "09120000000",
                "email": "test@example.com",
                "subject": "تأیید پیام عمومی",
                "message": "لطفاً با من تماس بگیرید.",
                "website": "",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تیکت شما با موفقیت ارسال شد.")

    def test_valid_ticket_submissions_are_rate_limited_per_client(self):
        payload = {
            "name": "کاربر آزمایشی",
            "phone": "09120000000",
            "email": "test@example.com",
            "subject": "درخواست اطلاعات",
            "message": "لطفاً با من تماس بگیرید.",
            "website": "",
        }
        with override_settings(
            CONTACT_SUBMISSION_LIMIT=1,
            CONTACT_SUBMISSION_WINDOW_SECONDS=300,
        ):
            first_response = self.client.post(
                reverse("listings:contact"), payload, REMOTE_ADDR="192.0.2.10"
            )
            other_address_response = self.client.post(
                reverse("listings:contact"), payload, REMOTE_ADDR="192.0.2.11"
            )
            blocked_response = self.client.post(
                reverse("listings:contact"), payload, REMOTE_ADDR="192.0.2.10"
            )

        self.assertRedirects(first_response, reverse("listings:contact"))
        self.assertRedirects(other_address_response, reverse("listings:contact"))
        self.assertEqual(blocked_response.status_code, 429)
        self.assertEqual(blocked_response["Retry-After"], "300")
        self.assertEqual(Ticket.objects.count(), 2)

    def test_invalid_email_is_rejected(self):
        form = TicketForm(
            data={
                "name": "کاربر آزمایشی",
                "phone": "09120000000",
                "email": "not-an-email",
                "subject": "موضوع",
                "message": "پیام",
                "website": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_honeypot_submission_is_discarded(self):
        response = self.client.post(
            reverse("listings:contact"),
            {
                "name": "Bot",
                "phone": "000",
                "email": "",
                "subject": "Spam",
                "message": "Spam",
                "website": "filled-by-bot",
            },
        )
        self.assertRedirects(response, reverse("listings:contact"))
        self.assertEqual(Ticket.objects.count(), 0)

class PublicAssetPerformanceTests(TestCase):
    def test_public_header_links_to_admin_with_a_compact_accessible_icon(self):
        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="header-admin-link"')
        self.assertContains(response, 'aria-label="ورود مدیران"')
        self.assertContains(
            response,
            f'href="{reverse("admin:index")}"',
        )
        self.assertNotContains(response, "site-footer-admin-link")

    def test_public_layout_does_not_load_unused_bootstrap_javascript(self):
        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "bootstrap.bundle.min.js")
        self.assertContains(response, "js/main.js")

class SiteContextPerformanceTests(TestCase):
    def test_admin_requests_skip_public_settings_queries(self):
        request = RequestFactory().get("/admin/")

        with self.assertNumQueries(0):
            context = site_context(request)

        self.assertEqual(context, {})

    def test_non_contact_public_pages_only_read_site_settings(self):
        SiteSettings.objects.create(site_name="املاک تست")
        request = RequestFactory().get("/")

        with self.assertNumQueries(1):
            context = site_context(request)

        self.assertEqual(context["site_settings"].site_name, "املاک تست")
        self.assertEqual(context["contact_items"], ())
        self.assertEqual(context["social_links"], ())

    def test_contact_records_are_loaded_only_for_the_contact_route(self):
        SiteSettings.objects.create(site_name="املاک تست")
        contact_page = ContactPage.load()
        ContactItem.objects.create(
            contact_page=contact_page,
            item_type="phone",
            label="تلفن تست",
            value="۰۲۱۱۲۳۴۵۶۷۸",
        )
        SocialLink.objects.create(
            contact_page=contact_page,
            platform="telegram",
            url="https://t.me/example",
        )
        request = RequestFactory().get("/contact/")
        request.resolver_match = resolve("/contact/")

        # The processor reads only the site settings row. Contact querysets
        # remain lazy until the contact template actually iterates them.
        with self.assertNumQueries(1):
            context = site_context(request)

        with self.assertNumQueries(1):
            contact_items = list(context["contact_items"])
        with self.assertNumQueries(1):
            social_links = list(context["social_links"])

        self.assertTrue(any(item.label == "تلفن تست" for item in contact_items))
        self.assertTrue(any(link.platform == "telegram" for link in social_links))

class PersistentDataMigrationCommandTests(TestCase):
    @staticmethod
    def create_sqlite_database(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path))
        try:
            connection.execute("CREATE TABLE migration_probe (value TEXT NOT NULL)")
            connection.execute("INSERT INTO migration_probe (value) VALUES (?)", [value])
            connection.commit()
        finally:
            connection.close()

    def test_copies_legacy_database_and_media_without_deleting_sources(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            legacy_media = root / "media"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            target_media = root / "persistent" / "media"

            self.create_sqlite_database(legacy_database, "legacy-record")
            media_file = legacy_media / "properties" / "images" / "legacy.jpg"
            media_file.parent.mkdir(parents=True)
            media_file.write_bytes(b"legacy-image-content")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            output = StringIO()
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                call_command("migrate_persistent_data", stdout=output)

            self.assertTrue(target_database.is_file())
            self.assertTrue(legacy_database.is_file())
            self.assertEqual(
                (target_media / "properties" / "images" / "legacy.jpg").read_bytes(),
                b"legacy-image-content",
            )
            self.assertEqual(media_file.read_bytes(), b"legacy-image-content")

            copied_connection = sqlite3.connect(str(target_database))
            try:
                copied_value = copied_connection.execute(
                    "SELECT value FROM migration_probe"
                ).fetchone()[0]
                integrity = copied_connection.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                copied_connection.close()

            self.assertEqual(copied_value, "legacy-record")
            self.assertEqual(integrity, "ok")
            self.assertIn("Original database and media files were kept", output.getvalue())

    def test_refuses_to_overwrite_an_existing_destination_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            self.create_sqlite_database(legacy_database, "legacy-record")
            self.create_sqlite_database(target_database, "existing-record")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=root / "persistent" / "media",
            ):
                with self.assertRaisesMessage(CommandError, "Destination database already exists"):
                    call_command("migrate_persistent_data", stdout=StringIO())

            connection = sqlite3.connect(str(target_database))
            try:
                value = connection.execute(
                    "SELECT value FROM migration_probe"
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(value, "existing-record")
            self.assertTrue(legacy_database.is_file())

    def test_refuses_to_merge_into_a_nonempty_media_destination(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_media = root / "media"
            target_media = root / "persistent" / "media"
            legacy_file = legacy_media / "legacy.jpg"
            legacy_file.parent.mkdir(parents=True)
            legacy_file.write_bytes(b"legacy")
            existing_file = target_media / "existing.jpg"
            existing_file.parent.mkdir(parents=True)
            existing_file.write_bytes(b"existing")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": root / "persistent" / "database" / "db.sqlite3",
                }
            }
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                with self.assertRaisesMessage(CommandError, "Destination media directory is not empty"):
                    call_command("migrate_persistent_data", stdout=StringIO())

            self.assertEqual(existing_file.read_bytes(), b"existing")
            self.assertEqual(legacy_file.read_bytes(), b"legacy")
            self.assertFalse((target_media / "legacy.jpg").exists())

    def test_dry_run_does_not_create_or_modify_destination_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            legacy_media_file = root / "media" / "legacy.jpg"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            target_media = root / "persistent" / "media"
            self.create_sqlite_database(legacy_database, "legacy-record")
            legacy_media_file.parent.mkdir(parents=True)
            legacy_media_file.write_bytes(b"legacy")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            output = StringIO()
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                call_command("migrate_persistent_data", dry_run=True, stdout=output)

            self.assertFalse(target_database.exists())
            self.assertFalse(target_media.exists())
            self.assertTrue(legacy_database.exists())
            self.assertTrue(legacy_media_file.exists())
            self.assertIn("Dry run complete", output.getvalue())
