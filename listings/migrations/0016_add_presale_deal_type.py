from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0015_add_choice_integrity_constraints"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="property",
            name="prop_type_combination_ck",
        ),
        migrations.AlterField(
            model_name="property",
            name="deal_type",
            field=models.CharField(
                choices=[
                    ("sale", "فروش"),
                    ("rent", "اجاره"),
                    ("pre_sale", "پیش‌فروش"),
                ],
                default="sale",
                max_length=20,
                verbose_name="نوع معامله",
            ),
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=(
                    Q(
                        deal_type="rent",
                        usage_type="residential",
                        property_type__in=["apartment", "house_villa"],
                    )
                    | Q(
                        deal_type__in=["sale", "pre_sale"],
                        usage_type="residential",
                        property_type__in=["apartment", "house_villa", "land_old"],
                    )
                    | Q(
                        deal_type="rent",
                        usage_type="commercial",
                        property_type__in=["office", "shop", "industrial"],
                    )
                    | Q(
                        deal_type__in=["sale", "pre_sale"],
                        usage_type="commercial",
                        property_type__in=["office", "shop", "industrial"],
                    )
                ),
                name="prop_type_combination_ck",
            ),
        ),
    ]
