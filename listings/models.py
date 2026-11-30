import builtins
import logging
from io import BytesIO
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.text import slugify
from PIL import Image, ImageOps

from .validators import (
    validate_image_file,
    validate_contact_link,
    validate_http_url,
    validate_video_file,
)


logger = logging.getLogger(__name__)


# ---------- فایل ملکی ----------
class Property(models.Model):
    # نوع معامله
    DEAL_SALE = 'sale'
    DEAL_RENT = 'rent'
    DEAL_CHOICES = [
        (DEAL_SALE, 'فروش'),
        (DEAL_RENT, 'اجاره'),
    ]

    # کاربری
    USAGE_RESIDENTIAL = 'residential'
    USAGE_COMMERCIAL = 'commercial'
    USAGE_CHOICES = [
        (USAGE_RESIDENTIAL, 'مسکونی'),
        (USAGE_COMMERCIAL, 'اداری تجاری'),
    ]

    # نوع ملک
    PT_APARTMENT = 'apartment'
    PT_HOUSE_VILLA = 'house_villa'
    PT_LAND_OLD = 'land_old'
    PT_OFFICE = 'office'
    PT_SHOP = 'shop'
    PT_INDUSTRIAL = 'industrial'
    PT_CHOICES = [
        (PT_APARTMENT, 'آپارتمان'),
        (PT_HOUSE_VILLA, 'خانه و ویلا'),
        (PT_LAND_OLD, 'زمین و ملک کلنگی'),
        (PT_OFFICE, 'دفترکار، اتاق اداری، مطب'),
        (PT_SHOP, 'مغازه و غرفه'),
        (PT_INDUSTRIAL, 'صنعتی، کشاورزی، تجاری'),
    ]

    # ماتریس مجاز: هر ترکیب deal_type + usage_type چه نوع ملکی می‌پذیرد
    PT_MATRIX = {
        (DEAL_RENT, USAGE_RESIDENTIAL): ["apartment", "house_villa"],
        (DEAL_SALE, USAGE_RESIDENTIAL): ["apartment", "house_villa", "land_old"],
        (DEAL_RENT, USAGE_COMMERCIAL): ["office", "shop", "industrial"],
        (DEAL_SALE, USAGE_COMMERCIAL): [PT_OFFICE, PT_SHOP, PT_INDUSTRIAL],
    }

    # وضعیت فایل
    STATUS_ACTIVE = 'active'
    STATUS_SUSPENDED = 'suspended'
    STATUS_SOLD = 'sold'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'فعال'),
        (STATUS_SUSPENDED, 'معلق'),
        (STATUS_SOLD, 'معامله شده'),
        (STATUS_CANCELLED, 'لغو شده'),
    ]

    # --- فیلدهای ضروری ---
    title = models.CharField(max_length=200, verbose_name='عنوان')
    slug = models.SlugField(max_length=220, blank=True, allow_unicode=True, verbose_name='شناسهٔ نشانی')
    seo_title = models.CharField(max_length=255, blank=True, verbose_name='عنوان SEO')
    meta_description = models.CharField(max_length=320, blank=True, verbose_name='توضیحات متا')
    deal_type = models.CharField(max_length=20, choices=DEAL_CHOICES, default=DEAL_SALE, verbose_name='نوع معامله')
    usage_type = models.CharField(max_length=20, choices=USAGE_CHOICES, default=USAGE_RESIDENTIAL, verbose_name='کاربری')
    property_type = models.CharField(max_length=20, choices=PT_CHOICES, verbose_name='نوع ملک')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE, verbose_name='وضعیت فایل')

    # --- موقعیت (اختیاری) ---
    province = models.CharField(max_length=100, blank=True, verbose_name='استان')
    city = models.CharField(max_length=100, blank=True, verbose_name='شهر')
    neighborhood = models.CharField(max_length=100, blank=True, verbose_name='محله')
    address = models.TextField(blank=True, verbose_name='آدرس')

    # --- مشخصات (اختیاری) ---
    area = models.PositiveIntegerField(null=True, blank=True, verbose_name='متراژ (متر مربع)')
    bedrooms = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='تعداد اتاق')
    year_built = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='سال ساخت')
    floor = models.SmallIntegerField(null=True, blank=True, verbose_name='طبقه')
    total_floors = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name='تعداد کل طبقات')

    # --- ویژگی‌ها و امکانات ---
    has_elevator = models.BooleanField(default=False, verbose_name='آسانسور')
    has_storage = models.BooleanField(default=False, verbose_name='انباری')
    has_parking = models.BooleanField(default=False, verbose_name='پارکینگ')
    has_balcony = models.BooleanField(default=False, verbose_name='بالکن')

    # --- قیمت: فروش ---
    price = models.BigIntegerField(null=True, blank=True, validators=[MinValueValidator(0)], verbose_name='قیمت کل (تومان)')
    price_per_meter = models.BigIntegerField(null=True, blank=True, validators=[MinValueValidator(0)], verbose_name='قیمت هر متر (تومان)')

    # --- قیمت: اجاره ---
    deposit = models.BigIntegerField(null=True, blank=True, validators=[MinValueValidator(0)], verbose_name='ودیعه (تومان)')
    rent = models.BigIntegerField(null=True, blank=True, validators=[MinValueValidator(0)], verbose_name='اجاره ماهانه (تومان)')
    is_convertible = models.BooleanField(default=True, verbose_name='ودیعه و اجاره قابل تبدیل')

    # --- تماس و توضیحات ---
    phone = models.CharField(max_length=20, blank=True, verbose_name='شماره تماس')
    description = models.TextField(blank=True, verbose_name='توضیحات')

    # --- ویژه ---
    is_featured = models.BooleanField(default=False, verbose_name='ویژه')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین ویرایش')

    class Meta:
        verbose_name = 'فایل ملکی'
        verbose_name_plural = 'فایل‌های ملکی'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['status', '-is_featured', '-created_at'],
                name='prop_status_featured_idx',
            ),
            models.Index(
                fields=['status', 'deal_type', 'price', '-created_at'],
                name='prop_status_sale_price_idx',
            ),
            models.Index(
                fields=['status', 'deal_type', 'deposit', 'rent', '-created_at'],
                name='prop_status_rent_price_idx',
            ),
            models.Index(
                fields=['status', 'deal_type', 'usage_type', 'property_type', '-created_at'],
                name='prop_status_category_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__isnull=True) | Q(price__gte=0),
                name='prop_price_nonnegative_ck',
            ),
            models.CheckConstraint(
                condition=Q(price_per_meter__isnull=True) | Q(price_per_meter__gte=0),
                name='prop_price_meter_nonneg_ck',
            ),
            models.CheckConstraint(
                condition=Q(deposit__isnull=True) | Q(deposit__gte=0),
                name='prop_deposit_nonnegative_ck',
            ),
            models.CheckConstraint(
                condition=Q(rent__isnull=True) | Q(rent__gte=0),
                name='prop_rent_nonnegative_ck',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        deal_type='rent',
                        usage_type='residential',
                        property_type__in=['apartment', 'house_villa'],
                    )
                    | Q(
                        deal_type='sale',
                        usage_type='residential',
                        property_type__in=['apartment', 'house_villa', 'land_old'],
                    )
                    | Q(
                        deal_type='rent',
                        usage_type='commercial',
                        property_type__in=['office', 'shop', 'industrial'],
                    )
                    | Q(
                        deal_type='sale',
                        usage_type='commercial',
                        property_type__in=['office', 'shop', 'industrial'],
                    )
                ),
                name='prop_type_combination_ck',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['active', 'suspended', 'sold', 'cancelled']),
                name='prop_status_valid_ck',
            ),
        ]

    def save(self, *args, **kwargs):
        # Keep the readable URL segment synchronized with the current property title.
        update_fields = kwargs.get("update_fields")
        if update_fields is None or "title" in update_fields:
            self.slug = slugify(self.title, allow_unicode=True) or "property"
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"slug"}
        super().save(*args, **kwargs)

    def clean(self):
        errors = {}
        if self.deal_type and self.usage_type and self.property_type:
            allowed = self.PT_MATRIX.get((self.deal_type, self.usage_type), [])
            if self.property_type not in allowed:
                errors['property_type'] = 'این نوع ملک با کاربری و نوع معاملهٔ انتخاب‌شده سازگار نیست.'

        for field_name in ('price', 'price_per_meter', 'deposit', 'rent'):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                errors[field_name] = 'این مقدار نمی‌تواند منفی باشد.'

        if errors:
            raise ValidationError(errors)

    @property
    def main_image(self):
        # Listing/admin querysets prefetch only the first image to keep memory use bounded.
        first_image = getattr(self, "_main_image_prefetch", None)
        if first_image is not None:
            return first_image[0].display_image if first_image else None

        # Keep compatibility with callers that prefetch the complete related manager.
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("images")
        if prefetched is not None:
            return prefetched[0].display_image if prefetched else None

        first = self.images.first()
        return first.display_image if first else None

    @property
    def is_active(self):
        return self.status == self.STATUS_ACTIVE

    def __str__(self):
        return f"{self.title} — {self.city} ({self.get_deal_type_display()})"


