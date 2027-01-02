"""Services offered, appointments and their status history."""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.common.models import TimeStampedModel, UUIDModel


class InvalidTransition(Exception):
    """The appointment cannot move to that status right now."""


def default_hold_expiry():
    """When an unpaid booking stops holding its time slot."""
    return timezone.now() + timedelta(minutes=settings.BOOKING_PAYMENT_WINDOW_MINUTES)


class Service(TimeStampedModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    default_duration_min = models.PositiveIntegerField(default=30)
    base_price_kobo = models.PositiveBigIntegerField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Appointment(TimeStampedModel):
    class Mode(models.TextChoices):
        HOME = "home"
        VIDEO = "video"
        AUDIO = "audio"

    class Status(models.TextChoices):
        REQUESTED = "requested"
        CONFIRMED = "confirmed"
        EN_ROUTE = "en_route"
        IN_PROGRESS = "in_progress"
        COMPLETED = "completed"
        CANCELLED = "cancelled"
        NO_SHOW = "no_show"

    class PayerType(models.TextChoices):
        SELF = "self"
        INSURANCE = "insurance"

    # Where each status may go next. Anything not listed is not allowed.
    TRANSITIONS = {
        Status.REQUESTED: {Status.CONFIRMED, Status.CANCELLED},
        Status.CONFIRMED: {Status.EN_ROUTE, Status.IN_PROGRESS, Status.CANCELLED, Status.NO_SHOW},
        Status.EN_ROUTE: {Status.IN_PROGRESS, Status.CANCELLED, Status.NO_SHOW},
        Status.IN_PROGRESS: {Status.COMPLETED},
        Status.COMPLETED: set(),
        Status.CANCELLED: set(),
        Status.NO_SHOW: set(),
    }

    patient = models.ForeignKey("patients.Patient", on_delete=models.PROTECT, related_name="appointments")
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="appointments_booked"
    )
    provider = models.ForeignKey(
        "providers.ProviderProfile", null=True, blank=True, on_delete=models.SET_NULL, related_name="appointments"
    )
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="appointments")
    mode = models.CharField(max_length=10, choices=Mode.choices)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.REQUESTED)
    payer_type = models.CharField(max_length=10, choices=PayerType.choices, default=PayerType.SELF)
    price_kobo = models.PositiveBigIntegerField()  # price when booked; later price changes don't affect it
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    address = models.ForeignKey(
        "patients.SavedAddress", null=True, blank=True, on_delete=models.PROTECT, related_name="appointments"
    )
    reason = models.TextField(blank=True)
    cancelled_reason = models.TextField(blank=True)
    # While requested (unpaid), the booking holds its slot until this time.
    hold_expires_at = models.DateTimeField(default=default_hold_expiry)

    class Meta:
        indexes = [
            models.Index(fields=["provider", "scheduled_start"]),
            models.Index(fields=["patient", "scheduled_start"]),
            models.Index(fields=["status"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(scheduled_end__gt=F("scheduled_start")), name="appt_end_after_start"),
            models.CheckConstraint(
                condition=~Q(mode="home") | Q(address__isnull=False), name="appt_home_needs_address"
            ),
        ]

    def __str__(self):
        return f"{self.service.name} on {self.scheduled_start:%Y-%m-%d %H:%M} ({self.status})"

    def clean(self):
        if self.patient_id and self.booked_by_id and self.patient.account_id != self.booked_by_id:
            raise ValidationError("Appointments can only be booked by the account that manages the patient.")
        if self.address_id and self.booked_by_id and self.address.account_id != self.booked_by_id:
            raise ValidationError("The address must belong to the account making the booking.")

    def extend_hold_for_payment(self):
        """A payment attempt keeps the slot a little longer, up to a hard limit."""
        now = timezone.now()
        extended = max(self.hold_expires_at, now + timedelta(minutes=settings.BOOKING_PAYMENT_EXTENSION_MINUTES))
        limit = self.created_at + timedelta(minutes=settings.BOOKING_MAX_HOLD_MINUTES)
        self.hold_expires_at = min(extended, limit)
        self.save(update_fields=["hold_expires_at", "updated_at"])

    def transition_to(self, new_status, by=None, reason=""):
        """Move to a new status if the rules allow it, and record the change."""
        with transaction.atomic():
            # Re-read with a lock, so two requests can't both move the same appointment.
            current = type(self).objects.select_for_update().get(pk=self.pk)
            old = current.status
            if new_status not in self.TRANSITIONS.get(old, set()):
                raise InvalidTransition(f"An appointment that is '{old}' cannot become '{new_status}'.")
            if new_status == self.Status.EN_ROUTE and current.mode != self.Mode.HOME:
                raise InvalidTransition("Only home visits can be marked 'en route'.")
            if new_status == self.Status.CANCELLED and not reason:
                raise InvalidTransition("A reason is required to cancel an appointment.")

            current.status = new_status
            update_fields = ["status", "updated_at"]
            if new_status == self.Status.CANCELLED:
                current.cancelled_reason = reason
                update_fields.append("cancelled_reason")
            current.save(update_fields=update_fields)
            AppointmentStatusChange.objects.create(
                appointment=current, from_status=old, to_status=new_status, changed_by=by
            )
        self.refresh_from_db()


class AppointmentStatusChange(UUIDModel):
    """Every status change, kept for disputes and audits. Never edited."""

    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="status_changes")
    from_status = models.CharField(max_length=15)
    to_status = models.CharField(max_length=15)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Status history cannot be changed.")
        super().save(*args, **kwargs)