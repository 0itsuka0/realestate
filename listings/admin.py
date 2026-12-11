from datetime import timedelta

from django.contrib import admin
from django.conf import settings
from django.db import models as django_models
from django.db.models import Prefetch
from django.contrib.admin.models import LogEntry
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User, Group
from django.contrib.sessions.models import Session
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .admin_messages import AdminMessageMixin
from .admin_permissions import (
    SECTION_PERMISSION_FIELDS,
    permissions_for_sections,
)
from .forms import ContactItemAdminForm, ManagerChangeForm, ManagerCreationForm
from .models import (
    Property, PropertyImage, PropertyVideo,
    SiteSettings, ContactItem, SocialLink, Ticket, ContactPage,
)
from .admin_site import admin_site
from .direct_uploads import (
    DirectUploadClearableFileInput,
    DirectUploadFileField,
    DirectUploadModelForm,
    DEFERRED_IMAGE_KINDS,
    UPLOAD_KINDS,
    upload_kind_for_field,
)
from .utils.dates import format_jalali_date

# ---------- حذف کامل گروه‌ها ----------
try:
    admin_site.unregister(Group)
except admin.sites.NotRegistered:
    pass


class DirectUploadAdminMixin:
    """Route images through server optimization and videos directly to Arvan."""

    form = DirectUploadModelForm

    class Media:
        js = ("listings/js/direct_s3_upload.js",)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        upload_kind = (
            upload_kind_for_field(db_field)
            if isinstance(db_field, django_models.FileField)
            else None
        )
        if (
            settings.DIRECT_MEDIA_UPLOADS_ENABLED
            and isinstance(db_field, django_models.FileField)
            and upload_kind
        ):
            is_image = UPLOAD_KINDS[upload_kind]["media_type"] == "image"
            accept = "image/*" if is_image else "video/*"
            upload_url_name = (
                "admin_media_upload_image" if is_image else "admin_media_upload_intent"
            )
            kwargs["form_class"] = DirectUploadFileField
            widget_attrs = {
                "data-upload-kind": upload_kind,
                "data-upload-mode": (
                    "server-image-deferred"
                    if upload_kind in DEFERRED_IMAGE_KINDS
                    else ("server-image" if is_image else "direct-s3")
                ),
                "data-upload-url": reverse(upload_url_name),
                "data-upload-max-bytes": str(UPLOAD_KINDS[upload_kind]["max_size"]),
                "accept": accept,
            }
            if upload_kind in DEFERRED_IMAGE_KINDS:
                widget_attrs["data-upload-commit-url"] = reverse(
                    "admin_media_upload_commit_images"
                )
            kwargs["widget"] = DirectUploadClearableFileInput(attrs=widget_attrs)
            formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
            if formfield is not None:
                formfield.upload_kind = upload_kind
                formfield.allowed_user_id = request.user.pk
            return formfield
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class AdminModelAdmin(AdminMessageMixin, DirectUploadAdminMixin, admin.ModelAdmin):
    """Base admin class that scopes feedback messages to the admin UI."""


class AdminCSSMixin(AdminModelAdmin):
    class Media:
        css = {'all': ('admin/css/custom_admin.css',)}


# ---------- فایل ملکی ----------
class PropertyImageInline(DirectUploadAdminMixin, admin.TabularInline):
    model = PropertyImage
    extra = 3
    fields = ('image', 'caption', 'order')


class PropertyVideoInline(DirectUploadAdminMixin, admin.TabularInline):
    model = PropertyVideo
    extra = 1
    fields = ('video_file', 'video_url', 'poster', 'title', 'order')


