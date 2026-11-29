from django.urls import path
from . import views

app_name = 'listings'

urlpatterns = [
    path('', views.property_list, name='list'),
    # Keep the original numeric URL available; it permanently redirects to the slug URL.
    path('property/<int:pk>/', views.property_detail, name='detail'),
    path('property/<int:pk>/<slug:slug>/', views.property_detail, name='detail_slug'),
    path('contact/', views.contact_page, name='contact'),
]
