from django.shortcuts import render

# Create your views here.
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.bookings.serializers import SlotQuerySerializer
from apps.bookings.services import MODE_FLAG, available_slots

from .models import ProviderProfile
from .serializers import ProviderSerializer


class ProviderViewSet(viewsets.ReadOnlyModelViewSet):
    """Verified doctors and nurses that patients can choose from.

    Optional filter: ?mode=home|video|audio
    """

    serializer_class = ProviderSerializer

    def get_queryset(self):
        qs = ProviderProfile.objects.filter(
            verification_status=ProviderProfile.Verification.VERIFIED,
            kind__in=[ProviderProfile.Kind.DOCTOR, ProviderProfile.Kind.NURSE],
        ).select_related("user")
        # The ?mode= filter is for the list only. Slot search uses its own mode.
        mode = self.request.query_params.get("mode")
        if self.action == "list" and mode in MODE_FLAG:
            qs = qs.filter(**{MODE_FLAG[mode]: True})
        return qs.order_by("user__last_name", "user__first_name", "id")

    @action(detail=True, methods=["get"])
    def slots(self, request, pk=None):
        """Free start times on one day: ?service=GP_VIDEO&mode=video&date=2027-01-05"""
        provider = self.get_object()
        query = SlotQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        times = available_slots(provider=provider, service=data["service"], mode=data["mode"], day=data["date"])
        return Response(
            {
                "date": data["date"].isoformat(),
                "service": data["service"].code,
                "mode": data["mode"],
                "duration_min": data["service"].default_duration_min,
                "slots": [t.isoformat() for t in times],
            }
        )