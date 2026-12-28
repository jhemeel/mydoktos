"""Who may see which patient. One place decides, and everything uses it.

Rules so far:
- A patient account sees the patients it manages (itself, family members).
- A verified doctor or nurse sees the patients who have a confirmed (or
  later) appointment with them. Requested, cancelled and no-show appointments
  give no access.
- Everyone else sees nobody. Deny by default.

Later we add rules for phlebotomists, pharmacy staff and lab staff, once those
apps exist. Support and admin roles are meant to see no clinical data through
this path.
"""
from apps.accounts.models import User
from apps.bookings.models import Appointment
from apps.providers.models import ProviderProfile

from .models import Patient

# Appointment statuses that give the assigned clinician access to the patient.
CARE_STATUSES = [
    Appointment.Status.CONFIRMED,
    Appointment.Status.EN_ROUTE,
    Appointment.Status.IN_PROGRESS,
    Appointment.Status.COMPLETED,
]


def _verified_clinician_profile(user):
    """The user's provider profile, if they are a verified doctor or nurse
    whose role matches their profile. Otherwise None."""
    profile = getattr(user, "provider_profile", None)
    if profile is None or not profile.is_verified:
        return None
    if ProviderProfile.ROLE_FOR_KIND.get(profile.kind) != user.role:
        return None
    if profile.kind not in (ProviderProfile.Kind.DOCTOR, ProviderProfile.Kind.NURSE):
        return None
    return profile


def visible_patients(user):
    """The patients this user may see, as a queryset."""
    if user is None or not user.is_authenticated or not user.is_active:
        return Patient.objects.none()

    if user.role == User.Role.PATIENT:
        return Patient.objects.filter(account=user)

    if user.role in (User.Role.DOCTOR, User.Role.NURSE):
        profile = _verified_clinician_profile(user)
        if profile is None:
            return Patient.objects.none()
        return Patient.objects.filter(
            appointments__provider=profile,
            appointments__status__in=CARE_STATUSES,
        ).distinct()

    return Patient.objects.none()


def can_view_patient(user, patient) -> bool:
    return visible_patients(user).filter(pk=patient.pk).exists()


def can_edit_patient(user, patient) -> bool:
    """Only the account that manages a patient may edit their details."""
    return (
        user is not None
        and user.is_authenticated
        and user.is_active
        and user.role == User.Role.PATIENT
        and patient.account_id == user.id
    )