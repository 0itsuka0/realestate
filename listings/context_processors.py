import json

from django.urls import reverse
from django.utils.safestring import mark_safe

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


def _safe_json_ld(data):
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    serialized = (
        serialized.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return mark_safe(serialized)


def site_context(request):
    """Expose public site metadata without adding contact queries to every page."""
    path = getattr(request, "path_info", "")
    if path == "/admin" or path.startswith("/admin/"):
        return {}

    site_settings = (
        SiteSettings.objects.only(*PUBLIC_SETTINGS_FIELDS)
        .filter(pk=1)
        .first()
    )

    settings_obj = site_settings or SiteSettings()
    site_url = request.build_absolute_uri(reverse("listings:list"))
    canonical_url = request.build_absolute_uri(request.path)
    description = (settings_obj.site_description or "").strip()
    if not description:
        description = "مشاهده و جست‌وجوی فایل‌های خرید، فروش و اجارهٔ ملک."

    logo_url = ""
    if settings_obj.logo:
        logo_url = request.build_absolute_uri(settings_obj.logo.url)
    elif settings_obj.banner_image:
        logo_url = request.build_absolute_uri(settings_obj.banner_image.url)

    graph = [
        {
            "@type": "RealEstateAgent",
            "@id": f"{site_url}#real-estate-agent",
            "name": settings_obj.site_name,
            "url": site_url,
            "description": description,
            **({"logo": logo_url, "image": logo_url} if logo_url else {}),
        },
        {
            "@type": "WebSite",
            "@id": f"{site_url}#website",
            "url": site_url,
            "name": settings_obj.site_name,
            "inLanguage": "fa-IR",
            "potentialAction": {
                "@type": "SearchAction",
                "target": f"{site_url}?q={{search_term_string}}",
                "query-input": "required name=search_term_string",
            },
        },
    ]

    context = {
        "site_settings": settings_obj,
        "contact_page": None,
        "contact_items": (),
        "social_links": (),
        "canonical_url": canonical_url,
        "meta_description": description,
        "robots_noindex": False,
        "og_image_url": logo_url,
        "site_json_ld": _safe_json_ld({
            "@context": "https://schema.org",
            "@graph": graph,
        }),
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