class PropertyImage(models.Model):
    property = models.ForeignKey(
        Property, related_name='images', on_delete=models.CASCADE, verbose_name='فایل ملکی'
    )
    image = models.ImageField(upload_to='properties/images/', validators=[validate_image_file], verbose_name='تصویر')
    optimized_image = models.ImageField(
        upload_to='properties/optimized/',
        blank=True,
        null=True,
        editable=False,
        verbose_name='نسخهٔ بهینهٔ WebP',
    )
    caption = models.CharField(max_length=200, blank=True, verbose_name='عنوان تصویر')
    order = models.PositiveSmallIntegerField(default=0, verbose_name='ترتیب')

    class Meta:
        verbose_name = 'تصویر'
        verbose_name_plural = 'تصاویر'
        ordering = ['order', 'id']
        indexes = [
            models.Index(
                fields=['property', 'order', 'id'],
                name='propimage_property_order_idx',
            ),
        ]

    def save(self, *args, **kwargs):
        previous_image_name = None
        if self.pk:
            previous_image_name = (
                type(self).objects.filter(pk=self.pk)
                .values_list("image", flat=True)
                .first()
            )
        source_changed = self._state.adding or (
            bool(self.image) and self.image.name != previous_image_name
        )

        super().save(*args, **kwargs)
        if source_changed:
            self.generate_optimized_image()

    def generate_optimized_image(self):
        """Create a WebP derivative while preserving the original uploaded file."""
        if not self.image:
            return False

        previous_optimized_name = self.optimized_image.name if self.optimized_image else ""
        try:
            self.image.open("rb")
            with Image.open(self.image) as original:
                # Keep animated uploads untouched rather than silently flattening them.
                if getattr(original, "is_animated", False):
                    return False

                optimized = ImageOps.exif_transpose(original)
                optimized.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
                if optimized.mode not in {"RGB", "RGBA"}:
                    has_transparency = "transparency" in optimized.info
                    optimized = optimized.convert("RGBA" if has_transparency else "RGB")

                buffer = BytesIO()
                optimized.save(buffer, format="WEBP", quality=82, method=6)
                image_bytes = buffer.getvalue()
        except (OSError, ValueError, TypeError) as exc:
            # The public template falls back to the original image if conversion fails.
            logger.warning("Could not optimize property image %s: %s", self.pk, exc)
            return False

        filename = f"{Path(self.image.name).stem}.webp"
        self.optimized_image.save(filename, ContentFile(image_bytes), save=False)
        super().save(update_fields=["optimized_image"])

        if previous_optimized_name and previous_optimized_name != self.optimized_image.name:
            self.optimized_image.storage.delete(previous_optimized_name)
        return True

    @builtins.property
    def display_image(self):
        return self.optimized_image if self.optimized_image else self.image

    def __str__(self):
        return f"تصویر {self.id} برای {self.property.title}"


