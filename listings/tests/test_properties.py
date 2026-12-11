from datetime import date, datetime, timezone as datetime_timezone
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from listings.models import (
    ContactItem, Property, PropertyImage, PropertyVideo, SiteSettings, SocialLink, Ticket,
)
from listings.utils.dates import days_since, format_jalali_date
from listings.validators import (
    MAX_IMAGE_UPLOAD_SIZE,
    MAX_VIDEO_UPLOAD_SIZE,
    validate_image_file,
    validate_video_file,
)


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

    def test_database_rejects_unsupported_choice_values(self):
        invalid_creators = (
            lambda: Property.objects.create(**{**self.property_values, "deal_type": "unknown"}),
            lambda: Property.objects.create(**self.property_values, status="archived"),
            lambda: ContactItem.objects.create(
                label="پیوند نامعتبر", value="نمونه", item_type="iframe"
            ),
            lambda: SocialLink.objects.create(
                platform="unknown", url="https://example.com"
            ),
            lambda: Ticket.objects.create(
                name="آزمون", phone="09120000000", subject="آزمون",
                message="آزمون", status="pending"
            ),
        )

        for create_record in invalid_creators:
            with self.subTest(create_record=create_record):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        create_record()

    def test_database_accepts_pre_sale_for_residential_and_commercial_properties(self):
        for usage_type, property_type in (
            (Property.USAGE_RESIDENTIAL, Property.PT_APARTMENT),
            (Property.USAGE_COMMERCIAL, Property.PT_SHOP),
        ):
            with self.subTest(usage_type=usage_type, property_type=property_type):
                prop = Property.objects.create(
                    title="فایل پیش‌فروش آزمایشی",
                    deal_type=Property.DEAL_PRE_SALE,
                    usage_type=usage_type,
                    property_type=property_type,
                )
                self.assertEqual(prop.deal_type, Property.DEAL_PRE_SALE)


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

