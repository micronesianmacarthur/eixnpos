from django.urls import path

from . import views

urlpatterns = [
    path('pricing/', views.pricing_settings_view, name='pricing-settings'),
    path('customers/', views.customer_settings_view, name='customer-settings'),
]