class PropertyVideo(models.Model):
    property = models.ForeignKey(
        Property, related_name='videos', on_delete=models.CASCADE, verbose_name='فایل ملکی'
    )
    video_file = models.FileField(
        upload_to='properties/videos/', blank=True, null=True,
        validators=[validate_video_file], verbose_name='فایل ویدیو'
    )
    video_url = models.URLField(blank=True, validators=[validate_http_url], verbose_name='لینک ویدیو (اختیاری)')
    poster = models.ImageField(
        upload_to='properties/video_posters/', blank=True, null=True,
        validators=[validate_image_file],
        verbose_name='تصویر بندانگشتی', help_text='اگر خالی باشد، آیکون ویدیو نمایش داده می‌شود.'
    )
    title = models.CharField(max_length=200, blank=True, verbose_name='عنوان ویدیو')
    order = models.PositiveSmallIntegerField(default=0, verbose_name='ترتیب')

    class Meta:
        verbose_name = 'ویدیو'
        verbose_name_plural = 'ویدیوها'
        ordering = ['order', 'id']
        indexes = [
            models.Index(
                fields=['property', 'order', 'id'],
                name='propvideo_property_order_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (
                        Q(video_file__isnull=False)
                        & ~Q(video_file='')
                        & Q(video_url='')
                    )
                    | (
                        (Q(video_file__isnull=True) | Q(video_file=''))
                        & Q(video_url__gt='')
                    )
                ),
                name='propvideo_source_xor_ck',
            ),
        ]

    def clean(self):
        super().clean()
        if self.video_file and self.video_url:
            raise ValidationError({
                'video_url': 'برای هر ویدئو فقط یکی از فایل ویدئویی یا پیوند خارجی را وارد کنید.'
            })
        if not self.video_file and not self.video_url:
            raise ValidationError({
                'video_file': 'یک فایل ویدئویی یا پیوند خارجی وارد کنید.'
            })

    def __str__(self):
        return self.title or f"ویدیو {self.id}"


