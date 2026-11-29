from datetime import date, datetime, timezone as datetime_timezone
from io import BytesIO, StringIO
from pathlib import Path
import sqlite3
import tempfile

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse
from unittest.mock import patch

from PIL import Image

from .context_processors import site_context
from .forms import TicketForm
from .models import ContactItem, ContactPage, Property, PropertyImage, PropertyVideo, SiteSettings, SocialLink, Ticket
from .utils.dates import days_since, format_jalali_date


class PropertyDatabaseConstraintTests(TestCase):
    def setUp(self):
        self.property_values = {
            "title": "ملک برای آزمون محدودیت دیتابیس",
            "deal_type": Property.DEAL_SALE,
            "usage_type": Property.USAGE_RESIDENTIAL,
            "property_type": Property.PT_APARTMENT,
        }

    def test_database_rejects_negative_property_prices(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Property.objects.create(**self.property_values, price=-1)

    def test_database_rejects_invalid_property_category_combinations(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Property.objects.create(
                    **{
                        **self.property_values,
                        "deal_type": Property.DEAL_RENT,
                        "property_type": Property.PT_OFFICE,
                    }
                )

    def test_database_rejects_video_records_without_exactly_one_source(self):
        prop = Property.objects.create(**self.property_values)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PropertyVideo.objects.create(property=prop)


class PropertyModelTests(TestCase):
    def test_valid_residential_sale_combination(self):
        prop = Property(
            title="آپارتمان نمونه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
        )
        prop.full_clean()

    def test_invalid_property_category_combination_is_rejected(self):
        prop = Property(
            title="دفتر اداری",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_OFFICE,
        )
        with self.assertRaises(ValidationError):
            prop.full_clean()


class PropertyListViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for index in range(13):
            Property.objects.create(
                title=f"ملک آزمایشی {index}",
                deal_type=Property.DEAL_SALE,
                usage_type=Property.USAGE_RESIDENTIAL,
                property_type=Property.PT_APARTMENT,
                city="تهران" if index < 4 else "کرج",
                area=80 + index,
                status=Property.STATUS_ACTIVE,
            )

        Property.objects.create(
            title="ملک فروخته‌شده",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            city="تهران",
            area=100,
            status=Property.STATUS_SOLD,
        )

    def test_only_active_properties_are_listed(self):
        response = self.client.get(reverse("listings:list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 13)
        self.assertNotContains(response, "ملک فروخته‌شده")

    def test_homepage_has_right_sidebar_and_four_collapsed_search_groups(self):
        response = self.client.get(reverse("listings:list"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('class="property-page-layout"', content)
        self.assertIn('home-main-container', content)
        self.assertIn('class="property-search-sidebar"', content)
        self.assertEqual(content.count('<details class="search-accordion-section'), 4)
        detail_tags = [part.split(">", 1)[0] for part in content.split("<details")[1:]]
        self.assertTrue(all(" open" not in tag for tag in detail_tags))

    def test_homepage_uses_two_column_horizontal_property_card_grid(self):
        Property.objects.create(
            title="فایل با کارت افقی",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_ACTIVE,
        )
        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="property-grid"')
        self.assertContains(response, 'class="property-card property-card-horizontal"')
        self.assertContains(response, 'class="property-cover-wrap"')

    def test_admin_configured_homepage_banner_image_is_rendered_before_search(self):
        SiteSettings.objects.update_or_create(
            pk=1,
            defaults={
                "site_name": "املاک آزمایشی",
                "banner_image": "site/banners/home-test.jpg",
                "banner_title": "بنر آزمایشی",
                "banner_subtitle": "زیرعنوان بنر",
            },
        )
        response = self.client.get(reverse("listings:list"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('src="/media/site/banners/home-test.jpg"', content)
        self.assertLess(content.index('class="home-banner"'), content.index('class="property-search-panel"'))

    def test_listing_is_paginated(self):
        response = self.client.get(reverse("listings:list"), {"page": "2"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].number, 2)
        self.assertEqual(len(response.context["properties"]), 1)

    def test_first_row_property_images_are_eager_and_later_images_are_lazy(self):
        properties = []
        for index in range(3):
            prop = Property.objects.create(
                title=f"تصویر اولویت {index}",
                deal_type=Property.DEAL_SALE,
                usage_type=Property.USAGE_RESIDENTIAL,
                property_type=Property.PT_APARTMENT,
                status=Property.STATUS_ACTIVE,
            )
            PropertyImage.objects.create(
                property=prop,
                image=f"properties/images/priority-{index}.jpg",
                order=0,
            )
            properties.append(prop)

        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        image_tags = [
            "<img" + segment.split(">", 1)[0] + ">"
            for segment in html.split("<img")[1:]
            if 'class="property-cover"' in segment.split(">", 1)[0]
        ]
        self.assertGreaterEqual(len(image_tags), 3)
        for image_tag in image_tags[:2]:
            self.assertIn('loading="eager"', image_tag)
            self.assertIn('fetchpriority="high"', image_tag)
        self.assertIn('loading="lazy"', image_tags[2])
        self.assertNotIn("fetchpriority", image_tags[2])

    def test_listing_prefetches_only_first_image_and_defers_long_text_fields(self):
        prop = Property.objects.create(
            title="ملک دارای چند تصویر",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_ACTIVE,
        )
        PropertyImage.objects.create(
            property=prop,
            image="properties/images/second.jpg",
            order=2,
        )
        PropertyImage.objects.create(
            property=prop,
            image="properties/images/first.jpg",
            order=1,
        )

        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        listed_property = next(
            item for item in response.context["properties"] if item.pk == prop.pk
        )
        self.assertEqual(len(listed_property._main_image_prefetch), 1)
        self.assertEqual(
            listed_property.main_image.name,
            "properties/images/first.jpg",
        )
        self.assertIn("address", listed_property.get_deferred_fields())
        self.assertIn("description", listed_property.get_deferred_fields())

    def test_property_prices_use_persian_digits_and_three_digit_grouping(self):
        Property.objects.create(
            title="ملک فروشی با قیمت نمونه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=1_234_567_890,
            price_per_meter=12_345_678,
            status=Property.STATUS_ACTIVE,
        )
        Property.objects.create(
            title="ملک اجاره‌ای با قیمت نمونه",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            deposit=987_654_321,
            rent=45_678_900,
            status=Property.STATUS_ACTIVE,
        )

        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "۱٬۲۳۴٬۵۶۷٬۸۹۰")
        self.assertContains(response, "۱۲٬۳۴۵٬۶۷۸")
        self.assertContains(response, "۹۸۷٬۶۵۴٬۳۲۱")
        self.assertContains(response, "۴۵٬۶۷۸٬۹۰۰")
        self.assertContains(response, "تومان")

    def test_area_and_city_filters_can_be_combined(self):
        response = self.client.get(
            reverse("listings:list"),
            {"city": "تهران", "min_area": "82", "max_area": "84"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 2)


class AdvancedPropertySearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Property.objects.create(
            title="آپارتمان مدرن زعفرانیه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="تهران",
            neighborhood="زعفرانیه",
            price=4_000_000_000,
            bedrooms=3,
            has_parking=True,
            has_elevator=True,
            status=Property.STATUS_ACTIVE,
        )
        Property.objects.create(
            title="آپارتمان اقتصادی",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="البرز",
            city="کرج",
            neighborhood="گوهردشت",
            price=2_000_000_000,
            bedrooms=2,
            status=Property.STATUS_ACTIVE,
        )
        Property.objects.create(
            title="واحد اجاره‌ای مرکز شهر",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="تهران",
            neighborhood="مرکز شهر",
            deposit=500_000_000,
            rent=15_000_000,
            bedrooms=2,
            has_storage=True,
            status=Property.STATUS_ACTIVE,
        )
        Property.objects.create(
            title="واحد اجاره‌ای با ودیعه کمتر",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="تهران",
            neighborhood="نارمک",
            deposit=250_000_000,
            rent=20_000_000,
            bedrooms=1,
            status=Property.STATUS_ACTIVE,
        )

    def test_sale_price_range_filters_total_sale_price(self):
        response = self.client.get(
            reverse("listings:list"),
            {"deal_type": "sale", "price_min": "3,000,000,000", "price_max": "5,000,000,000"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, "آپارتمان مدرن زعفرانیه")

    def test_rent_filters_deposit_and_monthly_rent_separately(self):
        response = self.client.get(
            reverse("listings:list"),
            {
                "deal_type": "rent",
                "deposit_min": "400000000",
                "rent_max": "16000000",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, "واحد اجاره‌ای مرکز شهر")

    def test_search_matches_multiple_words_across_location_fields(self):
        response = self.client.get(
            reverse("listings:list"),
            {"q": "تهران زعفرانیه"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, "آپارتمان مدرن زعفرانیه")

    def test_bedroom_and_amenity_filters_can_be_combined(self):
        response = self.client.get(
            reverse("listings:list"),
            {"bedrooms": "3", "has_parking": "1", "has_elevator": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)

    def test_invalid_numeric_values_are_ignored_safely(self):
        response = self.client.get(
            reverse("listings:list"),
            {"deal_type": "sale", "price_min": "not-a-number"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 2)


class TicketFormTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_valid_ticket_is_saved(self):
        response = self.client.post(
            reverse("listings:contact"),
            {
                "name": "کاربر آزمایشی",
                "phone": "09120000000",
                "email": "test@example.com",
                "subject": "درخواست اطلاعات",
                "message": "لطفاً با من تماس بگیرید.",
                "website": "",
            },
        )
        self.assertRedirects(response, reverse("listings:contact"))
        self.assertEqual(Ticket.objects.count(), 1)

    def test_valid_ticket_submissions_are_rate_limited_per_client(self):
        payload = {
            "name": "کاربر آزمایشی",
            "phone": "09120000000",
            "email": "test@example.com",
            "subject": "درخواست اطلاعات",
            "message": "لطفاً با من تماس بگیرید.",
            "website": "",
        }
        with override_settings(
            CONTACT_SUBMISSION_LIMIT=1,
            CONTACT_SUBMISSION_WINDOW_SECONDS=300,
        ):
            first_response = self.client.post(reverse("listings:contact"), payload)
            second_response = self.client.post(reverse("listings:contact"), payload)

        self.assertRedirects(first_response, reverse("listings:contact"))
        self.assertEqual(second_response.status_code, 429)
        self.assertEqual(second_response["Retry-After"], "300")
        self.assertEqual(Ticket.objects.count(), 1)

    def test_invalid_email_is_rejected(self):
        form = TicketForm(
            data={
                "name": "کاربر آزمایشی",
                "phone": "09120000000",
                "email": "not-an-email",
                "subject": "موضوع",
                "message": "پیام",
                "website": "",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_honeypot_submission_is_discarded(self):
        response = self.client.post(
            reverse("listings:contact"),
            {
                "name": "Bot",
                "phone": "000",
                "email": "",
                "subject": "Spam",
                "message": "Spam",
                "website": "filled-by-bot",
            },
        )
        self.assertRedirects(response, reverse("listings:contact"))
        self.assertEqual(Ticket.objects.count(), 0)



class ManagerAdminTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(
            username="rootadmin",
            email="root@example.com",
            password="Root-Test-Password-2026!",
        )
        self.client.force_login(self.root)

    def test_manager_add_form_only_shows_login_and_section_checkboxes(self):
        response = self.client.get(reverse("admin:auth_user_add"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="username"')
        self.assertContains(response, 'name="password1"')
        self.assertContains(response, 'name="password2"')
        self.assertContains(response, 'name="can_manage_properties"')
        self.assertContains(response, 'name="can_manage_contact"')
        self.assertNotContains(response, 'name="email"')
        self.assertNotContains(response, 'name="first_name"')
        self.assertNotContains(response, 'name="groups"')
        self.assertNotContains(response, 'name="user_permissions"')
        self.assertNotContains(response, 'name="is_superuser"')

    def test_create_manager_assigns_only_selected_section_permissions(self):
        response = self.client.post(
            reverse("admin:auth_user_add"),
            {
                "username": "propertymanager",
                "password1": "Unique-Manager-Password-2026!",
                "password2": "Unique-Manager-Password-2026!",
                "is_superuser": "on",
                "can_manage_properties": "on",
            },
        )
        self.assertEqual(response.status_code, 302)

        manager = User.objects.get(username="propertymanager")
        self.assertTrue(manager.is_staff)
        self.assertTrue(manager.is_active)
        self.assertFalse(manager.is_superuser)
        self.assertTrue(manager.has_perm("listings.view_property"))
        self.assertTrue(manager.has_perm("listings.add_propertyimage"))
        self.assertTrue(manager.has_perm("listings.change_propertyvideo"))
        self.assertFalse(manager.has_perm("listings.view_ticket"))
        self.assertFalse(manager.groups.exists())

    def test_editing_manager_replaces_permissions_from_checkboxes(self):
        manager = User.objects.create_user(
            username="editablemanager",
            password="Existing-Manager-Password-2026!",
            is_staff=True,
        )
        property_permission = Permission.objects.get_by_natural_key(
            "view_property", "listings", "property"
        )
        manager.user_permissions.add(property_permission)

        response = self.client.post(
            reverse("admin:auth_user_change", args=[manager.pk]),
            {
                "username": "editablemanager",
                "can_manage_tickets": "on",
            },
        )
        self.assertEqual(response.status_code, 302)

        manager.refresh_from_db()
        self.assertTrue(manager.has_perm("listings.view_ticket"))
        self.assertTrue(manager.has_perm("listings.change_ticket"))
        self.assertFalse(manager.has_perm("listings.view_property"))

    def test_manager_can_be_deleted_from_manager_list(self):
        manager = User.objects.create_user(
            username="deleteme",
            password="Delete-Manager-Password-2026!",
            is_staff=True,
        )
        response = self.client.post(
            reverse("admin:auth_user_delete", args=[manager.pk]),
            {"post": "yes"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(pk=manager.pk).exists())

    def test_view_only_session_access_does_not_offer_delete_action(self):
        manager = User.objects.create_user(
            username="sessionviewer",
            password="Session-Viewer-Password-2026!",
            is_staff=True,
        )
        view_permission = Permission.objects.get_by_natural_key(
            "view_session", "sessions", "session"
        )
        manager.user_permissions.add(view_permission)
        self.client.force_login(manager)

        response = self.client.get(reverse("admin:sessions_session_changelist"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'value="delete_expired_sessions"')

    def test_superuser_is_not_listed_as_a_manager(self):
        response = self.client.get(reverse("admin:auth_user_changelist"))
        self.assertEqual(response.status_code, 200)
        listed_usernames = [
            user.username for user in response.context["cl"].result_list
        ]
        self.assertNotIn("rootadmin", listed_usernames)

    def test_manager_permissions_control_direct_admin_urls_and_menu(self):
        manager = User.objects.create_user(
            username="limitedmanager",
            password="Limited-Manager-Password-2026!",
            is_staff=True,
        )
        property_permissions = Permission.objects.filter(
            content_type__app_label="listings",
            content_type__model="property",
        )
        manager.user_permissions.add(*property_permissions)

        self.client.force_login(manager)
        allowed = self.client.get(reverse("admin:listings_property_changelist"))
        denied = self.client.get(reverse("admin:listings_ticket_changelist"))
        user_admin_denied = self.client.get(reverse("admin:auth_user_changelist"))
        index = self.client.get(reverse("admin:index"))

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(user_admin_denied.status_code, 403)
        self.assertContains(index, "فایل‌های ملکی")
        self.assertNotContains(index, "تیکت‌ها")
        self.assertNotContains(index, "مدیریت مدیران")



class OwnerAccountTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="rootowner",
            email="root@example.com",
            password="Root-Test-Password-2026!",
        )
        self.client.force_login(self.owner)

    def test_owner_can_open_account_settings_and_password_change(self):
        response = self.client.get(reverse("owner_account"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="username"')
        self.assertContains(response, 'name="email"')
        self.assertNotContains(response, 'name="first_name"')
        self.assertNotContains(response, 'name="last_name"')
        self.assertContains(response, reverse("admin:password_change"))
        self.assertContains(response, 'class="button button-primary"')

    def test_owner_can_update_username_and_email_without_changing_other_account_data(self):
        self.owner.first_name = "Existing"
        self.owner.last_name = "Owner Name"
        self.owner.save(update_fields=["first_name", "last_name"])

        response = self.client.post(
            reverse("owner_account"),
            {
                "username": "siteowner",
                "email": "owner@example.com",
                "first_name": "Should Not Be Saved",
                "last_name": "Should Not Be Saved",
                "is_superuser": "",
                "is_staff": "",
            },
        )
        self.assertRedirects(response, reverse("owner_account"))

        self.owner.refresh_from_db()
        self.assertEqual(self.owner.username, "siteowner")
        self.assertEqual(self.owner.email, "owner@example.com")
        self.assertEqual(self.owner.first_name, "Existing")
        self.assertEqual(self.owner.last_name, "Owner Name")
        self.assertTrue(self.owner.is_superuser)
        self.assertTrue(self.owner.is_staff)

    def test_regular_staff_manager_cannot_open_owner_account_settings(self):
        manager = User.objects.create_user(
            username="ordinarymanager",
            password="Manager-Test-Password-2026!",
            is_staff=True,
        )
        self.client.force_login(manager)
        response = self.client.get(reverse("owner_account"))
        self.assertEqual(response.status_code, 403)

    def test_owner_can_use_django_password_change_view(self):
        response = self.client.get(reverse("admin:password_change"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="old_password"')



class AdminPresentationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="adminpresentation",
            email="adminpresentation@example.com",
            password="Admin-Presentation-Password-2026!",
        )
        self.client.force_login(self.owner)

    def test_property_changelist_has_last_edited_column_and_status_widget_class(self):
        prop = Property.objects.create(
            title="فایل جهت بررسی پنل",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            city="تهران",
        )
        PropertyImage.objects.create(
            property=prop,
            image="properties/images/admin-thumbnail.jpg",
            order=0,
        )
        response = self.client.get(reverse("admin:listings_property_changelist"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "آخرین ویرایش")
        self.assertContains(response, 'property-status-select')
        self.assertContains(response, 'class="property-admin-thumbnail"')
        self.assertContains(response, '/media/properties/images/admin-thumbnail.jpg')
        content = response.content.decode()
        displayed_columns = list(response.context["cl"].list_display)
        self.assertLess(
            displayed_columns.index("property_thumbnail"),
            displayed_columns.index("title"),
        )
        # The changelist must load the JS that colors its editable status field.
        self.assertContains(response, "listings/js/property_admin.js")

    def test_property_change_form_does_not_prefetch_images_already_loaded_by_inline(self):
        prop = Property.objects.create(
            title="ملک فرم ویرایش",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
        )
        PropertyImage.objects.create(
            property=prop,
            image="properties/images/edit-inline.jpg",
            order=0,
        )

        response = self.client.get(
            reverse("admin:listings_property_change", args=[prop.pk])
        )

        self.assertEqual(response.status_code, 200)
        original = response.context["original"]
        self.assertNotIn(
            "images",
            getattr(original, "_prefetched_objects_cache", {}),
        )

    def test_changelist_filters_are_above_the_table_and_collapsed(self):
        response = self.client.get(reverse("admin:listings_property_changelist"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertLess(content.index('id="changelist-filter"'), content.index('id="changelist"'))
        filter_panel = content.split('id="changelist-filter"', 1)[1].split('</search>', 1)[0]
        self.assertIn("<details data-filter-title=", filter_panel)
        detail_tags = [part.split(">", 1)[0] for part in filter_panel.split("<details")[1:]]
        self.assertTrue(all(" open" not in tag for tag in detail_tags))

    def test_sidebar_section_titles_are_plain_text_not_links(self):
        response = self.client.get(reverse("admin:listings_property_changelist"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('<span class="section">فایل‌های ملکی</span>', content)
        self.assertNotIn('<a href="" class="section">فایل‌های ملکی</a>', content)


class EnhancedPropertySearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Property.objects.create(
            title="آپارتمان مناسب زعفرانیه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="کرج",
            neighborhood="زعفرانیه",
            area=120,
            bedrooms=3,
            price=3_500_000_000,
            status=Property.STATUS_ACTIVE,
        )
        Property.objects.create(
            title="واحد اجاره‌ای مرکز شهر",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="تهران",
            area=85,
            bedrooms=2,
            deposit=400_000_000,
            rent=18_000_000,
            status=Property.STATUS_ACTIVE,
        )

    def test_search_normalizes_arabic_letters_and_punctuation(self):
        response = self.client.get(
            reverse("listings:list"),
            {"q": "كرج، زعفرانيه"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, "آپارتمان مناسب زعفرانیه")

    def test_numeric_search_term_can_match_exact_area(self):
        response = self.client.get(
            reverse("listings:list"),
            {"q": "زعفرانیه ۱۲۰"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)

    def test_area_range_filters_are_visible_and_combined(self):
        response = self.client.get(
            reverse("listings:list"),
            {"min_area": "۱۰۰", "max_area": "۱۳۰"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, 'name="min_area"')
        self.assertContains(response, 'name="max_area"')

    def test_price_sort_without_deal_type_falls_back_to_newest(self):
        response = self.client.get(
            reverse("listings:list"),
            {"sort": "price_asc"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sort"], "newest")
        self.assertEqual(response.context["count"], 2)


class PropertyDetailNumberTests(TestCase):
    def test_detail_page_formats_sale_and_rental_money_in_persian(self):
        sale = Property.objects.create(
            title="فایل فروش برای جزئیات",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=1_234_567_890,
            price_per_meter=12_345_678,
            status=Property.STATUS_ACTIVE,
        )
        rent = Property.objects.create(
            title="فایل اجاره برای جزئیات",
            deal_type=Property.DEAL_RENT,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            deposit=987_654_321,
            rent=45_678_900,
            status=Property.STATUS_ACTIVE,
        )

        sale_response = self.client.get(reverse("listings:detail", args=[sale.pk]))
        rent_response = self.client.get(reverse("listings:detail", args=[rent.pk]))

        self.assertEqual(sale_response.status_code, 200)
        self.assertEqual(rent_response.status_code, 200)
        self.assertContains(sale_response, "۱٬۲۳۴٬۵۶۷٬۸۹۰")
        self.assertContains(sale_response, "۱۲٬۳۴۵٬۶۷۸")
        self.assertContains(sale_response, "تومان")
        self.assertContains(rent_response, "۹۸۷٬۶۵۴٬۳۲۱")
        self.assertContains(rent_response, "۴۵٬۶۷۸٬۹۰۰")
        self.assertContains(rent_response, "تومان")
        self.assertContains(sale_response, "js/main.js")
        self.assertContains(rent_response, "js/main.js")



class ContactManagementInterfaceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="contactowner",
            email="contactowner@example.com",
            password="Contact-Owner-Password-2026!",
        )
        self.client.force_login(self.owner)

    def test_contact_admin_renders_local_visual_icon_selector(self):
        response = self.client.get(
            reverse("admin:listings_contactpage_changelist"),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "contact_icon_picker.js")
        self.assertContains(response, "contact-icon-select")
        self.assertContains(response, "data-icon-sprite")
        self.assertContains(response, 'data-icon="headset"')
        self.assertContains(response, "تقویم و زمان مراجعه")

    def test_contact_item_icon_choices_include_varied_contact_categories(self):
        choices = dict(ContactItem.TYPE_CHOICES)
        for value in ("phone", "mobile", "email", "address", "website", "map", "support", "headset", "video"):
            self.assertIn(value, choices)

    def test_social_platform_choices_include_requested_local_messengers(self):
        choices = dict(SocialLink.PLATFORM_CHOICES)
        self.assertEqual(choices["eitaa"], "ایتا")
        self.assertEqual(choices["soroush"], "سروش")
        self.assertEqual(choices["bale"], "بله")
        self.assertEqual(choices["rubika"], "روبیکا")
        self.assertEqual(choices["shad"], "شاد")


class PropertyMediaGalleryTests(TestCase):
    def setUp(self):
        self.property = Property.objects.create(
            title="آپارتمان دارای رسانه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_ACTIVE,
        )

    def test_gallery_renders_navigation_accessibility_and_local_video_controls(self):
        PropertyImage.objects.create(
            property=self.property,
            image="properties/images/gallery-test.jpg",
            caption="نمای پذیرایی",
        )
        PropertyVideo.objects.create(
            property=self.property,
            video_file="properties/videos/tour-test.mp4",
            poster="properties/video_posters/tour-poster.jpg",
            title="بازدید ویدئویی",
        )
        response = self.client.get(reverse("listings:detail", args=[self.property.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-property-gallery")
        self.assertContains(response, "data-gallery-prev")
        self.assertContains(response, "data-gallery-next")
        self.assertContains(response, "data-gallery-fullscreen")
        self.assertContains(response, 'role="tablist"')
        self.assertContains(response, 'aria-roledescription="carousel"')
        self.assertContains(response, 'controls playsinline preload="none"')
        self.assertContains(response, 'src="/media/properties/images/gallery-test.jpg" fetchpriority="high"')
        self.assertContains(response, 'data-src="/media/properties/videos/tour-test.mp4"')
        self.assertContains(response, "بازدید ویدئویی")
        self.assertNotContains(response, '<h2 class="gallery-title">تصاویر و ویدئوها</h2>')
        self.assertNotContains(response, "گالری رسانه")
        self.assertNotContains(response, "برای جابه‌جایی، از بندانگشتی‌ها یا دکمه‌های جهت‌نما استفاده کنید.")
        self.assertNotContains(response, "برای نمایش، انتخاب کنید")

    def test_gallery_embeds_recognized_video_provider_and_does_not_trust_similar_hosts(self):
        PropertyVideo.objects.create(
            property=self.property,
            video_url="https://www.youtube.com/watch?v=abc123xyz90",
            title="ویدئوی یوتیوب",
        )
        PropertyVideo.objects.create(
            property=self.property,
            video_url="https://youtube.com.evil.example/watch?v=abc123xyz90",
            title="پیوند خارجی",
        )
        response = self.client.get(reverse("listings:detail", args=[self.property.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'src="https://www.youtube-nocookie.com/embed/abc123xyz90?enablejsapi=1"')
        self.assertContains(response, 'href="https://youtube.com.evil.example/watch?v=abc123xyz90"')
        self.assertContains(response, "بازکردن ویدئو")
        self.assertEqual(response.content.decode().count("<iframe"), 1)


class PublicAssetPerformanceTests(TestCase):
    def test_public_layout_does_not_load_unused_bootstrap_javascript(self):
        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "bootstrap.bundle.min.js")
        self.assertContains(response, "js/main.js")


class SiteContextPerformanceTests(TestCase):
    def test_admin_requests_skip_public_settings_queries(self):
        request = RequestFactory().get("/admin/")

        with self.assertNumQueries(0):
            context = site_context(request)

        self.assertEqual(context, {})

    def test_non_contact_public_pages_only_read_site_settings(self):
        SiteSettings.objects.create(site_name="املاک تست")
        request = RequestFactory().get("/")

        with self.assertNumQueries(1):
            context = site_context(request)

        self.assertEqual(context["site_settings"].site_name, "املاک تست")
        self.assertEqual(context["contact_items"], ())
        self.assertEqual(context["social_links"], ())

    def test_contact_records_are_loaded_only_for_the_contact_route(self):
        SiteSettings.objects.create(site_name="املاک تست")
        contact_page = ContactPage.load()
        ContactItem.objects.create(
            contact_page=contact_page,
            item_type="phone",
            label="تلفن تست",
            value="۰۲۱۱۲۳۴۵۶۷۸",
        )
        SocialLink.objects.create(
            contact_page=contact_page,
            platform="telegram",
            url="https://t.me/example",
        )
        request = RequestFactory().get("/contact/")
        request.resolver_match = resolve("/contact/")

        # The processor reads only the site settings row. Contact querysets
        # remain lazy until the contact template actually iterates them.
        with self.assertNumQueries(1):
            context = site_context(request)

        with self.assertNumQueries(1):
            contact_items = list(context["contact_items"])
        with self.assertNumQueries(1):
            social_links = list(context["social_links"])

        self.assertTrue(any(item.label == "تلفن تست" for item in contact_items))
        self.assertTrue(any(link.platform == "telegram" for link in social_links))


class PersistentDataMigrationCommandTests(TestCase):
    @staticmethod
    def create_sqlite_database(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path))
        try:
            connection.execute("CREATE TABLE migration_probe (value TEXT NOT NULL)")
            connection.execute("INSERT INTO migration_probe (value) VALUES (?)", [value])
            connection.commit()
        finally:
            connection.close()

    def test_copies_legacy_database_and_media_without_deleting_sources(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            legacy_media = root / "media"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            target_media = root / "persistent" / "media"

            self.create_sqlite_database(legacy_database, "legacy-record")
            media_file = legacy_media / "properties" / "images" / "legacy.jpg"
            media_file.parent.mkdir(parents=True)
            media_file.write_bytes(b"legacy-image-content")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            output = StringIO()
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                call_command("migrate_persistent_data", stdout=output)

            self.assertTrue(target_database.is_file())
            self.assertTrue(legacy_database.is_file())
            self.assertEqual(
                (target_media / "properties" / "images" / "legacy.jpg").read_bytes(),
                b"legacy-image-content",
            )
            self.assertEqual(media_file.read_bytes(), b"legacy-image-content")

            copied_connection = sqlite3.connect(str(target_database))
            try:
                copied_value = copied_connection.execute(
                    "SELECT value FROM migration_probe"
                ).fetchone()[0]
                integrity = copied_connection.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                copied_connection.close()

            self.assertEqual(copied_value, "legacy-record")
            self.assertEqual(integrity, "ok")
            self.assertIn("Original database and media files were kept", output.getvalue())

    def test_refuses_to_overwrite_an_existing_destination_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            self.create_sqlite_database(legacy_database, "legacy-record")
            self.create_sqlite_database(target_database, "existing-record")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=root / "persistent" / "media",
            ):
                with self.assertRaisesMessage(CommandError, "Destination database already exists"):
                    call_command("migrate_persistent_data", stdout=StringIO())

            connection = sqlite3.connect(str(target_database))
            try:
                value = connection.execute(
                    "SELECT value FROM migration_probe"
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(value, "existing-record")
            self.assertTrue(legacy_database.is_file())

    def test_refuses_to_merge_into_a_nonempty_media_destination(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_media = root / "media"
            target_media = root / "persistent" / "media"
            legacy_file = legacy_media / "legacy.jpg"
            legacy_file.parent.mkdir(parents=True)
            legacy_file.write_bytes(b"legacy")
            existing_file = target_media / "existing.jpg"
            existing_file.parent.mkdir(parents=True)
            existing_file.write_bytes(b"existing")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": root / "persistent" / "database" / "db.sqlite3",
                }
            }
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                with self.assertRaisesMessage(CommandError, "Destination media directory is not empty"):
                    call_command("migrate_persistent_data", stdout=StringIO())

            self.assertEqual(existing_file.read_bytes(), b"existing")
            self.assertEqual(legacy_file.read_bytes(), b"legacy")
            self.assertFalse((target_media / "legacy.jpg").exists())

    def test_dry_run_does_not_create_or_modify_destination_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            legacy_database = root / "db.sqlite3"
            legacy_media_file = root / "media" / "legacy.jpg"
            target_database = root / "persistent" / "database" / "db.sqlite3"
            target_media = root / "persistent" / "media"
            self.create_sqlite_database(legacy_database, "legacy-record")
            legacy_media_file.parent.mkdir(parents=True)
            legacy_media_file.write_bytes(b"legacy")

            database_settings = {
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": target_database,
                }
            }
            output = StringIO()
            with override_settings(
                BASE_DIR=root,
                DATABASES=database_settings,
                MEDIA_ROOT=target_media,
            ):
                call_command("migrate_persistent_data", dry_run=True, stdout=output)

            self.assertFalse(target_database.exists())
            self.assertFalse(target_media.exists())
            self.assertTrue(legacy_database.exists())
            self.assertTrue(legacy_media_file.exists())
            self.assertIn("Dry run complete", output.getvalue())


class JalaliDateUtilityTests(SimpleTestCase):
    def test_formats_gregorian_date_as_jalali_with_persian_digits(self):
        self.assertEqual(
            format_jalali_date(date(2025, 3, 21)),
            "۰۱ فروردین ۱۴۰۴",
        )

    def test_converts_aware_datetime_to_active_timezone_before_formatting(self):
        # 20:30 UTC is already 00:00 on the next calendar day in Tehran.
        value = datetime(2025, 3, 20, 20, 30, tzinfo=datetime_timezone.utc)
        self.assertEqual(
            format_jalali_date(value),
            "۰۱ فروردین ۱۴۰۴",
        )

    def test_days_since_uses_local_calendar_days_not_elapsed_24_hour_periods(self):
        value = datetime(2025, 3, 20, 20, 30, tzinfo=datetime_timezone.utc)
        self.assertEqual(days_since(value, today=date(2025, 3, 22)), 1)

    def test_future_date_never_produces_negative_age(self):
        self.assertEqual(days_since(date(2025, 3, 23), today=date(2025, 3, 22)), 0)


class PropertyPublicationDateTests(TestCase):
    def create_property(self, **extra_fields):
        return Property.objects.create(
            title="ملک با تاریخ ثبت",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            city="تهران",
            address="خیابان نمونه، پلاک ۱۰",
            **extra_fields,
        )

    def test_detail_displays_days_since_creation_after_title_and_address(self):
        prop = self.create_property()
        Property.objects.filter(pk=prop.pk).update(
            created_at=datetime(2025, 3, 21, 12, 0, tzinfo=datetime_timezone.utc)
        )

        with patch("listings.utils.dates.timezone.localdate", return_value=date(2025, 3, 25)):
            response = self.client.get(reverse("listings:detail", args=[prop.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ثبت شده در ۴ روز پیش")
        html = response.content.decode()
        self.assertLess(html.index("detail-title"), html.index("detail-location"))
        self.assertLess(html.index("detail-location"), html.index("detail-created-at"))
        self.assertLess(html.index("detail-created-at"), html.index("detail-categories"))

    def test_property_admin_list_displays_jalali_creation_and_update_dates(self):
        owner = User.objects.create_superuser(
            username="jalaliadmin",
            email="jalaliadmin@example.com",
            password="Jalali-Admin-Password-2026!",
        )
        prop = self.create_property()
        Property.objects.filter(pk=prop.pk).update(
            created_at=datetime(2025, 3, 21, 12, 0, tzinfo=datetime_timezone.utc),
            updated_at=datetime(2025, 3, 22, 12, 0, tzinfo=datetime_timezone.utc),
        )
        self.client.force_login(owner)

        response = self.client.get(reverse("admin:listings_property_changelist"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "تاریخ ثبت")
        self.assertContains(response, "آخرین ویرایش")
        self.assertContains(response, "۰۱ فروردین ۱۴۰۴")
        self.assertContains(response, "۰۲ فروردین ۱۴۰۴")


class MediaValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.property = Property.objects.create(
            title="ملک برای آزمون رسانه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
        )

    @staticmethod
    def make_image_upload(name="valid.jpg"):
        output = BytesIO()
        Image.new("RGB", (3, 3), (20, 80, 120)).save(output, format="JPEG")
        return SimpleUploadedFile(name, output.getvalue(), content_type="image/jpeg")

    def test_image_field_rejects_non_image_content_even_with_image_extension(self):
        upload = SimpleUploadedFile(
            "not-an-image.jpg",
            b"%PDF-1.7 this is not an image",
            content_type="image/jpeg",
        )
        image = PropertyImage(property=self.property, image=upload)
        with self.assertRaises(ValidationError):
            image.full_clean()

    def test_image_field_accepts_a_real_supported_image(self):
        image = PropertyImage(
            property=self.property,
            image=self.make_image_upload("supported.jpg"),
        )
        image.full_clean()

    def test_image_field_rejects_extension_that_does_not_match_real_format(self):
        image = PropertyImage(
            property=self.property,
            image=self.make_image_upload("mismatched.webp"),
        )
        with self.assertRaises(ValidationError):
            image.full_clean()

    def test_video_upload_requires_supported_container_signature(self):
        video = PropertyVideo(
            property=self.property,
            video_file=SimpleUploadedFile(
                "movie.mp4",
                b"\x00\x00\x00\x18ftypisom000000000000",
                content_type="video/mp4",
            ),
        )
        video.full_clean()

        invalid_video = PropertyVideo(
            property=self.property,
            video_file=SimpleUploadedFile(
                "fake.mp4",
                b"%PDF-1.7 this is not a video",
                content_type="video/mp4",
            ),
        )
        with self.assertRaises(ValidationError):
            invalid_video.full_clean()

    def test_video_record_requires_exactly_one_source(self):
        empty_video = PropertyVideo(property=self.property)
        with self.assertRaises(ValidationError):
            empty_video.full_clean()

        both_sources = PropertyVideo(
            property=self.property,
            video_file=SimpleUploadedFile(
                "movie.mp4", b"\x00\x00\x00\x18ftypisom00000000"
            ),
            video_url="https://example.com/movie.mp4",
        )
        with self.assertRaises(ValidationError):
            both_sources.full_clean()

    def test_contact_links_reject_script_schemes_and_allow_tel_links(self):
        unsafe = ContactItem(
            label="لینک ناامن",
            value="نمونه",
            link="javascript:alert(1)",
        )
        with self.assertRaises(ValidationError):
            unsafe.full_clean()

        safe = ContactItem(
            label="تلفن",
            value="۰۲۱۱۲۳۴۵۶۷۸",
            link="tel:+982112345678",
        )
        safe.full_clean()


class MediaFileCleanupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.property = Property.objects.create(
            title="ملک برای پاک‌سازی رسانه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
        )

    @staticmethod
    def make_image_upload(name):
        output = BytesIO()
        Image.new("RGB", (3, 3), (90, 40, 20)).save(output, format="JPEG")
        return SimpleUploadedFile(name, output.getvalue(), content_type="image/jpeg")

    def test_deleting_media_record_removes_file_after_commit(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = PropertyImage.objects.create(
                    property=self.property,
                    image=self.make_image_upload("remove-me.jpg"),
                )
                image_path = Path(media_root) / image.image.name
                self.assertTrue(image_path.is_file())

                with self.captureOnCommitCallbacks(execute=True):
                    image.delete()

                self.assertFalse(image_path.exists())

    def test_shared_file_is_deleted_only_after_last_reference_is_removed(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                first = PropertyImage.objects.create(
                    property=self.property,
                    image=self.make_image_upload("shared.jpg"),
                )
                second = PropertyImage.objects.create(
                    property=self.property,
                    image=first.image.name,
                )
                shared_path = Path(media_root) / first.image.name
                self.assertTrue(shared_path.is_file())

                with self.captureOnCommitCallbacks(execute=True):
                    first.delete()
                self.assertTrue(shared_path.is_file())

                with self.captureOnCommitCallbacks(execute=True):
                    second.delete()
                self.assertFalse(shared_path.exists())

    def test_replacing_an_image_removes_old_file_but_keeps_new_file(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = PropertyImage.objects.create(
                    property=self.property,
                    image=self.make_image_upload("old.jpg"),
                )
                old_path = Path(media_root) / image.image.name

                image.image = self.make_image_upload("new.jpg")
                with self.captureOnCommitCallbacks(execute=True):
                    image.save()

                new_path = Path(media_root) / image.image.name
                self.assertFalse(old_path.exists())
                self.assertTrue(new_path.is_file())


class MediaCleanupUpdateFieldsTests(TestCase):
    def test_update_fields_excluding_media_does_not_delete_existing_file(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                prop = Property.objects.create(
                    title="ملک برای آزمون update_fields",
                    deal_type=Property.DEAL_SALE,
                    usage_type=Property.USAGE_RESIDENTIAL,
                    property_type=Property.PT_APARTMENT,
                )
                output = BytesIO()
                Image.new("RGB", (3, 3), (20, 80, 120)).save(output, format="JPEG")
                image = PropertyImage.objects.create(
                    property=prop,
                    image=SimpleUploadedFile(
                        "retain.jpg", output.getvalue(), content_type="image/jpeg"
                    ),
                )
                existing_path = Path(media_root) / image.image.name

                image.caption = "فقط توضیح تغییر کرد"
                with self.captureOnCommitCallbacks(execute=True):
                    image.save(update_fields=["caption"])

                self.assertTrue(existing_path.is_file())
                self.assertEqual(
                    PropertyImage.objects.get(pk=image.pk).image.name,
                    image.image.name,
                )
