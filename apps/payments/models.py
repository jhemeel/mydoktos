from django.db import models

# Create your models here.
"""Invoices and payments. All money is stored in kobo (whole numbers)."""
from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.common.models import TimeStampedModel


class Invoice(TimeStampedModel):
    class Status(models.TextChoices):
        UNPAID = "unpaid"
        PAID = "paid"
        VOID = "void"

    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices")
    appointment = models.ForeignKey("bookings.Appointment", on_delete=models.PROTECT, related_name="invoices")
    currency = models.CharField(max_length=3, default="NGN")
    subtotal_kobo = models.PositiveBigIntegerField()
    insurance_covered_kobo = models.PositiveBigIntegerField(default=0)
    patient_due_kobo = models.PositiveBigIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNPAID)

    class Meta:
        constraints = [
            # An appointment has at most one live (non-void) invoice.
            models.UniqueConstraint(
                fields=["appointment"], condition=~Q(status="void"), name="one_live_invoice_per_appointment"
            ),
            models.CheckConstraint(
                condition=Q(patient_due_kobo=F("subtotal_kobo") - F("insurance_covered_kobo")),
                name="invoice_amounts_add_up",
            ),
        ]

    def __str__(self):
        return f"Invoice {self.id} ({self.status})"


class Payment(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        SUCCESS = "success"
        FAILED = "failed"
        # Money may have moved but we could not apply it safely. A person must review it.
        FLAGGED = "flagged"

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    gateway = models.CharField(max_length=20)
    reference = models.CharField(max_length=100, unique=True)
    amount_kobo = models.PositiveBigIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    gateway_payload = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            # An invoice can be settled by only one successful payment.
            models.UniqueConstraint(
                fields=["invoice"], condition=Q(status="success"), name="one_successful_payment_per_invoice"
            ),
        ]

    def __str__(self):
        return f"{self.reference} ({self.status})"