# ---------- تنظیمات سایت ----------
class SiteSettings(models.Model):
    site_name = models.CharField(max_length=100, default='املاک نمونه', verbose_name='نام بنگاه')
    site_description = models.CharField(max_length=200, blank=True, verbose_name='توضیح کوتاه')
    logo = models.ImageField(upload_to='site/', blank=True, null=True, validators=[validate_image_file], verbose_name='لوگو')
    banner_image = models.ImageField(
        upload_to='site/banners/', blank=True, null=True,
        validators=[validate_image_file], verbose_name='تصویر بنر'
    )
    banner_title = models.CharField(max_length=200, blank=True, verbose_name='عنوان بنر')
    banner_subtitle = models.CharField(max_length=300, blank=True, verbose_name='زیرعنوان بنر')
    about_text = models.TextField(blank=True, verbose_name='دربارهٔ ما')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'تنظیمات سایت'
        verbose_name_plural = 'تنظیمات سایت'

    def __str__(self):
        return self.site_name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def logo_letter(self):
        return (self.site_name or 'ا')[:1]


# ---------- اطلاعات تماس ----------
class ContactPage(models.Model):
    """نگه‌دارندهٔ صفحهٔ اطلاعات تماس (تک‌نسخه‌ای) — فقط برای نمایش ContactItem و SocialLink در یک صفحه."""
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین ویرایش')

    class Meta:
        verbose_name = 'اطلاعات تماس'
        verbose_name_plural = 'اطلاعات تماس'

    def __str__(self):
        return 'اطلاعات تماس'

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

class ContactItem(models.Model):
    contact_page = models.ForeignKey(
        ContactPage, on_delete=models.CASCADE, null=True, blank=True,
        related_name='contact_items', verbose_name='صفحهٔ تماس'
    )
    TYPE_PHONE = 'phone'
    TYPE_MOBILE = 'mobile'
    TYPE_EMAIL = 'email'
    TYPE_ADDRESS = 'address'
    TYPE_FAX = 'fax'
    TYPE_HOURS = 'hours'
    TYPE_CUSTOM = 'custom'
    TYPE_CHOICES = [
        (TYPE_PHONE, 'تلفن ثابت'),
        (TYPE_MOBILE, 'تلفن همراه'),
        (TYPE_EMAIL, 'ایمیل'),
        (TYPE_ADDRESS, 'آدرس'),
        (TYPE_FAX, 'فکس'),
        (TYPE_HOURS, 'ساعات کاری'),
        ('website', 'وب‌سایت'),
        ('map', 'نقشه و مسیریابی'),
        ('building', 'ساختمان و دفتر'),
        ('support', 'پشتیبانی'),
        ('message', 'پیام'),
        ('whatsapp', 'واتساپ'),
        ('telegram', 'تلگرام'),
        ('instagram', 'اینستاگرام'),
        ('calendar', 'تقویم و زمان مراجعه'),
        ('user', 'شخص پاسخ‌گو'),
        ('info', 'اطلاعات'),
        ('briefcase', 'امور اداری'),
        ('store', 'شعبه و فروشگاه'),
        ('link', 'پیوند'),
        ('clock', 'زمان'),
        ('mail', 'صندوق پستی'),
        ('phone-alt', 'تماس فوری'),
        ('location', 'موقعیت مکانی'),
        ('headset', 'مرکز تماس'),
        ('video', 'تماس تصویری'),
        ('globe', 'آدرس اینترنتی'),
        (TYPE_CUSTOM, 'سایر'),
    ]
    ICONS = {value: value for value, _label in TYPE_CHOICES}
    item_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_CUSTOM, verbose_name='آیکن')
    label = models.CharField(max_length=100, verbose_name='عنوان نمایشی')
    value = models.CharField(max_length=300, verbose_name='مقدار')
    link = models.CharField(max_length=300, blank=True, validators=[validate_contact_link], verbose_name='لینک')
    order = models.PositiveIntegerField(default=0, verbose_name='ترتیب')
    is_active = models.BooleanField(default=True, verbose_name='فعال')

    class Meta:
        verbose_name = 'اطلاعات تماس'
        verbose_name_plural = 'اطلاعات تماس'
        ordering = ['order', 'id']
        constraints = [
            models.CheckConstraint(
                condition=Q(item_type__in=[
                    'phone', 'mobile', 'email', 'address', 'fax', 'hours',
                    'website', 'map', 'building', 'support', 'message',
                    'whatsapp', 'telegram', 'instagram', 'calendar', 'user',
                    'info', 'briefcase', 'store', 'link', 'clock', 'mail',
                    'phone-alt', 'location', 'headset', 'video', 'globe', 'custom',
                ]),
                name='contact_item_type_valid_ck',
            ),
        ]

    def __str__(self):
        return f"{self.label}: {self.value}"

    @property
    def icon(self):
        return self.ICONS.get(self.item_type, 'info')


