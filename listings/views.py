from django.contrib import messages
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponsePermanentRedirect
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe
import json
import re
from urllib.parse import parse_qs, urlparse

from .admin_messages import ADMIN_MESSAGE_TAG
from .admin_site import admin_site
from .forms import OwnerAccountForm, TicketForm
from .models import Property
from .selectors.property_search import property_list_context
from .services.tickets import is_contact_submission_rate_limited


def _json_ld(data):
    """Serialize JSON-LD safely for embedding in an HTML script element."""
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    serialized = (
        serialized.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return mark_safe(serialized)


def robots_txt(request):
    """Expose crawler guidance and the canonical sitemap location."""
    sitemap_url = request.build_absolute_uri(reverse("sitemap"))
    content = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin/\n\n"
        f"Sitemap: {sitemap_url}\n"
    )
    return HttpResponse(content, content_type="text/plain; charset=utf-8")


def _property_meta_description(prop):
    """Return an accurate description based only on facts stored for the property."""
    if prop.meta_description and prop.meta_description.strip():
        return " ".join(prop.meta_description.split())[:320]

    description = " ".join(strip_tags(prop.description or "").split())
    if description:
        return description[:320]

    parts = [prop.get_deal_type_display(), prop.get_property_type_display()]
    if prop.area:
        parts.append(f"{prop.area} متر مربع")
    if prop.bedrooms:
        parts.append(f"{prop.bedrooms} خوابه")
    location = "، ".join(part for part in (prop.province, prop.city, prop.neighborhood) if part)
    if location:
        parts.append(location)
    if prop.deal_type == Property.DEAL_SALE and prop.price:
        parts.append(f"قیمت {prop.price:,} تومان")
    elif prop.deal_type == Property.DEAL_RENT:
        if prop.deposit:
            parts.append(f"ودیعه {prop.deposit:,} تومان")
        if prop.rent:
            parts.append(f"اجاره {prop.rent:,} تومان")
    parts.append("مشاهده تصاویر و مشخصات ملک")
    return "، ".join(parts)[:320]


def property_list(request):
    context = property_list_context(request)
    return render(request, "listings/list.html", context)


def _video_embed_url(video_url):
    """Only create iframe embeds for recognized YouTube and Vimeo hostnames."""
    try:
        parsed = urlparse(str(video_url or "").strip())
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    host = parsed.hostname.lower().rstrip(".")
    path = parsed.path or ""
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = path.strip("/").split("/", 1)[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            return f"https://www.youtube-nocookie.com/embed/{video_id}?enablejsapi=1"
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if path.rstrip("/") == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        else:
            match = re.fullmatch(r"/(?:embed|shorts|live)/([A-Za-z0-9_-]{6,20})/?", path)
            video_id = match.group(1) if match else ""
        if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            return f"https://www.youtube-nocookie.com/embed/{video_id}?enablejsapi=1"
    elif host in {"vimeo.com", "www.vimeo.com", "player.vimeo.com"}:
        match = re.search(r"/(?:video/)?(\d{5,12})/?$", path)
        if match:
            return f"https://player.vimeo.com/video/{match.group(1)}"
    return ""


def _is_direct_video_url(video_url):
    """Recognize direct video-file links with optional query strings."""
    try:
        parsed = urlparse(str(video_url or "").strip())
    except ValueError:
        return False
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.path.lower().endswith((".mp4", ".webm", ".ogg", ".ogv", ".mov", ".m4v"))
    )


def property_detail(request, pk, slug=None):
    # Public detail pages are available only for active property listings.
    # Inactive records remain accessible to authorized staff through the admin,
    # but public URLs (including legacy numeric URLs) return 404.
    prop = get_object_or_404(
        Property.objects.filter(status=Property.STATUS_ACTIVE).prefetch_related(
            "images", "videos"
        ),
        pk=pk,
    )

    canonical_path = reverse(
        "listings:detail_slug",
        kwargs={"pk": prop.pk, "slug": prop.slug},
    )
    if slug != prop.slug:
        return HttpResponsePermanentRedirect(request.build_absolute_uri(canonical_path))

    media_items = []
    for img in prop.images.all():
        media_items.append(
            {
                "type": "image",
                "url": img.display_image.url,
                "caption": img.caption or "",
            }
        )

    for vid in prop.videos.all():
        if vid.video_file:
            media_items.append(
                {
                    "type": "video",
                    "url": vid.video_file.url,
                    "caption": vid.title or "",
                    "poster": vid.poster.url if vid.poster else "",
                }
            )
        elif vid.video_url:
            media_items.append(
                {
                    "type": "video_url",
                    "url": vid.video_url,
                    "caption": vid.title or "",
                    "poster": vid.poster.url if vid.poster else "",
                    "embed_url": _video_embed_url(vid.video_url),
                    "is_direct_video": _is_direct_video_url(vid.video_url),
                }
            )

    canonical_url = request.build_absolute_uri(canonical_path)
    site_name = "صفحهٔ اصلی"
    breadcrumb_data = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": 1,
                "name": site_name or "صفحهٔ اصلی",
                "item": request.build_absolute_uri(reverse("listings:list")),
            },
            {
                "@type": "ListItem",
                "position": 2,
                "name": prop.title,
                "item": canonical_url,
            },
        ],
    }

    main_image = prop.main_image
    og_image_url = request.build_absolute_uri(main_image.url) if main_image else ""
    return render(
        request,
        "listings/detail.html",
        {
            "property": prop,
            "media_items": media_items,
            "canonical_url": canonical_url,
            "meta_description": _property_meta_description(prop),
            "og_image_url": og_image_url,
            "property_json_ld": _json_ld(breadcrumb_data),
        },
    )


def contact_page(request):
    form = TicketForm(request.POST or None)

    if request.method == "POST":
        # Honeypot ساده برای کاهش ارسال‌های خودکار؛ جایگزین rate limiting نیست.
        if request.POST.get("website"):
            return redirect("listings:contact")

        if is_contact_submission_rate_limited(request):
            messages.error(
                request,
                "تعداد درخواست‌های شما در مدت کوتاه زیاد است. لطفاً کمی بعد دوباره تلاش کنید.",
            )
            response = render(
                request,
                "listings/contact.html",
                {"ticket_form": form},
                status=429,
            )
            response["Retry-After"] = str(
                settings.CONTACT_SUBMISSION_WINDOW_SECONDS
            )
            return response

        if form.is_valid():
            form.save()
            messages.success(
                request,
                "تیکت شما با موفقیت ارسال شد. به‌زودی با شما تماس می‌گیریم.",
            )
            return redirect("listings:contact")

        messages.error(request, "لطفاً خطاهای فرم را بررسی و اصلاح کنید.")
        return render(
            request,
            "listings/contact.html",
            {"ticket_form": form},
            status=400,
        )

    return render(request, "listings/contact.html", {"ticket_form": form})



@admin_site.admin_view
def owner_account(request):
    """Let only the superuser edit their own basic account details."""
    if not request.user.is_superuser:
        raise PermissionDenied

    if request.method == "POST":
        form = OwnerAccountForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(
                request,
                "اطلاعات حساب مدیر اصلی با موفقیت ذخیره شد.",
                extra_tags=ADMIN_MESSAGE_TAG,
            )
            return redirect("owner_account")
    else:
        form = OwnerAccountForm(instance=request.user)

    context = admin_site.each_context(request)
    context.update({
        "title": "تنظیمات حساب مدیر اصلی",
        "form": form,
    })
    return render(request, "admin/owner_account.html", context)