class PropertyImageDisplayTests(SimpleTestCase):
    def test_primary_image_is_used_when_no_legacy_derivative_exists(self):
        image = PropertyImage(image="properties/images/house.webp")

        self.assertEqual(image.display_image.name, "properties/images/house.webp")

    def test_legacy_optimized_image_is_preferred_when_present(self):
        image = PropertyImage(
            image="properties/images/house.jpg",
            optimized_image="properties/optimized/house.webp",
        )

        self.assertEqual(
            image.display_image.name,
            "properties/optimized/house.webp",
        )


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
        Property.objects.create(
            title="ملک معلق",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_SUSPENDED,
        )
        Property.objects.create(
            title="ملک لغوشده",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_CANCELLED,
        )

    def test_active_and_sold_properties_are_listed_with_sold_after_active(self):
        first_page = self.client.get(reverse("listings:list"))
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.context["count"], 14)
        self.assertTrue(
            all(prop.status == Property.STATUS_ACTIVE for prop in first_page.context["properties"])
        )
        self.assertNotContains(first_page, "ملک فروخته‌شده")
        self.assertNotContains(first_page, "ملک معلق")
        self.assertNotContains(first_page, "ملک لغوشده")

        second_page = self.client.get(reverse("listings:list"), {"page": "2"})
        self.assertEqual(second_page.status_code, 200)
        self.assertContains(second_page, "ملک فروخته‌شده")
        self.assertContains(second_page, 'class="tag badge-sold">معامله شده</span>')
        second_page_properties = list(second_page.context["properties"])
        self.assertEqual(
            second_page_properties[-1].status,
            Property.STATUS_SOLD,
        )
        self.assertNotContains(second_page, "ملک معلق")
        self.assertNotContains(second_page, "ملک لغوشده")

    def test_sold_and_featured_badges_share_card_heading(self):
        Property.objects.create(
            title="ملک ویژه معامله‌شده",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_SOLD,
            is_featured=True,
        )

        response = self.client.get(reverse("listings:list"), {"page": "2"})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertRegex(
            html,
            r'<div class="property-card-badges">\s*<span class="tag badge-featured">ویژه</span>\s*<span class="tag badge-sold">معامله شده</span>\s*</div>',
        )
        self.assertNotRegex(
            html,
            r'<div class="property-tags">\s*<span class="tag badge-sold">',
        )

    def test_ground_floor_label_appears_only_on_matching_property_card(self):
        ground_floor = Property.objects.create(
            title="فایل دارای طبقه همکف",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            is_ground_floor=True,
            status=Property.STATUS_ACTIVE,
        )
        upper_floor = Property.objects.create(
            title="فایل طبقه غیرهمکف",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            is_ground_floor=False,
            status=Property.STATUS_ACTIVE,
        )

        response = self.client.get(reverse("listings:list"))

        self.assertEqual(response.status_code, 200)
        card_html = [
            article.split("</article>", 1)[0]
            for article in response.content.decode().split(
                '<article class="property-card property-card-horizontal">'
            )[1:]
        ]
        ground_floor_card = next(card for card in card_html if ground_floor.title in card)
        upper_floor_card = next(card for card in card_html if upper_floor.title in card)

        self.assertIn('<span class="tag">طبقه همکف</span>', ground_floor_card)
        self.assertNotIn("طبقه همکف", upper_floor_card)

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
        self.assertEqual(len(response.context["properties"]), 2)
        self.assertEqual(
            [prop.status for prop in response.context["properties"]],
            [Property.STATUS_ACTIVE, Property.STATUS_SOLD],
        )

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

    def test_ground_floor_filter_returns_only_marked_properties_and_preserves_selection(self):
        ground_floor = Property.objects.create(
            title="واحد طبقه همکف",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            is_ground_floor=True,
            status=Property.STATUS_ACTIVE,
        )
        upper_floor = Property.objects.create(
            title="واحد طبقه اول",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            is_ground_floor=False,
            status=Property.STATUS_ACTIVE,
        )

        response = self.client.get(
            reverse("listings:list"),
            {"is_ground_floor": "1"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, ground_floor.title)
        self.assertNotContains(response, upper_floor.title)
        self.assertContains(
            response,
            '<input type="checkbox" name="is_ground_floor" value="1" checked>',
        )

    def test_invalid_numeric_values_are_ignored_safely(self):
        response = self.client.get(
            reverse("listings:list"),
            {"deal_type": "sale", "price_min": "not-a-number"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 2)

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

    def test_pre_sale_uses_sale_price_range_and_sorting(self):
        cheaper = Property.objects.create(
            title="پیش‌فروش با قیمت کمتر",
            deal_type=Property.DEAL_PRE_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=2_000_000_000,
            status=Property.STATUS_ACTIVE,
        )
        more_expensive = Property.objects.create(
            title="پیش‌فروش با قیمت بیشتر",
            deal_type=Property.DEAL_PRE_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=4_000_000_000,
            status=Property.STATUS_ACTIVE,
        )
        response = self.client.get(
            reverse("listings:list"),
            {"deal_type": "pre_sale", "price_min": "3,000,000,000", "sort": "price_asc"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 1)
        self.assertContains(response, more_expensive.title)
        self.assertContains(response, "۴٬۰۰۰٬۰۰۰٬۰۰۰")
        self.assertNotContains(response, cheaper.title)

        all_pre_sales = self.client.get(
            reverse("listings:list"),
            {"deal_type": "pre_sale", "sort": "price_asc"},
        )
        self.assertEqual(
            [prop.pk for prop in all_pre_sales.context["properties"]],
            [cheaper.pk, more_expensive.pk],
        )

    def test_pre_sale_choice_is_available_and_uses_sale_price_fields(self):
        response = self.client.get(reverse("listings:list"), {"deal_type": "pre_sale"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<option value="pre_sale"')
        self.assertContains(response, 'پیش‌فروش</option>')
        self.assertContains(response, 'const isSale = value === "sale" || value === "pre_sale";')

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
        pre_sale = Property.objects.create(
            title="فایل پیش‌فروش برای جزئیات",
            deal_type=Property.DEAL_PRE_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=2_345_678_900,
            price_per_meter=23_456_789,
            status=Property.STATUS_ACTIVE,
        )

        sale_response = self.client.get(reverse("listings:detail_slug", args=[sale.pk, sale.slug]))
        rent_response = self.client.get(reverse("listings:detail_slug", args=[rent.pk, rent.slug]))
        pre_sale_response = self.client.get(
            reverse("listings:detail_slug", args=[pre_sale.pk, pre_sale.slug])
        )

        self.assertEqual(sale_response.status_code, 200)
        self.assertEqual(rent_response.status_code, 200)
        self.assertEqual(pre_sale_response.status_code, 200)
        self.assertContains(sale_response, "۱٬۲۳۴٬۵۶۷٬۸۹۰")
        self.assertContains(sale_response, "۱۲٬۳۴۵٬۶۷۸")
        self.assertContains(sale_response, "تومان")
        self.assertContains(rent_response, "۹۸۷٬۶۵۴٬۳۲۱")
        self.assertContains(rent_response, "۴۵٬۶۷۸٬۹۰۰")
        self.assertContains(rent_response, "تومان")
        self.assertContains(pre_sale_response, "۲٬۳۴۵٬۶۷۸٬۹۰۰")
        self.assertContains(pre_sale_response, "۲۳٬۴۵۶٬۷۸۹")
        self.assertContains(pre_sale_response, "پیش‌فروش")
        self.assertContains(pre_sale_response, "js/main.js")
        self.assertContains(sale_response, "js/main.js")
        self.assertContains(rent_response, "js/main.js")

class PropertyGroundFloorSpecificationTests(TestCase):
    def test_detail_page_displays_ground_floor_under_specifications_not_amenities(self):
        prop = Property.objects.create(
            title="فایل طبقه همکف",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            is_ground_floor=True,
            has_parking=True,
            status=Property.STATUS_ACTIVE,
        )

        response = self.client.get(
            reverse("listings:detail_slug", args=[prop.pk, prop.slug])
        )

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        specifications_position = html.index('<div class="spec-grid">')
        ground_floor_position = html.index("<strong>همکف</strong>")
        amenities_position = html.index('<div class="feature-grid">')

        self.assertLess(specifications_position, ground_floor_position)
        self.assertLess(ground_floor_position, amenities_position)
        self.assertContains(response, "پارکینگ")
        self.assertNotContains(response, "🏠 طبقه همکف")

    def test_numeric_floor_remains_visible_for_non_ground_floor_properties(self):
        prop = Property.objects.create(
            title="فایل طبقه دوم",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            floor=2,
            is_ground_floor=False,
            status=Property.STATUS_ACTIVE,
        )

        response = self.client.get(
            reverse("listings:detail_slug", args=[prop.pk, prop.slug])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<span>طبقه</span><strong>2</strong>")
        self.assertNotContains(response, "همکف")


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
        response = self.client.get(reverse("listings:detail_slug", args=[self.property.pk, self.property.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-property-gallery")
        self.assertContains(response, "detail-gallery-column")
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
        response = self.client.get(reverse("listings:detail_slug", args=[self.property.pk, self.property.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'src="https://www.youtube-nocookie.com/embed/abc123xyz90?enablejsapi=1"')
        self.assertContains(response, 'href="https://youtube.com.evil.example/watch?v=abc123xyz90"')
        self.assertContains(response, "بازکردن ویدئو")
        self.assertEqual(response.content.decode().count("<iframe"), 1)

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
            response = self.client.get(reverse("listings:detail_slug", args=[prop.pk, prop.slug]))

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

    def test_image_upload_enforces_the_15_mib_limit(self):
        from types import SimpleNamespace

        oversized_upload = SimpleNamespace(
            name="large.jpg",
            size=MAX_IMAGE_UPLOAD_SIZE + 1,
        )
        with self.assertRaises(ValidationError):
            validate_image_file(oversized_upload)

    def test_video_upload_enforces_the_50_mib_limit(self):
        from types import SimpleNamespace

        oversized_upload = SimpleNamespace(
            name="long-video.mp4",
            size=MAX_VIDEO_UPLOAD_SIZE + 1,
        )
        with self.assertRaises(ValidationError):
            validate_video_file(oversized_upload)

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

    def test_image_field_rejects_truncated_image_stream(self):
        output = BytesIO()
        Image.new("RGB", (3, 3), (40, 90, 20)).save(output, format="PNG")
        truncated_content = output.getvalue()[:-12]
        upload = SimpleUploadedFile(
            "truncated.png", truncated_content, content_type="image/png"
        )
        image = PropertyImage(property=self.property, image=upload)

        with self.assertRaises(ValidationError):
            image.full_clean()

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