# ---------- شبکه‌های اجتماعی ----------
class SocialLink(models.Model):
    contact_page = models.ForeignKey(
        ContactPage, on_delete=models.CASCADE, null=True, blank=True,
        related_name='social_links', verbose_name='صفحهٔ تماس'
    )
    PLATFORM_CHOICES = [
        ('instagram', 'اینستاگرام'),
        ('telegram', 'تلگرام'),
        ('whatsapp', 'واتساپ'),
        ('x', 'X (توییتر)'),
        ('linkedin', 'لینکدین'),
        ('youtube', 'یوتیوب'),
        ('aparat', 'آپارات'),
        ('facebook', 'فیسبوک'),
        ('eitaa', 'ایتا'),
        ('soroush', 'سروش'),
        ('bale', 'بله'),
        ('rubika', 'روبیکا'),
        ('shad', 'شاد'),
    ]
    ICONS = {value: value for value, _label in PLATFORM_CHOICES}
    platform = models.CharField(max_length=20, choices=PLATFORM_CHOICES, verbose_name='پلتفرم')
    url = models.URLField(validators=[validate_http_url], verbose_name='لینک')
    order = models.PositiveIntegerField(default=0, verbose_name='ترتیب')
    is_active = models.BooleanField(default=True, verbose_name='فعال')

    class Meta:
        verbose_name = 'شبکهٔ اجتماعی'
        verbose_name_plural = 'شبکه‌های اجتماعی'
        ordering = ['order', 'id']
        constraints = [
            models.CheckConstraint(
                condition=Q(platform__in=[
                    'instagram', 'telegram', 'whatsapp', 'x', 'linkedin',
                    'youtube', 'aparat', 'facebook', 'eitaa', 'soroush',
                    'bale', 'rubika', 'shad',
                ]),
                name='social_link_platform_valid_ck',
            ),
        ]

    def __str__(self):
        return f"{self.get_platform_display()} — {self.url}"

    @property
    def icon(self):
        return self.ICONS.get(self.platform, 'link')


# ---------- تیکت ----------
class Ticket(models.Model):
    STATUS_NEW = 'new'
    STATUS_READ = 'read'
    STATUS_REPLIED = 'replied'
    STATUS_CLOSED = 'closed'
    STATUS_CHOICES = [
        (STATUS_NEW, 'جدید'), (STATUS_READ, 'خوانده شده'),
        (STATUS_REPLIED, 'پاسخ داده شده'), (STATUS_CLOSED, 'بسته شده'),
    ]
    name = models.CharField(max_length=100, verbose_name='نام فرستنده')
    phone = models.CharField(max_length=30, verbose_name='تلفن')
    email = models.EmailField(blank=True, verbose_name='ایمیل')
    subject = models.CharField(max_length=200, verbose_name='موضوع')
    message = models.TextField(verbose_name='پیام')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_NEW, verbose_name='وضعیت')
    admin_note = models.TextField(blank=True, verbose_name='یادداشت / پاسخ ادمین')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ ثبت')

    class Meta:
        verbose_name = 'تیکت'
        verbose_name_plural = 'تیکت‌ها'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=['new', 'read', 'replied', 'closed']),
                name='ticket_status_valid_ck',
            ),
        ]

    def __str__(self):
        return f"تیکت #{self.pk} — {self.subject}"
