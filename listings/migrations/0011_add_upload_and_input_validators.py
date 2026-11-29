import django.core.validators
from django.db import migrations, models

import listings.validators


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0010_add_query_performance_indexes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="contactitem",
            name="link",
            field=models.CharField(
                blank=True,
                max_length=300,
                validators=[listings.validators.validate_contact_link],
                verbose_name="لینک",
            ),
        ),
        migrations.AlterField(
            model_name="property",
            name="deposit",
            field=models.BigIntegerField(
                blank=True,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="ودیعه (تومان)",
            ),
        ),
        migrations.AlterField(
            model_name="property",
            name="price",
            field=models.BigIntegerField(
                blank=True,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="قیمت کل (تومان)",
            ),
        ),
        migrations.AlterField(
            model_name="property",
            name="price_per_meter",
            field=models.BigIntegerField(
                blank=True,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="قیمت هر متر (تومان)",
            ),
        ),
        migrations.AlterField(
            model_name="property",
            name="rent",
            field=models.BigIntegerField(
                blank=True,
                null=True,
                validators=[django.core.validators.MinValueValidator(0)],
                verbose_name="اجاره ماهانه (تومان)",
            ),
        ),
        migrations.AlterField(
            model_name="propertyimage",
            name="image",
            field=models.ImageField(
                upload_to="properties/images/",
                validators=[listings.validators.validate_image_file],
                verbose_name="تصویر",
            ),
        ),
        migrations.AlterField(
            model_name="propertyvideo",
            name="poster",
            field=models.ImageField(
                blank=True,
                help_text="اگر خالی باشد، آیکون ویدیو نمایش داده می‌شود.",
                null=True,
                upload_to="properties/video_posters/",
                validators=[listings.validators.validate_image_file],
                verbose_name="تصویر بندانگشتی",
            ),
        ),
        migrations.AlterField(
            model_name="propertyvideo",
            name="video_file",
            field=models.FileField(
                blank=True,
                null=True,
                upload_to="properties/videos/",
                validators=[listings.validators.validate_video_file],
                verbose_name="فایل ویدیو",
            ),
        ),
        migrations.AlterField(
            model_name="propertyvideo",
            name="video_url",
            field=models.URLField(
                blank=True,
                validators=[listings.validators.validate_http_url],
                verbose_name="لینک ویدیو (اختیاری)",
            ),
        ),
        migrations.AlterField(
            model_name="sitesettings",
            name="banner_image",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to="site/banners/",
                validators=[listings.validators.validate_image_file],
                verbose_name="تصویر بنر",
            ),
        ),
        migrations.AlterField(
            model_name="sitesettings",
            name="logo",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to="site/",
                validators=[listings.validators.validate_image_file],
                verbose_name="لوگو",
            ),
        ),
        migrations.AlterField(
            model_name="sociallink",
            name="url",
            field=models.URLField(
                validators=[listings.validators.validate_http_url],
                verbose_name="لینک",
            ),
        ),
    ]
