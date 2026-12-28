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

def make_address(account=None, **extra):
    from apps.patients.models import SavedAddress

    account = account or make_user()
    defaults = dict(line1="12 Test Road", state="Lagos")
    defaults.update(extra)
    return SavedAddress.objects.create(account=account, **defaults)


def make_service(code="GP_VIDEO", price=500000):
    from apps.bookings.models import Service

    service, _ = Service.objects.get_or_create(
        code=code, defaults=dict(name=f"Service {code}", base_price_kobo=price)
    )
    return service


def make_appointment(patient=None, provider=None, mode="video", status="confirmed", **extra):
    """An appointment tomorrow. Home visits automatically get an address."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.bookings.models import Appointment

    patient = patient or make_patient()
    if provider is None:
        _, provider = make_provider()
    if mode == "home" and "address" not in extra:
        extra["address"] = make_address(patient.account)
    start = timezone.now() + timedelta(days=1)
    defaults = dict(
        patient=patient,
        booked_by=patient.account,
        provider=provider,
        service=make_service(),
        mode=mode,
        status=status,
        price_kobo=500000,
        scheduled_start=start,
        scheduled_end=start + timedelta(minutes=30),
    )
    defaults.update(extra)
    return Appointment.objects.create(**defaults)

def make_facility(kind="pharmacy", verified=True):
    from apps.providers.models import Facility

    return Facility.objects.create(
        kind=kind,
        name=f"Facility {_next()}",
        licence_number=f"F{_next()}",
        address_line="1 Test Street",
        state="Lagos",
        is_verified=verified,
    )


def make_staff(facility):
    """A staff user linked to a facility, with the role that fits its kind."""
    from apps.providers.models import Facility, FacilityStaff

    user = make_user(role=Facility.STAFF_ROLE_FOR_KIND[facility.kind])
    FacilityStaff.objects.create(facility=facility, user=user)
    return user

def make_bookable_provider(kind="doctor", modes=("video", "audio", "home"), weekdays=range(7), start=None, end=None):
    """A verified provider who offers the given modes and works the given
    weekdays between start and end (default 08:00-18:00). Returns (user, profile)."""
    from datetime import time

    from apps.providers.models import ProviderAvailability

    start = start or time(8, 0)
    end = end or time(18, 0)
    user, profile = make_provider(kind=kind)
    profile.offers_video = "video" in modes
    profile.offers_audio = "audio" in modes
    profile.offers_home_visits = "home" in modes
    profile.save()
    for day in weekdays:
        ProviderAvailability.objects.create(provider=profile, weekday=day, start_time=start, end_time=end)
    return user, profile


def local_time(days_ahead=3, hour=10, minute=0):
    """A timezone-aware datetime in the project time zone, some days from now."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from django.conf import settings
    from django.utils import timezone

    tz = ZoneInfo(settings.TIME_ZONE)
    day = timezone.localtime(timezone.now(), tz).date() + timedelta(days=days_ahead)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)