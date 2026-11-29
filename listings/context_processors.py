from .models import ContactItem, SiteSettings, SocialLink


PUBLIC_SETTINGS_FIELDS = (
    "site_name",
    "site_description",
    "logo",
    "banner_image",
    "banner_title",
    "banner_subtitle",
    "about_text",
)


def site_context(request):
    """Expose only the public settings needed by the current page.

    Admin templates have their own branding and do not need public-site
    settings. Contact records are only queried on the contact page.
    """
    path = getattr(request, "path_info", "")
    if path == "/admin" or path.startswith("/admin/"):
        return {}

    site_settings = (
        SiteSettings.objects.only(*PUBLIC_SETTINGS_FIELDS)
        .filter(pk=1)
        .first()
    )

    context = {
        # An unsaved default instance provides the model defaults without
        # creating a singleton row as a side effect of every public request.
        "site_settings": site_settings or SiteSettings(),
        "contact_page": None,
        "contact_items": (),
        "social_links": (),
    }

    resolver_match = getattr(request, "resolver_match", None)
    if resolver_match and resolver_match.url_name == "contact":
        context.update({
            "contact_items": ContactItem.objects.filter(
                contact_page_id=1,
                is_active=True,
            ),
            "social_links": SocialLink.objects.filter(
                contact_page_id=1,
                is_active=True,
            ),
        })

    return context
