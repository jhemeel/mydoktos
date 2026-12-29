from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import PaymentViewSet, PaymentWebhookView

router = DefaultRouter()
router.register("payments", PaymentViewSet, basename="payment")

urlpatterns = [
    # Listed before the router so "webhook" is never mistaken for a payment reference.
    path("payments/webhook/<str:gateway>/", PaymentWebhookView.as_view(), name="payment-webhook"),
] + router.urls