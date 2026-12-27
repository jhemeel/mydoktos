"""Who may see which patient. One place decides, and everything uses it.

Rules so far:
- A patient account sees the patients it manages (itself, family members).
- Everyone else sees nobody. Deny by default.

Later we add care-relationship rules for doctors, nurses, phlebotomists,
pharmacy staff and lab staff, once those apps exist. Support and admin roles
are meant to see no clinical data through this path.
"""
from apps.accounts.models import User

from .models import Patient


def visible_patients(user):
    """The patients this user may see, as a queryset."""
    if user is None or not user.is_authenticated or not user.is_active:
        return Patient.objects.none()

    if user.role == User.Role.PATIENT:
        return Patient.objects.filter(account=user)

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