from django.db import migrations, models
from django.db.models import Q


def validate_existing_rows(apps, schema_editor):
    Property = apps.get_model("listings", "Property")
    PropertyVideo = apps.get_model("listings", "PropertyVideo")

    valid_combinations = (
        Q(
            deal_type="rent",
            usage_type="residential",
            property_type__in=("apartment", "house_villa"),
        )
        | Q(
            deal_type="sale",
            usage_type="residential",
            property_type__in=("apartment", "house_villa", "land_old"),
        )
        | Q(
            deal_type="rent",
            usage_type="commercial",
            property_type__in=("office", "shop", "industrial"),
        )
        | Q(
            deal_type="sale",
            usage_type="commercial",
            property_type__in=("office", "shop", "industrial"),
        )
    )
    if Property.objects.exclude(valid_combinations).exists():
        raise RuntimeError(
            "Cannot add the property category constraint: existing property records "
            "contain an unsupported deal/usage/property-type combination. Correct "
            "those records and run migrations again."
        )

    negative_price = (
        Q(price__lt=0)
        | Q(price_per_meter__lt=0)
        | Q(deposit__lt=0)
        | Q(rent__lt=0)
    )
    if Property.objects.filter(negative_price).exists():
        raise RuntimeError(
            "Cannot add non-negative price constraints: existing property records "
            "contain negative amounts. Correct those records and run migrations again."
        )

    empty_video_file = Q(video_file__isnull=True) | Q(video_file="")
    missing_or_both_video_sources = (
        (empty_video_file & Q(video_url=""))
        | (
            Q(video_file__isnull=False)
            & ~Q(video_file="")
            & ~Q(video_url="")
        )
    )
    if PropertyVideo.objects.filter(missing_or_both_video_sources).exists():
        raise RuntimeError(
            "Cannot add the video source constraint: existing video records must "
            "contain exactly one of video_file or video_url. Correct those records "
            "and run migrations again."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0013_add_upload_and_input_validators"),
    ]

    operations = [
        migrations.RunPython(validate_existing_rows, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="property",
            index=models.Index(
                fields=[
                    "status",
                    "deal_type",
                    "usage_type",
                    "property_type",
                    "-created_at",
                ],
                name="prop_status_category_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=Q(price__isnull=True) | Q(price__gte=0),
                name="prop_price_nonnegative_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=Q(price_per_meter__isnull=True) | Q(price_per_meter__gte=0),
                name="prop_price_meter_nonneg_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=Q(deposit__isnull=True) | Q(deposit__gte=0),
                name="prop_deposit_nonnegative_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="property",
            constraint=models.CheckConstraint(
                condition=Q(rent__isnull=True) | Q(rent__gte=0),
                name="prop_rent_nonnegative_ck",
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
                        deal_type="sale",
                        usage_type="residential",
                        property_type__in=["apartment", "house_villa", "land_old"],
                    )
                    | Q(
                        deal_type="rent",
                        usage_type="commercial",
                        property_type__in=["office", "shop", "industrial"],
                    )
                    | Q(
                        deal_type="sale",
                        usage_type="commercial",
                        property_type__in=["office", "shop", "industrial"],
                    )
                ),
                name="prop_type_combination_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="propertyvideo",
            constraint=models.CheckConstraint(
                condition=(
                    (
                        Q(video_file__isnull=False)
                        & ~Q(video_file="")
                        & Q(video_url="")
                    )
                    | (
                        (Q(video_file__isnull=True) | Q(video_file=""))
                        & Q(video_url__gt="")
                    )
                ),
                name="propvideo_source_xor_ck",
            ),
        ),
    ]
