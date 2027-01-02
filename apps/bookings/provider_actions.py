"""What a doctor or nurse can do with an appointment, and when.

Each function checks the time rules, then makes the status change through
Appointment.transition_to, which records who did it. Callers must already
have checked that the user is the assigned provider (see access.py).
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import Appointment, InvalidTransition
from .services import BookingError

S = Appointment.Status


def _move(appointment, new_status, by):
    try:
        appointment.transition_to(new_status, by=by)
    except InvalidTransition as exc:
        raise BookingError(str(exc))


def mark_en_route(appointment, *, by):
    """Home visits only: the provider has set off."""
    if appointment.mode != Appointment.Mode.HOME:
        raise BookingError("Only home visits can be marked as 'on the way'.")
    if appointment.status != S.CONFIRMED:
        raise BookingError("Only a confirmed appointment can be marked as 'on the way'.")
    earliest = appointment.scheduled_start - timedelta(minutes=settings.BOOKING_EN_ROUTE_EARLY_MINUTES)
    if timezone.now() < earliest:
        raise BookingError("It is too early to set off for this visit.")
    _move(appointment, S.EN_ROUTE, by)


def start_appointment(appointment, *, by):
    """Begin the consultation or visit."""
    if appointment.status not in (S.CONFIRMED, S.EN_ROUTE):
        raise BookingError("Only a confirmed appointment can be started.")
    now = timezone.now()
    opens = appointment.scheduled_start - timedelta(minutes=settings.BOOKING_START_EARLY_MINUTES)
    closes = appointment.scheduled_end + timedelta(minutes=settings.BOOKING_START_LATE_MINUTES)
    if now < opens:
        raise BookingError("It is too early to start this appointment.")
    if now > closes:
        raise BookingError("The time for this appointment has passed.")
    _move(appointment, S.IN_PROGRESS, by)


def complete_appointment(appointment, *, by):
    if appointment.status != S.IN_PROGRESS:
        raise BookingError("Only an appointment in progress can be completed.")
    _move(appointment, S.COMPLETED, by)


def mark_no_show(appointment, *, by):
    """The patient did not turn up (or was not there for a home visit)."""
    if appointment.status not in (S.CONFIRMED, S.EN_ROUTE):
        raise BookingError("Only an appointment that has not started can be marked as a no-show.")
    opens = appointment.scheduled_start + timedelta(minutes=settings.BOOKING_NO_SHOW_GRACE_MINUTES)
    if timezone.now() < opens:
        raise BookingError("Please allow the patient a little more time before reporting a no-show.")
    _move(appointment, S.NO_SHOW, by)