"""Booking rules. Everything that creates an appointment goes through here."""
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.providers.models import ProviderProfile

from .models import Appointment


class BookingError(Exception):
    """A booking rule was broken. The message is safe to show to the user."""


def active_appointments():
    """Appointments that currently occupy their time: confirmed ones, and
    unpaid ones that are still inside their payment window."""
    return Appointment.objects.filter(
        Q(
            status__in=[
                Appointment.Status.CONFIRMED,
                Appointment.Status.EN_ROUTE,
                Appointment.Status.IN_PROGRESS,
            ]
        )
        | Q(status=Appointment.Status.REQUESTED, hold_expires_at__gt=timezone.now())
    )


def has_conflict(appointment) -> bool:
    """Does another active appointment clash with this one, for the same
    provider or the same patient?"""
    who = Q(patient_id=appointment.patient_id)
    if appointment.provider_id:
        who |= Q(provider_id=appointment.provider_id)
    return (
        active_appointments()
        .filter(scheduled_start__lt=appointment.scheduled_end, scheduled_end__gt=appointment.scheduled_start)
        .exclude(pk=appointment.pk)
        .filter(who)
        .exists()
    )


def expire_unpaid_appointments(now=None) -> int:
    """Cancel bookings whose payment window has run out. Returns how many.
    Safe to run as often as you like, and from several places at once."""
    now = now or timezone.now()
    due = list(
        Appointment.objects.filter(status=Appointment.Status.REQUESTED, hold_expires_at__lte=now).values_list(
            "pk", flat=True
        )
    )
    cancelled = 0
    for pk in due:
        with transaction.atomic():
            appointment = Appointment.objects.select_for_update().get(pk=pk)
            # Look again under the lock: it may have been paid a moment ago.
            if appointment.status != Appointment.Status.REQUESTED or appointment.hold_expires_at > now:
                continue
            appointment.transition_to(
                Appointment.Status.CANCELLED, by=None, reason="Payment was not received in time."
            )
            cancelled += 1
    return cancelled


# Which provider setting allows which kind of appointment.
MODE_FLAG = {
    Appointment.Mode.HOME: "offers_home_visits",
    Appointment.Mode.VIDEO: "offers_video",
    Appointment.Mode.AUDIO: "offers_audio",
}


def is_bookable(provider) -> bool:
    """Verified doctors and nurses can take appointments."""
    return provider.is_verified and provider.kind in (
        ProviderProfile.Kind.DOCTOR,
        ProviderProfile.Kind.NURSE,
    )


def offers_mode(provider, mode) -> bool:
    return mode in MODE_FLAG and bool(getattr(provider, MODE_FLAG[mode]))


def available_slots(*, provider, service, mode, day):
    """Start times (timezone-aware) when this provider can be booked on `day`.

    The grid steps by the service's duration inside each weekly window. A slot
    is left out if it is too soon, or overlaps an active appointment. These are
    the same rules create_appointment enforces, so any slot returned here can
    actually be booked.
    """
    if not service.is_active or not is_bookable(provider) or not offers_mode(provider, mode):
        return []

    tz = timezone.get_current_timezone()
    duration = timedelta(minutes=service.default_duration_min)
    earliest = timezone.now() + timedelta(minutes=settings.BOOKING_MIN_LEAD_MINUTES)

    day_start = timezone.make_aware(datetime.combine(day, time.min), tz)
    day_end = day_start + timedelta(days=1)
    busy = list(
        active_appointments()
        .filter(
            provider=provider,
            scheduled_start__lt=day_end,
            scheduled_end__gt=day_start,
        )
        .values_list("scheduled_start", "scheduled_end")
    )

    slots = []
    for window in provider.availability.filter(weekday=day.weekday()):
        cursor = timezone.make_aware(datetime.combine(day, window.start_time), tz)
        window_end = timezone.make_aware(datetime.combine(day, window.end_time), tz)
        while cursor + duration <= window_end:
            end = cursor + duration
            if cursor >= earliest and not any(b_start < end and b_end > cursor for b_start, b_end in busy):
                slots.append(cursor)
            cursor += duration
    return sorted(set(slots))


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
    if not is_bookable(provider):
        raise BookingError("This provider cannot take bookings.")
    if not offers_mode(provider, mode):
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

    overlapping = active_appointments().filter(scheduled_start__lt=end, scheduled_end__gt=start)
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