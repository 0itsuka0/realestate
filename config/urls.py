from django.contrib.sitemaps.views import sitemap
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from listings.admin_site import admin_site
from listings.views import owner_account, robots_txt
from listings.backup_views import (
    backup_center,
    download_backup,
    restore_apply,
    upload_abort,
    upload_chunk,
    upload_start,
    upload_verify,
)
from listings.direct_uploads import (
    commit_staged_image_uploads,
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
        'admin/media-upload/image/commit/',
        admin_site.admin_view(commit_staged_image_uploads),
        name='admin_media_upload_commit_images',
    ),
    path(
        'admin/media-upload/intent/',
        admin_site.admin_view(create_direct_upload_intent),
        name='admin_media_upload_intent',
    ),
    path('admin/account/', owner_account, name='owner_account'),
    path(
        'admin/backup-restore/',
        admin_site.admin_view(backup_center),
        name='backup_center',
    ),
    path(
        'admin/backup-restore/download/',
        admin_site.admin_view(download_backup),
        name='backup_download',
    ),
    path(
        'admin/backup-restore/upload/start/',
        admin_site.admin_view(upload_start),
        name='backup_upload_start',
    ),
    path(
        'admin/backup-restore/upload/chunk/',
        admin_site.admin_view(upload_chunk),
        name='backup_upload_chunk',
    ),
    path(
        'admin/backup-restore/upload/verify/',
        admin_site.admin_view(upload_verify),
        name='backup_upload_verify',
    ),
    path(
        'admin/backup-restore/apply/',
        admin_site.admin_view(restore_apply),
        name='backup_restore_apply',
    ),
    path(
        'admin/backup-restore/upload/abort/',
        admin_site.admin_view(upload_abort),
        name='backup_upload_abort',
    ),
    path('admin/', admin_site.urls),
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='sitemap'),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('', include('listings.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])