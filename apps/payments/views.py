from django.shortcuts import render

# Create your views here.
import logging

from rest_framework import mixins, viewsets
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .gateways import InvalidWebhook, get_gateway
from .models import Payment
from .serializers import PaymentSerializer
from .services import PaymentError, record_payment_result

logger = logging.getLogger(__name__)


class PaymentViewSet(mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Check the status of one of my payments, by its reference."""

    serializer_class = PaymentSerializer
    lookup_field = "reference"

    def get_queryset(self):
        return Payment.objects.filter(invoice__account=self.request.user).select_related("invoice__appointment")


class PaymentWebhookView(APIView):
    """Where the gateway reports the result of a payment.

    There is no login here: the gateway proves who it is with a signature,
    checked against the raw request body before anything is read from it.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def post(self, request, gateway):
        configured = get_gateway()
        if gateway != configured.name:
            raise NotFound()
        try:
            result = configured.parse_webhook(request.body, request.headers)
        except InvalidWebhook:
            logger.warning("Rejected a %s webhook with a bad signature or body", gateway)
            return Response({"detail": "Invalid webhook."}, status=400)
        try:
            record_payment_result(
                reference=result.reference,
                succeeded=result.succeeded,
                amount_kobo=result.amount_kobo,
                payload=result.payload,
            )
        except PaymentError:
            # A valid, signed message about a payment we don't know. Answer 200 so the
            # gateway doesn't keep retrying, but leave a trace for us.
            logger.warning("Webhook for unknown payment reference %s", result.reference)
        return Response({"received": True})