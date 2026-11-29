from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("listings", "0011_add_property_seo_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="propertyimage",
            name="optimized_image",
            field=models.ImageField(
                blank=True,
                editable=False,
                null=True,
                upload_to="properties/optimized/",
                verbose_name="نسخهٔ بهینهٔ WebP",
            ),
        ),
    ]
