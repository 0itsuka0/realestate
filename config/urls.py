from django.contrib.sitemaps.views import sitemap
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from listings.admin_site import admin_site
from listings.views import owner_account, robots_txt
from listings.direct_uploads import (
    create_direct_upload_intent,
    create_optimized_image_upload,
)
from listings.sitemaps import PropertySitemap, StaticSitemap

sitemaps = {
    "static": StaticSitemap,
    "properties": PropertySitemap,
}

urlpatterns = [
    path(
        'admin/media-upload/image/',
        admin_site.admin_view(create_optimized_image_upload),
        name='admin_media_upload_image',
    ),
    path(
        'admin/media-upload/intent/',
        admin_site.admin_view(create_direct_upload_intent),
        name='admin_media_upload_intent',
    ),
    path('admin/account/', owner_account, name='owner_account'),
    path('admin/', admin_site.urls),
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='sitemap'),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('', include('listings.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])