@admin.register(Property, site=admin_site)
class PropertyAdmin(AdminModelAdmin):
    list_display = (
        'property_thumbnail', 'title', 'deal_type', 'usage_type', 'property_type', 'city',
        'status', 'is_featured', 'created_at_jalali', 'updated_at_jalali',
    )
    list_display_links = ('title',)
    list_filter = ('status', 'deal_type', 'usage_type', 'property_type', 'province', 'city', 'is_featured')
    search_fields = ('title', 'city', 'neighborhood', 'address', 'description')
    list_editable = ('status',)
    inlines = [PropertyImageInline, PropertyVideoInline]
    readonly_fields = ('slug',)

    fieldsets = (
        ('اطلاعات اصلی', {'fields': ('title', 'status', 'is_featured')}),
        ('دسته‌بندی', {
            'fields': ('deal_type', 'usage_type', 'property_type'),
            'description': 'نوع ملک باید با ترکیب «نوع معامله» و «کاربری» سازگار باشد.'
        }),
        ('موقعیت', {'fields': ('province', 'city', 'neighborhood', 'address')}),
        ('مشخصات', {'fields': ('area', 'bedrooms', 'year_built', 'floor', 'total_floors')}),
        ('ویژگی‌ها و امکانات', {'fields': ('has_elevator', 'has_storage', 'has_parking', 'has_balcony', 'is_ground_floor')}),
        ('قیمت — فروش و پیش‌فروش', {'fields': ('price', 'price_per_meter'), 'classes': ('sale-price-group',)}),
        ('قیمت — اجاره', {'fields': ('deposit', 'rent', 'is_convertible'), 'classes': ('rent-price-group',)}),
        ('تماس و توضیحات', {'fields': ('phone', 'description')}),
        ('بهینه‌سازی موتور جست‌وجو', {
            'fields': ('slug', 'seo_title', 'meta_description'),
            'description': 'در صورت خالی‌بودن عنوان و توضیحات SEO، سایت از اطلاعات واقعی ملک استفاده می‌کند.',
        }),
    )

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        resolver_match = getattr(request, 'resolver_match', None)
        if resolver_match and resolver_match.url_name == 'listings_property_changelist':
            first_image_queryset = PropertyImage.objects.only(
                'id', 'property_id', 'image', 'optimized_image', 'order'
            ).order_by('order', 'id')[:1]
            queryset = queryset.prefetch_related(
                Prefetch(
                    'images',
                    queryset=first_image_queryset,
                    to_attr='_main_image_prefetch',
                )
            )
        return queryset

    @admin.display(description='تاریخ ثبت', ordering='created_at')
    def created_at_jalali(self, obj):
        return format_jalali_date(obj.created_at)

    @admin.display(description='آخرین ویرایش', ordering='updated_at')
    def updated_at_jalali(self, obj):
        return format_jalali_date(obj.updated_at)

    @admin.display(description='تصویر')
    def property_thumbnail(self, obj):
        image = obj.main_image
        if not image:
            return format_html(
                '<span class="property-admin-thumbnail-placeholder" aria-label="بدون تصویر">{}</span>',
                '—',
            )
        return format_html(
            '<img class="property-admin-thumbnail" src="{}" alt="تصویر ملک" loading="lazy">',
            image.url,
        )

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        formfield = super().formfield_for_choice_field(db_field, request, **kwargs)
        if db_field.name == 'status' and formfield is not None:
            classes = formfield.widget.attrs.get('class', '').split()
            if 'property-status-select' not in classes:
                classes.append('property-status-select')
            formfield.widget.attrs['class'] = ' '.join(classes)
        return formfield

    class Media:
        js = ('listings/js/property_admin.js', 'listings/js/direct_s3_upload.js')


# ---------- تنظیمات سایت ----------
@admin.register(SiteSettings, site=admin_site)
class SiteSettingsAdmin(AdminModelAdmin):
    fieldsets = (
        ('برندینگ', {'fields': ('site_name', 'site_description', 'logo')}),
        ('بنر صفحهٔ اصلی', {'fields': ('banner_image', 'banner_title', 'banner_subtitle')}),
        ('دربارهٔ ما', {'fields': ('about_text',)}),
    )

    def changelist_view(self, request, extra_context=None):
        obj = SiteSettings.load()
        return redirect(reverse('admin:listings_sitesettings_change', args=[obj.pk]))

    def has_add_permission(self, request): return False
    def has_delete_permission(self, request, obj=None): return False


# ---------- اطلاعات تماس (مرکب: ContactItem + SocialLink) ----------
class ContactItemInline(admin.TabularInline):
    model = ContactItem
    form = ContactItemAdminForm
    extra = 1
    fields = ('item_type', 'label', 'value', 'link', 'order', 'is_active')

    class Media:
        js = ('admin/js/contact_icon_picker.js',)


class SocialLinkInline(admin.TabularInline):
    model = SocialLink
    extra = 1
    fields = ('platform', 'url', 'order', 'is_active')


@admin.register(ContactPage, site=admin_site)
class ContactPageAdmin(AdminCSSMixin):
    inlines = [ContactItemInline, SocialLinkInline]
    readonly_fields = ('updated_at',)
    fields = ('updated_at',)

    def changelist_view(self, request, extra_context=None):
        obj = ContactPage.load()
        return redirect(reverse('admin:listings_contactpage_change', args=[obj.pk]))

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ---------- تیکت‌ها ----------
@admin.register(Ticket, site=admin_site)
class TicketAdmin(AdminCSSMixin):

    list_display = ('view_button', 'subject', 'name', 'phone', 'status_badge', 'created_at')
    list_display_links = None
    list_filter = ('status', 'created_at')
    search_fields = ('name', 'phone', 'email', 'subject', 'message')
    readonly_fields = ('name', 'phone', 'email', 'subject', 'message', 'created_at')
    date_hierarchy = 'created_at'
    fieldsets = (
        ('اطلاعات تیکت', {'fields': ('name', 'phone', 'email', 'subject', 'message', 'created_at')}),
        ('مدیریت', {'fields': ('status', 'admin_note')}),
    )

    def has_add_permission(self, request):
        return False

    @admin.display(description='مشاهده')
    def view_button(self, obj):
        return format_html(
            '<a href="{}" class="btn-view-ticket">مشاهده</a>',
            reverse('admin:listings_ticket_change', args=[obj.pk])
        )

    @admin.display(description='وضعیت')
    def status_badge(self, obj):
        return format_html(
            '<span class="custom-badge status-{}">{}</span>',
            obj.status,
            obj.get_status_display()
        )


