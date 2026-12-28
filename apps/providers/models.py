"""Clinicians and phlebotomists. Nobody takes work until verified."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.common.models import TimeStampedModel


class ProviderProfile(TimeStampedModel):
    class Kind(models.TextChoices):
        DOCTOR = "doctor"
        NURSE = "nurse"
        PHLEBOTOMIST = "phlebotomist"

    class LicenceBody(models.TextChoices):
        MDCN = "mdcn", "MDCN (doctors)"
        NMCN = "nmcn", "NMCN (nurses)"
        MLSCN = "mlscn", "MLSCN (lab scientists)"
        OTHER = "other", "Other"

    class Verification(models.TextChoices):
        PENDING = "pending"
        VERIFIED = "verified"
        REJECTED = "rejected"
        SUSPENDED = "suspended"

    # Each kind of provider must have the matching login role.
    ROLE_FOR_KIND = {
        Kind.DOCTOR: User.Role.DOCTOR,
        Kind.NURSE: User.Role.NURSE,
        Kind.PHLEBOTOMIST: User.Role.PHLEBOTOMIST,
    }

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="provider_profile")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    licence_body = models.CharField(max_length=10, choices=LicenceBody.choices)
    licence_number = models.CharField(max_length=50)
    specialty = models.CharField(max_length=100, blank=True)
    bio = models.TextField(blank=True)

    verification_status = models.CharField(max_length=10, choices=Verification.choices, default=Verification.PENDING)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    offers_home_visits = models.BooleanField(default=False)
    offers_video = models.BooleanField(default=False)
    offers_audio = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["licence_body", "licence_number"], name="uniq_licence"),
        ]
        permissions = [("verify_provider", "Can verify and suspend providers")]

    def __str__(self):
        return f"{self.user.phone} ({self.kind})"

    @property
    def is_verified(self) -> bool:
        return self.verification_status == self.Verification.VERIFIED

    def clean(self):
        expected = self.ROLE_FOR_KIND.get(self.kind)
        if expected and self.user_id and self.user.role != expected:
            raise ValidationError(f"A {self.kind} profile needs a user with the role '{expected}'.")

    def verify(self, by):
        self.verification_status = self.Verification.VERIFIED
        self.verified_by = by
        self.verified_at = timezone.now()
        self.save(update_fields=["verification_status", "verified_by", "verified_at", "updated_at"])

    def suspend(self, by):
        self.verification_status = self.Verification.SUSPENDED
        self.verified_by = by
        self.verified_at = timezone.now()
        self.save(update_fields=["verification_status", "verified_by", "verified_at", "updated_at"])


class ProviderAvailability(TimeStampedModel):
    """A recurring weekly window when a provider can take bookings."""

    class Weekday(models.IntegerChoices):
        MONDAY = 0
        TUESDAY = 1
        WEDNESDAY = 2
        THURSDAY = 3
        FRIDAY = 4
        SATURDAY = 5
        SUNDAY = 6

    provider = models.ForeignKey(ProviderProfile, on_delete=models.CASCADE, related_name="availability")
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        verbose_name_plural = "provider availability"
        ordering = ["weekday", "start_time"]
        constraints = [
            models.CheckConstraint(condition=Q(end_time__gt=F("start_time")), name="availability_end_after_start"),
        ]

    def __str__(self):
        return f"{self.get_weekday_display()} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


class Facility(TimeStampedModel):
    """A partner pharmacy or laboratory."""

    class Kind(models.TextChoices):
        PHARMACY = "pharmacy"
        LAB = "lab"

    STAFF_ROLE_FOR_KIND = {
        Kind.PHARMACY: User.Role.PHARMACY_STAFF,
        Kind.LAB: User.Role.LAB_STAFF,
    }

    kind = models.CharField(max_length=10, choices=Kind.choices)
    name = models.CharField(max_length=200)
    licence_number = models.CharField(max_length=50)
    phone = models.CharField(max_length=20, blank=True)
    address_line = models.CharField(max_length=255)
    lga = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    offers_delivery = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "facilities"
        constraints = [
            models.UniqueConstraint(fields=["kind", "licence_number"], name="uniq_facility_licence"),
        ]
        permissions = [("verify_facility", "Can verify and unverify facilities")]

    def __str__(self):
        return f"{self.name} ({self.kind})"


class FacilityStaff(TimeStampedModel):
    facility = models.ForeignKey(Facility, on_delete=models.CASCADE, related_name="staff")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="facility_memberships")

    class Meta:
        verbose_name_plural = "facility staff"
        constraints = [models.UniqueConstraint(fields=["facility", "user"], name="uniq_facility_staff")]

    def __str__(self):
        return f"{self.user.phone} at {self.facility.name}"

    def clean(self):
        if self.facility_id and self.user_id:
            expected = Facility.STAFF_ROLE_FOR_KIND[self.facility.kind]
            if self.user.role != expected:
                raise ValidationError(f"Staff at a {self.facility.kind} need the role '{expected}'.")