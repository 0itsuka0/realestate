from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0016_add_presale_deal_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="property",
            name="is_ground_floor",
            field=models.BooleanField(default=False, verbose_name="طبقه همکف"),
        ),
    ]
