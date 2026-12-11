from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse

from listings.admin import PropertyAdmin
from listings.models import (
    ContactItem,
    Property,
    PropertyImage,
    SiteSettings,
    SocialLink,
    Ticket,
)


class AdminLoginMessageTests(TestCase):
    def test_incorrect_credentials_show_a_clear_persian_message(self):
        response = self.client.post(
            reverse("admin:login"),
            {
                "username": "unknown-admin",
                "password": "Incorrect-Password-2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "نام کاربری یا گذرواژه نادرست است.",
        )
        self.assertNotContains(response, "حساب کارمند")

    def test_non_staff_account_receives_the_same_clear_login_message(self):
        User.objects.create_user(
            username="regular-account",
            password="Regular-Account-Password-2026!",
            is_staff=False,
        )

        response = self.client.post(
            reverse("admin:login"),
            {
                "username": "regular-account",
                "password": "Regular-Account-Password-2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "نام کاربری یا گذرواژه نادرست است.",
        )
        self.assertNotContains(response, "حساب کارمند")


    def test_admin_login_uses_the_custom_styled_template(self):
        response = self.client.get(reverse("admin:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="admin-login-card"')
        self.assertContains(response, 'id="login-form"')
        self.assertContains(response, 'for="id_username"')
        self.assertContains(response, 'for="id_password"')
        self.assertContains(response, 'name="next"')
        self.assertContains(
            response,
            "/static/admin/css/custom_admin.css",
        )
        self.assertContains(response, "بازگشت به سایت")
        self.assertContains(
            response,
            '<h1 id="admin-login-title">ورود به پنل مدیریت</h1>',
        )
        self.assertNotContains(response, "<h1>ورود</h1>")
        self.assertNotContains(response, 'id="nav-sidebar"')
        self.assertNotContains(response, 'id="toggle-nav-sidebar"')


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
        self.assertNotContains(index, reverse("backup_center"))
        self.assertNotContains(index, "پشتیبان‌گیری و بازیابی")
        self.assertContains(index, 'id="toggle-nav-sidebar"')
        self.assertContains(index, 'id="toggle-nav-sidebar-inner"')
        self.assertContains(index, 'aria-controls="nav-sidebar"')
        self.assertContains(index, 'id="nav-sidebar"')
        self.assertContains(index, "admin/css/custom_admin.css?v=20261210-3")
        self.assertContains(index, 'aria-label="باز و بسته کردن منوی ناوبری"')
        self.assertContains(index, 'class="toggle-nav-sidebar-label">منو</span>')
        self.assertContains(index, "admin/js/admin_navigation.js")

class AdminDashboardPresentationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser(
            username="dashboardowner",
            email="dashboard@example.com",
            password="Dashboard-Test-Password-2026!",
        )
        self.client.force_login(self.owner)

    def test_dashboard_uses_consistent_descriptive_management_cards(self):
        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dashboard-card-grid--management')
        self.assertNotContains(response, 'dashboard-card-category')
        self.assertContains(
            response,
            "ساخت حساب مدیر، تغییر رمز عبور و تعیین دسترسی هر مدیر",
        )
        self.assertContains(
            response,
            "ثبت و ویرایش فایل‌های خرید، فروش و اجاره",
        )
        self.assertContains(
            response,
            "پیام‌ها و درخواست‌هایی که بازدیدکنندگان",
        )
        self.assertContains(response, "مشاهده و مدیریت")
        self.assertContains(response, "افزودن مورد")
        self.assertNotContains(response, "مشاهده و مدیریت اطلاعات این بخش")

    def test_backup_tool_is_described_separately_for_the_owner(self):
        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "حفاظت از اطلاعات")
        self.assertContains(response, reverse("backup_center"))
        self.assertContains(
            response,
            "این ابزار فقط در اختیار مالک سامانه است",
        )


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

    def test_property_and_manager_changelists_place_add_action_in_the_toolbar(self):
        Property.objects.create(
            title="فایل آزمایشی نوار عملیات",
            deal_type=Property.DEAL_SALE,
            usage_type=Property.USAGE_RESIDENTIAL,
            property_type=Property.PT_APARTMENT,
            city="تهران",
        )
        User.objects.create_user(
            username="toolbar_manager",
            password="Toolbar-Manager-Password-2026!",
            is_staff=True,
        )

        cases = (
            (
                reverse("admin:listings_property_changelist"),
                reverse("admin:listings_property_add"),
            ),
            (
                reverse("admin:auth_user_changelist"),
                reverse("admin:auth_user_add"),
            ),
        )

        for changelist_url, add_url in cases:
            with self.subTest(changelist_url=changelist_url):
                response = self.client.get(changelist_url)
                self.assertEqual(response.status_code, 200)
                content = response.content.decode()
                toolbar_start = content.index('class="admin-changelist-toolbar"')
                toolbar_end = content.index("</form>", toolbar_start)
                toolbar = content[toolbar_start:toolbar_end]

                self.assertIn('class="actions"', toolbar)
                self.assertIn("admin-changelist-object-tools", toolbar)
                self.assertLess(
                    toolbar.index('class="actions"'),
                    toolbar.index("admin-changelist-object-tools"),
                )
                self.assertIn(f'href="{add_url}"', toolbar)
                self.assertLess(toolbar_start, content.index('id="result_list"'))
                self.assertIn(">اجرا</button>", toolbar)
                self.assertNotIn(">Run</button>", toolbar)

    def test_property_manager_and_site_settings_fieldsets_use_responsive_grid(self):
        property_response = self.client.get(reverse("admin:listings_property_add"))
        manager_response = self.client.get(reverse("admin:auth_user_add"))
        site_settings = SiteSettings.load()
        settings_response = self.client.get(
            reverse("admin:listings_sitesettings_change", args=[site_settings.pk])
        )

        for response, body_class in (
            (property_response, "model-property"),
            (manager_response, "model-user"),
            (settings_response, "model-sitesettings"),
        ):
            with self.subTest(body_class=body_class):
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, body_class)
                self.assertContains(response, "change-form")

        self.assertContains(property_response, "inline-group")
        css = (
            Path(settings.BASE_DIR)
            / "static"
            / "admin"
            / "css"
            / "custom_admin.css"
        ).read_text(encoding="utf-8")
        for selector in (
            "body.change-form.model-property #content-main > form > div",
            "body.change-form.model-user #content-main > form > div",
            "body.change-form.model-sitesettings #content-main > form > div",
        ):
            self.assertIn(selector, css)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", css)
        self.assertIn("grid-column: 1 / -1;", css)
        self.assertIn("#content-main > form > div > .inline-group", css)

    def test_admin_change_notice_uses_the_admin_notification_component(self):
        ticket = Ticket.objects.create(
            name="فرستندهٔ آزمایشی",
            phone="09120000000",
            subject="ADMIN_NOTICE_RENDER_TEST",
            message="پیام آزمایشی",
        )

        response = self.client.post(
            reverse("admin:listings_ticket_change", args=[ticket.pk]),
            {
                "status": Ticket.STATUS_READ,
                "admin_note": "بررسی شد",
                "_save": "ذخیره",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "admin-notifications")
        self.assertContains(response, "admin-notification--success")
        self.assertContains(response, ticket.subject)

    def test_admin_change_notice_is_not_rendered_on_public_homepage(self):
        ticket = Ticket.objects.create(
            name="فرستندهٔ آزمایشی",
            phone="09120000000",
            subject="ADMIN_NOTICE_MUST_NOT_LEAK",
            message="پیام آزمایشی",
        )

        response = self.client.post(
            reverse("admin:listings_ticket_change", args=[ticket.pk]),
            {
                "status": Ticket.STATUS_READ,
                "admin_note": "بررسی شد",
                "_save": "ذخیره",
            },
        )
        self.assertEqual(response.status_code, 302)

        public_response = self.client.get(reverse("listings:list"))
        self.assertEqual(public_response.status_code, 200)
        self.assertNotContains(public_response, ticket.subject)
        self.assertNotContains(public_response, "admin-notification")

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
        displayed_columns = list(response.context["cl"].list_display)
        self.assertLess(
            displayed_columns.index("property_thumbnail"),
            displayed_columns.index("title"),
        )
        # The changelist must load the JS that colors its editable status field.
        self.assertContains(response, "listings/js/property_admin.js")

    def test_property_add_form_marks_gallery_and_video_poster_images_as_deferred(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            response = self.client.get(reverse("admin:listings_property_add"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-upload-mode="server-image-deferred"')
        self.assertContains(response, 'data-upload-kind="property_image"')
        self.assertContains(response, 'data-upload-kind="video_poster"')
        self.assertContains(response, '<option value="pre_sale">پیش‌فروش</option>')
        self.assertContains(response, 'name="is_ground_floor"')
        self.assertContains(response, "طبقه همکف")
        content = response.content.decode()
        fieldsets = dict(PropertyAdmin.fieldsets)
        specification_fields = fieldsets["مشخصات"]["fields"]
        amenity_fields = fieldsets["ویژگی‌ها و امکانات"]["fields"]
        self.assertIn("is_ground_floor", specification_fields)
        self.assertNotIn("is_ground_floor", amenity_fields)
        self.assertRegex(
            content,
            r'<input\b(?=[^>]*\bname="is_ground_floor")(?=[^>]*\btype="checkbox")[^>]*>',
        )
        self.assertLess(specifications_heading, ground_floor_checkbox)
        self.assertLess(ground_floor_checkbox, amenities_heading)
        self.assertContains(
            response,
            f'data-upload-commit-url="{reverse("admin_media_upload_commit_images")}"',
        )

    def test_site_settings_logo_and_banner_fields_use_deferred_image_uploads(self):
        with override_settings(DIRECT_MEDIA_UPLOADS_ENABLED=True):
            site_settings = SiteSettings.load()
            response = self.client.get(
                reverse(
                    "admin:listings_sitesettings_change",
                    args=[site_settings.pk],
                )
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-upload-mode="server-image-deferred"')
        self.assertContains(response, 'data-upload-kind="site_logo"')
        self.assertContains(response, 'data-upload-kind="site_banner"')
        self.assertContains(
            response,
            f'data-upload-commit-url="{reverse("admin_media_upload_commit_images")}"',
        )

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

    def test_sidebar_flattens_models_and_places_backup_after_managers(self):
        response = self.client.get(reverse("admin:listings_property_changelist"))
        self.assertEqual(response.status_code, 200)

        content = response.content.decode()
        sidebar = content.split('id="nav-sidebar"', 1)[1].split("</nav>", 1)[0]
        self.assertIn('class="admin-sidebar-menu"', sidebar)
        self.assertNotIn("<caption", sidebar)
        self.assertNotIn("مدیریت مدیران", sidebar)

        managers_url = reverse("admin:auth_user_changelist")
        backup_url = reverse("backup_center")
        self.assertLess(
            sidebar.index(f'href="{managers_url}"'),
            sidebar.index(f'href="{backup_url}"'),
        )
        self.assertIn("پشتیبان‌گیری و بازیابی", sidebar)


    def test_sidebar_default_open_is_initialized_once_and_toggle_is_accessible(self):
        navigation_script = (
            Path(settings.BASE_DIR)
            / "static"
            / "admin"
            / "js"
            / "admin_navigation.js"
        ).read_text(encoding="utf-8")
        navigation_css = (
            Path(settings.BASE_DIR)
            / "static"
            / "admin"
            / "css"
            / "custom_admin.css"
        ).read_text(encoding="utf-8")

        self.assertIn('"django.admin.navSidebarIsOpen"', navigation_script)
        self.assertIn('"realestate.admin.sidebarDefaultOpen.v1"', navigation_script)
        self.assertIn("outerButton.setAttribute(", navigation_script)
        self.assertIn('"aria-expanded"', navigation_script)
        self.assertIn("MutationObserver", navigation_script)
        self.assertIn('getElementById("toggle-nav-sidebar-inner")', navigation_script)
        self.assertIn("outerButton.click()", navigation_script)
        self.assertIn("width: 42px;", navigation_css)
        self.assertIn("height: 44px;", navigation_css)
        self.assertIn("width: 34px;", navigation_css)
        self.assertIn("position: sticky;", navigation_css)
        self.assertIn("nav-sidebar-toggle-slot", navigation_css)
        self.assertIn("--admin-nav-panel-width: min(82vw, 300px);", navigation_css)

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

    def test_contact_icon_picker_handles_new_inline_rows_without_enhancing_template(self):
        picker_script = (
            Path(settings.BASE_DIR) / "static" / "admin" / "js" / "contact_icon_picker.js"
        ).read_text(encoding="utf-8")

        self.assertIn('select.closest(".empty-form")', picker_script)
        self.assertIn('document.addEventListener("formset:added"', picker_script)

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
