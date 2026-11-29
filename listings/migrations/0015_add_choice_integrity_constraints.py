from django.db import migrations, models
from django.db.models import Q


def validate_existing_choice_values(apps, schema_editor):
    checks = (
        ("Property", "status", ("active", "suspended", "sold", "cancelled")),
        (
            "ContactItem",
            "item_type",
            (
                "phone", "mobile", "email", "address", "fax", "hours",
                "website", "map", "building", "support", "message",
                "whatsapp", "telegram", "instagram", "calendar", "user",
                "info", "briefcase", "store", "link", "clock", "mail",
                "phone-alt", "location", "headset", "video", "globe", "custom",
            ),
        ),
        (
            "SocialLink",
            "platform",
            (
                "instagram", "telegram", "whatsapp", "x", "linkedin",
                "youtube", "aparat", "facebook", "eitaa", "soroush",
                "bale", "rubika", "shad",
            ),
        ),
        ("Ticket", "status", ("new", "read", "replied", "closed")),
    )

    for model_name, field_name, allowed_values in checks:
        model = apps.get_model("listings", model_name)
        invalid_records = model.objects.exclude(
            **{f"{field_name}__in": allowed_values}
        )
        if invalid_records.exists():
            raise RuntimeError(
                f"Cannot add the {model_name}.{field_name} choice constraint: "
                "existing records contain unsupported values. Correct those "
                "records and run migrations again."
            )


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0014_add_database_integrity_constraints"),
    ]

    operations = [
        migrations.RunPython(
            validate_existing_choice_values,
            migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=Q(status__in=["active", "suspended", "sold", "cancelled"]),
                name="prop_status_valid_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="contactitem",
            constraint=models.CheckConstraint(
                condition=Q(item_type__in=[
                    "phone", "mobile", "email", "address", "fax", "hours",
                    "website", "map", "building", "support", "message",
                    "whatsapp", "telegram", "instagram", "calendar", "user",
                    "info", "briefcase", "store", "link", "clock", "mail",
                    "phone-alt", "location", "headset", "video", "globe", "custom",
                ]),
                name="contact_item_type_valid_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="sociallink",
            constraint=models.CheckConstraint(
                condition=Q(platform__in=[
                    "instagram", "telegram", "whatsapp", "x", "linkedin",
                    "youtube", "aparat", "facebook", "eitaa", "soroush",
                    "bale", "rubika", "shad",
                ]),
                name="social_link_platform_valid_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="ticket",
            constraint=models.CheckConstraint(
                condition=Q(status__in=["new", "read", "replied", "closed"]),
                name="ticket_status_valid_ck",
            ),
        ),
    ]
