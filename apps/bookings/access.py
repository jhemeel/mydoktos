"""Who may see which appointments."""
from apps.accounts.models import User
from apps.patients.access import CARE_STATUSES, verified_clinician_profile

from .models import Appointment


def visible_appointments(user):
    """The appointments this user may see, as a queryset.

    - A patient account sees the appointments it booked.
    - A verified doctor or nurse sees their own confirmed (or later) appointments.
    - Everyone else sees none.
    """
    none = Appointment.objects.none()
    if user is None or not user.is_authenticated or not user.is_active:
        return none

    if user.role == User.Role.PATIENT:
        return Appointment.objects.filter(booked_by=user)

    if user.role in (User.Role.DOCTOR, User.Role.NURSE):
        profile = verified_clinician_profile(user)
        if profile is None:
            return none
        return Appointment.objects.filter(provider=profile, status__in=CARE_STATUSES)

    return none


def is_assigned_provider(user, appointment) -> bool:
    """Is this user the verified doctor or nurse the appointment is assigned to?"""
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if user.role not in (User.Role.DOCTOR, User.Role.NURSE):
        return False
    profile = verified_clinician_profile(user)
    return profile is not None and appointment.provider_id == profile.pk