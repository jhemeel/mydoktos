# Create your models here.
"""Patients (people receiving care), their addresses and allergies."""
from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.common.models import TimeStampedModel


class SavedAddress(TimeStampedModel):
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="addresses")
    label = models.CharField(max_length=50, blank=True)
    line1 = models.CharField(max_length=255)
    area = models.CharField(max_length=100, blank=True)
    lga = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    directions_note = models.TextField(blank=True)

    def __str__(self):
        return f"{self.label or 'Address'}: {self.line1}"


class Patient(TimeStampedModel):
    """The person receiving care. One account can manage several patients
    (a parent booking for an elderly mother, a child, and so on)."""

    class Sex(models.TextChoices):
        MALE = "M"
        FEMALE = "F"
        OTHER = "O"

    class Relationship(models.TextChoices):
        SELF = "self"
        CHILD = "child"
        PARENT = "parent"
        SPOUSE = "spouse"
        SIBLING = "sibling"
        OTHER = "other"

    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="patients")
    relationship = models.CharField(max_length=10, choices=Relationship.choices, default=Relationship.SELF)
    full_name = models.CharField(max_length=200)
    date_of_birth = models.DateField()
    sex = models.CharField(max_length=1, choices=Sex.choices)
    phone = models.CharField(max_length=20, blank=True)
    blood_group = models.CharField(max_length=3, blank=True)
    genotype = models.CharField(max_length=3, blank=True)
    emergency_contact_name = models.CharField(max_length=200, blank=True)
    emergency_contact_phone = models.CharField(max_length=20, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["account"],
                condition=Q(relationship="self"),
                name="one_self_patient_per_account",
            ),
        ]

    def __str__(self):
        return self.full_name


class Allergy(TimeStampedModel):
    class Severity(models.TextChoices):
        MILD = "mild"
        MODERATE = "moderate"
        SEVERE = "severe"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="allergies")
    substance = models.CharField(max_length=200)
    reaction = models.CharField(max_length=200, blank=True)
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.MODERATE)

    class Meta:
        verbose_name_plural = "allergies"

    def __str__(self):
        return f"{self.substance} ({self.severity})"