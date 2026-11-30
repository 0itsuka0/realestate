from io import BytesIO

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from listings.models import Property, PropertyImage, SiteSettings


class SEOInfrastructureTests(TestCase):
    def setUp(self):
        self.property = Property.objects.create(
            title="آپارتمان ۹۵ متری زعفرانیه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            province="تهران",
            city="تهران",
            neighborhood="زعفرانیه",
            area=95,
            bedrooms=2,
            price=8_500_000_000,
            status=Property.STATUS_ACTIVE,
        )

    def test_homepage_renders_canonical_meta_and_site_structured_data(self):
        response = self.client.get(reverse("listings:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<link rel="canonical" href="http://testserver/">')
        self.assertContains(response, '<meta name="robots" content="index,follow">')
        self.assertContains(response, '<meta name="description"')
        self.assertContains(response, '"@type":"RealEstateAgent"')
        self.assertContains(response, '"@type":"WebSite"')

    def test_filtered_search_results_are_noindex_and_canonicalize_to_home(self):
        response = self.client.get(reverse("listings:list"), {"city": "تهران"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<meta name="robots" content="noindex,follow">')
        self.assertContains(response, '<link rel="canonical" href="http://testserver/">')

    def test_tracking_parameters_do_not_noindex_the_homepage(self):
        response = self.client.get(reverse("listings:list"), {"utm_source": "newsletter"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<meta name="robots" content="index,follow">')
        self.assertContains(response, '<link rel="canonical" href="http://testserver/">')

    def test_unfiltered_second_page_has_a_self_referencing_canonical(self):
        for index in range(12):
            Property.objects.create(
                title=f"ملک صفحه‌بندی {index}",
                deal_type=Property.DEAL_SALE,
                usage_type=Property.USAGE_RESIDENTIAL,
                property_type=Property.PT_APARTMENT,
                status=Property.STATUS_ACTIVE,
            )
        response = self.client.get(reverse("listings:list"), {"page": "2"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '<link rel="canonical" href="http://testserver/?page=2">',
        )
        self.assertContains(response, '<meta name="robots" content="index,follow">')

    def test_invalid_pagination_returns_404(self):
        self.assertEqual(self.client.get(reverse("listings:list"), {"page": "not-a-page"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("listings:list"), {"page": "999"}).status_code, 404)

    def test_legacy_numeric_property_url_permanently_redirects_to_slug_url(self):
        response = self.client.get(reverse("listings:detail", args=[self.property.pk]))
        expected = reverse(
            "listings:detail_slug",
            args=[self.property.pk, self.property.slug],
        )
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], f"http://testserver{expected}")

    def test_property_detail_has_seo_title_description_canonical_and_breadcrumb(self):
        self.property.seo_title = "فروش آپارتمان ۹۵ متری در زعفرانیه"
        self.property.meta_description = "آپارتمان دوخوابه ۹۵ متری در زعفرانیه تهران."
        self.property.save()
        response = self.client.get(
            reverse("listings:detail_slug", args=[self.property.pk, self.property.slug])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<title>فروش آپارتمان ۹۵ متری در زعفرانیه — املاک نمونه</title>")
        self.assertContains(response, 'content="آپارتمان دوخوابه ۹۵ متری در زعفرانیه تهران."')
        self.assertContains(response, '"@type":"BreadcrumbList"')
        self.assertContains(response, f'content="http://testserver{reverse("listings:detail_slug", args=[self.property.pk, self.property.slug])}"')

    def test_inactive_properties_are_not_accessible_through_public_detail_urls(self):
        inactive_statuses = (
            Property.STATUS_SUSPENDED,
            Property.STATUS_SOLD,
            Property.STATUS_CANCELLED,
        )
        for status in inactive_statuses:
            with self.subTest(status=status):
                self.property.status = status
                self.property.save(update_fields=["status", "updated_at"])
                response = self.client.get(
                    reverse(
                        "listings:detail_slug",
                        args=[self.property.pk, self.property.slug],
                    )
                )
                self.assertEqual(response.status_code, 404)

    def test_legacy_numeric_url_does_not_expose_an_inactive_property(self):
        self.property.status = Property.STATUS_SUSPENDED
        self.property.save(update_fields=["status", "updated_at"])
        response = self.client.get(
            reverse("listings:detail", args=[self.property.pk])
        )
        self.assertEqual(response.status_code, 404)

    def test_updated_site_name_is_reflected_in_public_seo_metadata(self):
        SiteSettings.objects.create(
            site_name="نام تازهٔ مجموعه",
            site_description="توضیح تازهٔ مجموعه",
        )
        home_response = self.client.get(reverse("listings:list"))
        self.assertEqual(home_response.status_code, 200)
        self.assertContains(home_response, "<title>خرید، فروش و اجارهٔ املاک — نام تازهٔ مجموعه</title>")
        self.assertContains(
            home_response,
            '<meta property="og:site_name" content="نام تازهٔ مجموعه">',
        )
        self.assertContains(home_response, '"name":"نام تازهٔ مجموعه"')

        detail_response = self.client.get(
            reverse(
                "listings:detail_slug",
                args=[self.property.pk, self.property.slug],
            )
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(
            detail_response,
            f"<title>{self.property.title} — نام تازهٔ مجموعه</title>",
        )

    def test_sitemap_contains_active_properties_but_not_sold_properties(self):
        sold = Property.objects.create(
            title="ملک فروخته‌شده در نقشه",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            status=Property.STATUS_SOLD,
        )
        response = self.client.get(reverse("sitemap"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("listings:detail_slug", args=[self.property.pk, self.property.slug]))
        self.assertNotContains(response, reverse("listings:detail_slug", args=[sold.pk, sold.slug]))

    def test_robots_txt_disallows_admin_and_advertises_sitemap(self):
        response = self.client.get(reverse("robots_txt"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Disallow: /admin/")
        self.assertContains(response, "Sitemap: http://testserver/sitemap.xml")


class PropertyImageOptimizationTests(TestCase):
    def setUp(self):
        self.property = Property.objects.create(
            title="ملک برای آزمایش تصاویر",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
        )
        self.uploaded_image = None

    def tearDown(self):
        if self.uploaded_image:
            for field in (self.uploaded_image.image, self.uploaded_image.optimized_image):
                if field and field.name:
                    field.storage.delete(field.name)

    def test_upload_creates_webp_derivative_and_preserves_original(self):
        source = BytesIO()
        Image.new("RGB", (2400, 1600), (120, 160, 200)).save(source, format="PNG")
        upload = SimpleUploadedFile(
            "apartment-room.png",
            source.getvalue(),
            content_type="image/png",
        )

        self.uploaded_image = PropertyImage.objects.create(
            property=self.property,
            image=upload,
            caption="نمای اتاق",
        )
        self.uploaded_image.refresh_from_db()

        self.assertTrue(self.uploaded_image.image.name.endswith(".png"))
        self.assertTrue(self.uploaded_image.optimized_image.name.endswith(".webp"))
        self.assertEqual(
            self.uploaded_image.display_image.name,
            self.uploaded_image.optimized_image.name,
        )
        self.assertTrue(self.uploaded_image.image.storage.exists(self.uploaded_image.image.name))

        with self.uploaded_image.optimized_image.open("rb") as optimized_file:
            with Image.open(optimized_file) as optimized:
                self.assertEqual(optimized.format, "WEBP")
                self.assertLessEqual(max(optimized.size), 1920)
