from io import BytesIO

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from listings.models import Property, PropertyImage, PropertyVideo, SiteSettings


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

    def test_numeric_only_property_url_is_not_routed(self):
        response = self.client.get(f"/property/{self.property.pk}/")
        self.assertEqual(response.status_code, 404)

    def test_title_change_updates_slug_and_redirects_previous_url(self):
        previous_slug = self.property.slug
        previous_url = reverse(
            "listings:detail_slug",
            args=[self.property.pk, previous_slug],
        )

        self.property.title = "آپارتمان بازسازی‌شده در ولنجک"
        self.property.save(update_fields=["title"])
        self.property.refresh_from_db()

        self.assertNotEqual(self.property.slug, previous_slug)
        current_url = reverse(
            "listings:detail_slug",
            args=[self.property.pk, self.property.slug],
        )
        self.assertEqual(self.client.get(current_url).status_code, 200)

        previous_response = self.client.get(previous_url)
        self.assertEqual(previous_response.status_code, 301)
        self.assertEqual(
            previous_response["Location"],
            f"http://testserver{current_url}",
        )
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

    def test_suspended_and_cancelled_properties_are_not_accessible_through_public_detail_urls(self):
        inactive_statuses = (
            Property.STATUS_SUSPENDED,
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

    def test_sold_property_detail_is_public_but_remains_out_of_the_sitemap(self):
        sold = Property.objects.create(
            title="ملک معامله‌شده برای نمایش عمومی",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            price=5_000_000_000,
            status=Property.STATUS_SOLD,
        )
        response = self.client.get(
            reverse("listings:detail_slug", args=[sold.pk, sold.slug])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="tag badge-sold">معامله شده</span>')
        self.assertContains(response, "۵٬۰۰۰٬۰۰۰٬۰۰۰")
        self.assertNotContains(
            self.client.get(reverse("sitemap")),
            reverse("listings:detail_slug", args=[sold.pk, sold.slug]),
        )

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

    def test_upload_is_optimized_before_the_original_reaches_storage(self):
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

        self.assertTrue(self.uploaded_image.image.name.endswith(".webp"))
        self.assertFalse(self.uploaded_image.optimized_image)
        self.assertEqual(
            self.uploaded_image.display_image.name,
            self.uploaded_image.image.name,
        )
        self.assertTrue(self.uploaded_image.image.storage.exists(self.uploaded_image.image.name))

        with self.uploaded_image.image.open("rb") as optimized_file:
            with Image.open(optimized_file) as optimized:
                self.assertEqual(optimized.format, "WEBP")
                self.assertLessEqual(max(optimized.size), 1920)

    def test_site_branding_and_video_posters_are_optimized_before_storage(self):
        def make_upload(name):
            output = BytesIO()
            Image.new("RGB", (900, 600), (90, 140, 180)).save(output, format="PNG")
            return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")

        site = SiteSettings.objects.create(site_name="مجموعهٔ آزمایشی")
        site.logo = make_upload("logo.png")
        site.banner_image = make_upload("banner.png")
        site.save()
        video = PropertyVideo.objects.create(
            property=self.property,
            video_url="https://example.com/tour",
            poster=make_upload("poster.png"),
        )

        try:
            self.assertTrue(site.logo.name.endswith(".webp"))
            self.assertTrue(site.banner_image.name.endswith(".webp"))
            self.assertTrue(video.poster.name.endswith(".webp"))
            for image_field in (site.logo, site.banner_image, video.poster):
                with image_field.open("rb") as stored_image:
                    with Image.open(stored_image) as optimized:
                        self.assertEqual(optimized.format, "WEBP")
        finally:
            for image_field in (site.logo, site.banner_image, video.poster):
                image_field.storage.delete(image_field.name)
