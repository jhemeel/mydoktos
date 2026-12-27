"""Small helpers for building test data."""
from apps.accounts.models import User
from apps.patients.models import Patient

_counter = {"n": 0}


def _next():
    _counter["n"] += 1
    return _counter["n"]


def make_user(role=User.Role.PATIENT, **extra):
    user = User(phone=f"+23480{_next():08d}", role=role, **extra)
    user.set_unusable_password()
    user.save()
    return user


def make_patient(account=None, **extra):
    account = account or make_user()
    defaults = dict(
        full_name=f"Patient {_next()}",
        date_of_birth="1990-01-01",
        sex="F",
        relationship="other",
    )
    defaults.update(extra)
    return Patient.objects.create(account=account, **defaults)

def make_provider(kind="doctor", verified=True, licence_body="mdcn"):
    """A provider user with a profile. Returns (user, profile)."""
    from apps.providers.models import ProviderProfile

    user = make_user(role=ProviderProfile.ROLE_FOR_KIND[kind])
    profile = ProviderProfile.objects.create(
        user=user,
        kind=kind,
        licence_body=licence_body,
        licence_number=f"LIC{_next()}",
    )
    if verified:
        profile.verify(by=make_user(role=User.Role.ADMIN))
    return user, profile