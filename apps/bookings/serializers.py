from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from .models import Appointment, Service


class ServiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Service
        fields = ["id", "code", "name", "description", "default_duration_min", "base_price_kobo"]


class SlotQuerySerializer(serializers.Serializer):
    """The query string of a slot search: ?service=GP_VIDEO&mode=video&date=2027-01-05"""

    service = serializers.CharField()
    mode = serializers.ChoiceField(choices=Appointment.Mode.choices)
    date = serializers.DateField()

    def validate_service(self, code):
        try:
            return Service.objects.get(code=code, is_active=True)
        except Service.DoesNotExist:
            raise serializers.ValidationError("Unknown or unavailable service.")

    def validate_date(self, value):
        today = timezone.localdate()
        if value < today:
            raise serializers.ValidationError("The date cannot be in the past.")
        if value > today + timedelta(days=settings.BOOKING_MAX_ADVANCE_DAYS):
            raise serializers.ValidationError(
                f"You can only look {settings.BOOKING_MAX_ADVANCE_DAYS} days ahead."
            )
        return value