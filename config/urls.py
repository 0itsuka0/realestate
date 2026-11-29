from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from listings.views import owner_account
from listings.admin_site import admin_site

urlpatterns = [
    path('admin/account/', owner_account, name='owner_account'),
    path('admin/', admin_site.urls),
    path('', include('listings.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATICFILES_DIRS[0])