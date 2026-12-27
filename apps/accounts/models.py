from django.db import models

# Create your models here.
"""Login accounts and roles."""
import uuid

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from apps.common.models import TimeStampedModel


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, phone, password=None, **extra):
        if not phone:
            raise ValueError("A phone number is required")
        user = self.model(phone=phone, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("role", "admin")
        return self.create_user(phone, password, **extra)


class User(AbstractUser):
    """Login account. The phone number is the identity (OTP login later)."""

    class Role(models.TextChoices):
        PATIENT = "patient"
        DOCTOR = "doctor"
        NURSE = "nurse"
        PHLEBOTOMIST = "phlebotomist"
        PHARMACY_STAFF = "pharmacy_staff"
        LAB_STAFF = "lab_staff"
        SUPPORT = "support"
        ADMIN = "admin"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = None
    phone = models.CharField(max_length=20, unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.PATIENT)

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = []
    objects = UserManager()
    

class OTPChallenge(TimeStampedModel):
    """A one-time login code sent by SMS. Only a keyed hash of the code is kept."""

    phone = models.CharField(max_length=20, db_index=True)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["phone", "created_at"])]