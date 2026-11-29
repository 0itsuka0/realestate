from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from .models import Property


class StaticSitemap(Sitemap):
    changefreq = "monthly"
    priority = 0.6

    def items(self):
        return ("home", "contact")

    def location(self, item):
        if item == "home":
            return reverse("listings:list")
        return reverse("listings:contact")


class PropertySitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.8

    def items(self):
        return Property.objects.filter(status=Property.STATUS_ACTIVE).order_by("-updated_at", "-pk")

    def location(self, item):
        return reverse("listings:detail_slug", kwargs={"pk": item.pk, "slug": item.slug})

    def lastmod(self, item):
        return item.updated_at
