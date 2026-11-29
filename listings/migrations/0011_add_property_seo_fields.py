from django.db import migrations, models
from django.utils.text import slugify


def populate_property_slugs(apps, schema_editor):
    Property = apps.get_model("listings", "Property")
    database = schema_editor.connection.alias
    queryset = Property.objects.using(database).filter(slug="").only("pk", "title")
    for prop in queryset.iterator():
        prop.slug = slugify(prop.title, allow_unicode=True) or f"property-{prop.pk}"
        prop.save(using=database, update_fields=["slug"])


class Migration(migrations.Migration):
    dependencies = [
        ("listings", "0010_add_query_performance_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="property",
            name="slug",
            field=models.SlugField(allow_unicode=True, blank=True, max_length=220, verbose_name="شناسهٔ نشانی"),
        ),
        migrations.AddField(
            model_name="property",
            name="seo_title",
            field=models.CharField(blank=True, max_length=255, verbose_name="عنوان SEO"),
        ),
        migrations.AddField(
            model_name="property",
            name="meta_description",
            field=models.CharField(blank=True, max_length=320, verbose_name="توضیحات متا"),
        ),
        migrations.RunPython(populate_property_slugs, migrations.RunPython.noop),
    ]
