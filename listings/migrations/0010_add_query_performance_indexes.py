from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0009_expand_contact_and_social_icons"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="property",
            index=models.Index(
                fields=["status", "-is_featured", "-created_at"],
                name="prop_status_featured_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="property",
            index=models.Index(
                fields=["status", "deal_type", "price", "-created_at"],
                name="prop_status_sale_price_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="property",
            index=models.Index(
                fields=["status", "deal_type", "deposit", "rent", "-created_at"],
                name="prop_status_rent_price_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="propertyimage",
            index=models.Index(
                fields=["property", "order", "id"],
                name="propimage_property_order_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="propertyvideo",
            index=models.Index(
                fields=["property", "order", "id"],
                name="propvideo_property_order_idx",
            ),
        ),
    ]
