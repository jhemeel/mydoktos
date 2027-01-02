from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from apps.patients.models import Patient, SavedAddress
from apps.providers.models import ProviderProfile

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


class AppointmentCreateSerializer(serializers.Serializer):
    """What a patient sends to book. Price, status and who booked are never
    taken from the client."""

    patient = serializers.PrimaryKeyRelatedField(
        queryset=Patient.objects.none(), error_messages={"does_not_exist": "Patient not found."}
    )
    provider = serializers.PrimaryKeyRelatedField(
        queryset=ProviderProfile.objects.none(), error_messages={"does_not_exist": "Provider not found."}
    )
    service = serializers.SlugRelatedField(slug_field="code", queryset=Service.objects.filter(is_active=True))
    mode = serializers.ChoiceField(choices=Appointment.Mode.choices)
    start = serializers.DateTimeField()  # a time without an offset is read as local (Lagos) time
    address = serializers.PrimaryKeyRelatedField(
        queryset=SavedAddress.objects.none(),
        required=False,
        allow_null=True,
        error_messages={"does_not_exist": "Address not found."},
    )
    reason = serializers.CharField(required=False, allow_blank=True, max_length=1000)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.context["request"].user
        # Only choices this user may use, so "not yours" looks the same as "doesn't exist".
        self.fields["patient"].queryset = Patient.objects.filter(account=user)
        self.fields["address"].queryset = SavedAddress.objects.filter(account=user)
        self.fields["provider"].queryset = ProviderProfile.objects.filter(
            verification_status=ProviderProfile.Verification.VERIFIED,
            kind__in=[ProviderProfile.Kind.DOCTOR, ProviderProfile.Kind.NURSE],
        )


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class AppointmentSerializer(serializers.ModelSerializer):
    patient = serializers.SerializerMethodField()
    provider = serializers.SerializerMethodField()
    service = serializers.SerializerMethodField()
    address = serializers.SerializerMethodField()
    payment_due_by = serializers.SerializerMethodField()

    class Meta:
        model = Appointment
        fields = [
            "id", "status", "mode", "payer_type", "price_kobo", "scheduled_start", "scheduled_end",
            "patient", "provider", "service", "address", "reason", "cancelled_reason", "payment_due_by",
            "created_at",
        ]

    def get_payment_due_by(self, appt):
        """While unpaid, the time by which payment must be made. Otherwise null."""
        return appt.hold_expires_at if appt.status == Appointment.Status.REQUESTED else None

    def get_patient(self, appt):
        return {"id": str(appt.patient_id), "full_name": appt.patient.full_name}

    def get_provider(self, appt):
        if appt.provider is None:
            return None
        return {"id": str(appt.provider_id), "name": appt.provider.user.get_full_name(), "kind": appt.provider.kind}

    def get_service(self, appt):
        return {"code": appt.service.code, "name": appt.service.name}

    def get_address(self, appt):
        a = appt.address
        if a is None:
            return None
        return {
            "line1": a.line1, "area": a.area, "lga": a.lga, "state": a.state,
            "latitude": a.latitude, "longitude": a.longitude, "directions_note": a.directions_note,
        }