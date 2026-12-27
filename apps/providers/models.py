# Create your models here.
"""Clinicians and phlebotomists. Nobody takes work until verified."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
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