# ---------- لاگ‌های سیستم ----------
@admin.register(LogEntry, site=admin_site)
class LogEntryAdmin(AdminCSSMixin):
    list_display = ('action_time', 'user', 'content_type', 'object_repr', 'action_flag_display', 'short_message')
    list_filter = ('action_flag', 'content_type', 'action_time')
    search_fields = ('object_repr', 'change_message')
    date_hierarchy = 'action_time'
    list_per_page = 100
    actions = ['delete_old_logs', 'delete_selected_logs']

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in LogEntry._meta.fields]

    # Log entries are read-only; deletion is limited to users with the
    # standard admin.delete_logentry permission.
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False

    def log_deletion(self, request, object, object_repr): return
    def log_addition(self, request, object, object_repr): return
    def log_change(self, request, object, message): return

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop('delete_selected', None)
        return actions

    @admin.action(description='حذف لاگ‌های قدیمی‌تر از ۳۰ روز', permissions=['delete'])
    def delete_old_logs(self, request, queryset):
        cutoff = timezone.now() - timedelta(days=30)
        deleted, _ = LogEntry.objects.filter(action_time__lt=cutoff).delete()
        self.message_user(request, f'{deleted} لاگ قدیمی حذف شد.', level='success')

    @admin.action(description='حذف لاگ‌های انتخاب‌شده', permissions=['delete'])
    def delete_selected_logs(self, request, queryset):
        count = queryset.count()
        queryset.delete()
        self.message_user(request, f'{count} لاگ حذف شد.', level='success')

    @admin.display(description='عملیات')
    def action_flag_display(self, obj):
        mapping = {
            1: ('add', 'افزودن'),
            2: ('change', 'ویرایش'),
            3: ('delete', 'حذف'),
        }
        css, label = mapping.get(obj.action_flag, ('change', '—'))
        return format_html('<span class="custom-badge action-{}">{}</span>', css, label)

    @admin.display(description='توضیح')
    def short_message(self, obj):
        msg = (obj.change_message or '').strip()
        if not msg:
            return '—'
        return msg[:80] + ('…' if len(msg) > 80 else '')


# ---------- جلسات ----------
@admin.register(Session, site=admin_site)
class SessionAdmin(AdminModelAdmin):
    list_display = ('session_key', 'expire_date', 'is_expired')
    date_hierarchy = 'expire_date'
    list_per_page = 100
    actions = ['delete_expired_sessions']

    def get_readonly_fields(self, request, obj=None):
        return ('session_key', 'expire_date')

    def get_exclude(self, request, obj=None):
        return ('session_data',)

    # Sessions are read-only; the section checkbox grants view/delete access.
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False

    @admin.action(description='حذف جلسات منقضی‌شده', permissions=['delete'])
    def delete_expired_sessions(self, request, queryset):
        deleted, _ = Session.objects.filter(expire_date__lt=timezone.now()).delete()
        self.message_user(request, f'{deleted} جلسهٔ منقضی حذف شد.', level='success')

    @admin.display(boolean=True, description='منقضی شده')
    def is_expired(self, obj):
        return obj.expire_date < timezone.now()


# ---------- مدیریت مدیران ----------
class UserAdmin(AdminMessageMixin, BaseUserAdmin):
    """Manage non-superuser staff accounts; only superusers may enter here."""

    form = ManagerChangeForm
    add_form = ManagerCreationForm
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("دسترسی به بخش‌ها", {"fields": SECTION_PERMISSION_FIELDS}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("username", "password1", "password2"),
        }),
        ("دسترسی به بخش‌ها", {"fields": SECTION_PERMISSION_FIELDS}),
    )
    readonly_fields = ("password",)
    list_display = ("username", "is_active")
    list_display_links = ("username",)
    search_fields = ("username",)
    ordering = ("username",)
    list_filter = ()

    def get_queryset(self, request):
        # This area lists manager accounts only, never superuser/root accounts
        # or ordinary public users.
        return super().get_queryset(request).filter(
            is_staff=True,
            is_superuser=False,
        )

    def save_model(self, request, obj, form, change):
        # Every account created here is an admin staff account, never a superuser.
        obj.is_staff = True
        obj.is_superuser = False
        super().save_model(request, obj, form, change)

        # The checkboxes are the only source of manager permissions.
        # Remove any legacy/group-based grants to avoid hidden extra access.
        obj.groups.clear()
        obj.user_permissions.set(
            permissions_for_sections({
                field_name: form.cleaned_data.get(field_name, False)
                for field_name in SECTION_PERMISSION_FIELDS
            })
        )

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser and (
            obj is None or not obj.is_superuser
        )

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and (
            obj is None or not obj.is_superuser
        )

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and (
            obj is None or not obj.is_superuser
        )


try:
    admin_site.unregister(User)
except admin.sites.NotRegistered:
    pass
admin_site.register(User, UserAdmin)
