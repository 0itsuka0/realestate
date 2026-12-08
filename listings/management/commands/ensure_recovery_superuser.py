"""Create an emergency superuser only when no active superuser exists."""

from __future__ import annotations

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, IntegrityError, transaction


class Command(BaseCommand):
    help = (
        "Ensure that at least one active superuser exists, creating the configured "
        "recovery account only when necessary."
    )

    def handle(self, *args, **options):
        user_model = get_user_model()
        manager = user_model._default_manager.db_manager(DEFAULT_DB_ALIAS)

        # The project currently uses Django's standard username/email user model.
        # Fail closed if that contract changes instead of creating an unexpected account.
        if user_model.USERNAME_FIELD != "username":
            raise CommandError(
                "Recovery bootstrap currently requires the standard username-based user model."
            )

        try:
            user_model._meta.get_field("is_active")
            user_model._meta.get_field("is_superuser")
            user_model._meta.get_field("email")
        except FieldDoesNotExist as exc:
            raise CommandError(
                "The configured user model does not support recovery-superuser bootstrap."
            ) from exc

        if manager.filter(is_active=True, is_superuser=True).exists():
            self.stdout.write(
                self.style.SUCCESS(
                    "An active superuser already exists; recovery bootstrap skipped."
                )
            )
            return

        username = os.environ.get("DJANGO_RECOVERY_SUPERUSER_USERNAME", "").strip()
        email = os.environ.get("DJANGO_RECOVERY_SUPERUSER_EMAIL", "").strip()
        password = os.environ.get("DJANGO_RECOVERY_SUPERUSER_PASSWORD", "")

        if not username or not password:
            raise CommandError(
                "No active superuser exists. Set DJANGO_RECOVERY_SUPERUSER_USERNAME "
                "and DJANGO_RECOVERY_SUPERUSER_PASSWORD in the service environment "
                "before deploying. DJANGO_RECOVERY_SUPERUSER_EMAIL is optional."
            )

        if len(password) < 16:
            raise CommandError(
                "DJANGO_RECOVERY_SUPERUSER_PASSWORD must contain at least 16 characters."
            )
        if len(password.encode("utf-8")) > 1024:
            raise CommandError(
                "DJANGO_RECOVERY_SUPERUSER_PASSWORD is too long (maximum 1024 UTF-8 bytes)."
            )

        try:
            username = user_model._meta.get_field("username").clean(username, None)
            email = user_model._meta.get_field("email").clean(email, None)
            candidate = user_model(username=username, email=email)
            validate_password(password, user=candidate)
        except ValidationError as exc:
            raise CommandError(
                "Recovery-superuser configuration is invalid: "
                + "; ".join(exc.messages)
            ) from exc

        created = False
        try:
            with transaction.atomic(using=DEFAULT_DB_ALIAS):
                # Re-check inside the transaction so a second invocation does not
                # create another recovery account after the first one succeeds.
                if manager.filter(is_active=True, is_superuser=True).exists():
                    created = False
                else:
                    # Never promote, reactivate, or reset an existing account just
                    # because its username matches the reserved recovery username.
                    if manager.filter(username=username).exists():
                        raise CommandError(
                            "The configured recovery username already belongs to an "
                            "account, but there is no active superuser. No existing "
                            "account was changed. Choose a different recovery username "
                            "or resolve the account manually."
                        )

                    manager.create_superuser(
                        username=username,
                        email=email,
                        password=password,
                    )
                    created = True
        except IntegrityError as exc:
            raise CommandError(
                "Recovery-superuser creation conflicted with another database update. "
                "No existing account was modified; inspect the user table and retry."
            ) from exc

        if created:
            self.stdout.write(
                self.style.SUCCESS("Recovery superuser created successfully.")
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "An active superuser appeared during the check; recovery bootstrap skipped."
                )
            )
