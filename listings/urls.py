from django.urls import path
from . import views

app_name = 'listings'

urlpatterns = [
    path('', views.property_list, name='list'),
    path('property/<int:pk>/<str:slug>/', views.property_detail, name='detail_slug'),
    path('contact/', views.contact_page, name='contact'),
]
