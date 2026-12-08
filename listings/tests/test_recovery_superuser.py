import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase


User = get_user_model()
RECOVERY_PASSWORD = "V8!qR4#xM2@pL9$kT6&zN3"


class RecoverySuperuserBootstrapTests(TestCase):
    def run_bootstrap(self, *, username="site_recovery", email="", password=RECOVERY_PASSWORD):
        environment = {
            "DJANGO_RECOVERY_SUPERUSER_USERNAME": username,
            "DJANGO_RECOVERY_SUPERUSER_EMAIL": email,
            "DJANGO_RECOVERY_SUPERUSER_PASSWORD": password,
        }
        output = StringIO()
        with patch.dict(os.environ, environment):
            call_command("ensure_recovery_superuser", stdout=output)
        return output.getvalue()

    def test_creates_recovery_superuser_when_no_active_superuser_exists(self):
        output = self.run_bootstrap(email="recovery@example.invalid")

        recovery_user = User.objects.get(username="site_recovery")
        self.assertTrue(recovery_user.is_active)
        self.assertTrue(recovery_user.is_staff)
        self.assertTrue(recovery_user.is_superuser)
        self.assertTrue(recovery_user.check_password(RECOVERY_PASSWORD))
        self.assertNotIn(RECOVERY_PASSWORD, output)

    def test_existing_active_superuser_skips_bootstrap_without_environment_secrets(self):
        owner = User.objects.create_superuser(
            username="existing_owner",
            email="owner@example.invalid",
            password="Existing-owner-password-2026!",
        )

        with patch.dict(
            os.environ,
            {
                "DJANGO_RECOVERY_SUPERUSER_USERNAME": "",
                "DJANGO_RECOVERY_SUPERUSER_EMAIL": "",
                "DJANGO_RECOVERY_SUPERUSER_PASSWORD": "",
            },
        ):
            output = StringIO()
            call_command("ensure_recovery_superuser", stdout=output)

        self.assertEqual(User.objects.count(), 1)
        owner.refresh_from_db()
        self.assertTrue(owner.is_superuser)
        self.assertTrue(owner.is_active)
        self.assertIn("skipped", output.getvalue())

    def test_repeated_deploy_does_not_reset_existing_superuser_password(self):
        self.run_bootstrap()

        old_hash = User.objects.get(username="site_recovery").password
        with patch.dict(
            os.environ,
            {
                "DJANGO_RECOVERY_SUPERUSER_USERNAME": "site_recovery",
                "DJANGO_RECOVERY_SUPERUSER_EMAIL": "",
                "DJANGO_RECOVERY_SUPERUSER_PASSWORD": "A-different-long-password-2026!",
            },
        ):
            call_command("ensure_recovery_superuser")

        recovery_user = User.objects.get(username="site_recovery")
        self.assertEqual(recovery_user.password, old_hash)
        self.assertTrue(recovery_user.check_password(RECOVERY_PASSWORD))
        self.assertEqual(User.objects.count(), 1)

    def test_refuses_to_promote_an_existing_regular_account(self):
        regular_user = User.objects.create_user(
            username="site_recovery",
            email="regular@example.invalid",
            password="Regular-user-password-2026!",
        )

        with self.assertRaisesMessage(CommandError, "already belongs to an account"):
            self.run_bootstrap()

        regular_user.refresh_from_db()
        self.assertFalse(regular_user.is_superuser)
        self.assertFalse(regular_user.is_staff)
        self.assertTrue(regular_user.is_active)
        self.assertEqual(User.objects.count(), 1)

    def test_refuses_to_reactivate_or_reset_an_inactive_reserved_account(self):
        inactive_user = User.objects.create_superuser(
            username="site_recovery",
            email="inactive@example.invalid",
            password="Inactive-user-password-2026!",
        )
        inactive_user.is_active = False
        inactive_user.save(update_fields=["is_active"])
        old_hash = inactive_user.password

        with self.assertRaisesMessage(CommandError, "already belongs to an account"):
            self.run_bootstrap()

        inactive_user.refresh_from_db()
        self.assertFalse(inactive_user.is_active)
        self.assertEqual(inactive_user.password, old_hash)
        self.assertEqual(User.objects.count(), 1)

    def test_missing_recovery_credentials_fail_without_creating_an_account(self):
        with patch.dict(
            os.environ,
            {
                "DJANGO_RECOVERY_SUPERUSER_USERNAME": "",
                "DJANGO_RECOVERY_SUPERUSER_EMAIL": "",
                "DJANGO_RECOVERY_SUPERUSER_PASSWORD": "",
            },
        ):
            with self.assertRaisesMessage(CommandError, "No active superuser exists"):
                call_command("ensure_recovery_superuser")

        self.assertEqual(User.objects.count(), 0)


    def test_nine_character_recovery_password_is_accepted(self):
        password = "K7!mQ2@xP"
        self.assertEqual(len(password), 9)

        self.run_bootstrap(password=password)

        recovery_user = User.objects.get(username="site_recovery")
        self.assertTrue(recovery_user.is_superuser)
        self.assertTrue(recovery_user.check_password(password))

    def test_weak_recovery_password_is_rejected(self):
        with self.assertRaisesMessage(CommandError, "at least 9 characters"):
            self.run_bootstrap(password="too-short")

        self.assertEqual(User.objects.count(), 0)
