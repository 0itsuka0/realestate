from functools import lru_cache

from django.contrib.admin import AdminSite


@lru_cache(maxsize=1)
def _get_admin_authentication_form():
    # Import lazily because django.contrib.admin.forms imports the User model.
    from django.contrib.admin.forms import AdminAuthenticationForm

    class RealEstateAdminAuthenticationForm(AdminAuthenticationForm):
        error_messages = {
            **AdminAuthenticationForm.error_messages,
            "invalid_login": (
                "نام کاربری یا گذرواژه نادرست است. لطفاً اطلاعات ورود را بررسی "
                "کنید؛ حروف کوچک و بزرگ در آن‌ها متفاوت محسوب می‌شوند."
            ),
        }

    return RealEstateAdminAuthenticationForm


class RealEstateAdminSite(AdminSite):
    site_header = "پنل مدیریت املاک"
    site_title = "مدیریت املاک"
    index_title = "به پنل مدیریت خوش آمدید"

    @property
    def login_form(self):
        return _get_admin_authentication_form()

    _MENU_GROUPS = (
        ("مدیریت مدیران", ("User",)),
        ("فایل‌های ملکی", ("Property",)),
        ("اطلاعات تماس و شبکه‌های اجتماعی", ("ContactPage",)),
        ("تیکت‌ها", ("Ticket",)),
        ("تنظیمات سایت", ("SiteSettings",)),
        ("لاگ‌های سیستم", ("LogEntry",)),
        ("مدیریت نشست‌ها", ("Session",)),
    )

    _MODEL_LABELS = {
        "User": "مدیران",
        "Property": "فایل‌های ملکی",
        "ContactPage": "اطلاعات تماس",
        "Ticket": "تیکت‌ها",
        "SiteSettings": "تنظیمات سایت",
        "LogEntry": "لاگ‌های سیستم",
        "Session": "نشست‌ها",
    }

    def get_app_list(self, request, app_label=None):
        """Reorganize Django's already permission-filtered model list."""
        app_list = super().get_app_list(request, app_label)
        visible_models = {
            model["object_name"]: model
            for app in app_list
            for model in app["models"]
        }

        grouped_names = set()
        custom_app_list = []

        for index, (section_name, object_names) in enumerate(self._MENU_GROUPS):
            models = []
            for object_name in object_names:
                model = visible_models.get(object_name)
                if model is None:
                    continue

                model_copy = dict(model)
                model_copy["name"] = self._MODEL_LABELS.get(
                    object_name, model_copy["name"]
                )
                models.append(model_copy)
                grouped_names.add(object_name)

            if models:
                custom_app_list.append({
                    "name": section_name,
                    "app_label": f"admin_section_{index}",
                    "app_url": "",
                    "has_module_perms": True,
                    "models": models,
                })

        # Preserve future third-party or newly registered models.
        for app in app_list:
            extras = [
                dict(model)
                for model in app["models"]
                if model["object_name"] not in grouped_names
            ]
            if extras:
                custom_app_list.append({
                    "name": app["name"],
                    "app_label": app["app_label"],
                    "app_url": app["app_url"],
                    "has_module_perms": app["has_module_perms"],
                    "models": extras,
                })

        return custom_app_list


admin_site = RealEstateAdminSite(name="admin")
