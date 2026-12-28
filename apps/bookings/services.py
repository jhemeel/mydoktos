"""Booking rules. Everything that creates an appointment goes through here."""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.providers.models import ProviderProfile

from .models import Appointment


class BookingError(Exception):
    """A booking rule was broken. The message is safe to show to the user."""


ACTIVE_STATUSES = [
    Appointment.Status.REQUESTED,
    Appointment.Status.CONFIRMED,
    Appointment.Status.EN_ROUTE,
    Appointment.Status.IN_PROGRESS,
]

# Which provider setting allows which kind of appointment.
MODE_FLAG = {
    Appointment.Mode.HOME: "offers_home_visits",
    Appointment.Mode.VIDEO: "offers_video",
    Appointment.Mode.AUDIO: "offers_audio",
}


@transaction.atomic
def create_appointment(
    *, booked_by, patient, provider, service, mode, start, address=None, reason="", payer_type=Appointment.PayerType.SELF
):
    """Create an appointment, or raise BookingError saying why not."""
    if timezone.is_naive(start):
        raise BookingError("The appointment time must include a time zone.")

    # Lock this provider's row for the rest of the transaction, so two people
    # booking the same provider at the same moment are handled one at a time.
    provider = ProviderProfile.objects.select_for_update().select_related("user").get(pk=provider.pk)

    if booked_by.role != User.Role.PATIENT or patient.account_id != booked_by.id:
        raise BookingError("You can only book for patients on your own account.")
    if not service.is_active:
        raise BookingError("This service is not available.")
    if not provider.is_verified or provider.kind not in (
        ProviderProfile.Kind.DOCTOR,
        ProviderProfile.Kind.NURSE,
    ):
        raise BookingError("This provider cannot take bookings.")
    if mode not in MODE_FLAG or not getattr(provider, MODE_FLAG[mode]):
        raise BookingError("This provider does not offer that kind of appointment.")

    if mode == Appointment.Mode.HOME:
        if address is None or address.account_id != booked_by.id:
            raise BookingError("A home visit needs one of your saved addresses.")
    else:
        address = None

    earliest = timezone.now() + timedelta(minutes=settings.BOOKING_MIN_LEAD_MINUTES)
    if start < earliest:
        raise BookingError("That time is too soon. Please choose a later time.")

    end = start + timedelta(minutes=service.default_duration_min)

    # The whole appointment must fit inside one of the provider's weekly windows.
    local_start, local_end = timezone.localtime(start), timezone.localtime(end)
    fits = local_start.date() == local_end.date() and provider.availability.filter(
        weekday=local_start.weekday(),
        start_time__lte=local_start.time(),
        end_time__gte=local_end.time(),
    ).exists()
    if not fits:
        raise BookingError("The provider is not available at that time.")

    overlapping = Appointment.objects.filter(
        status__in=ACTIVE_STATUSES, scheduled_start__lt=end, scheduled_end__gt=start
    )
    if overlapping.filter(provider=provider).exists():
        raise BookingError("That time has just been taken. Please choose another.")
    if overlapping.filter(patient=patient).exists():
        raise BookingError("This patient already has an appointment at that time.")

    return Appointment.objects.create(
        patient=patient,
        booked_by=booked_by,
        provider=provider,
        service=service,
        mode=mode,
        payer_type=payer_type,
        price_kobo=service.base_price_kobo,
        scheduled_start=start,
        scheduled_end=end,
        address=address,
        reason=reason,
    )

