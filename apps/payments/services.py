"""Money rules. Everything that creates or settles a payment goes through here."""
import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.bookings.models import Appointment
from apps.bookings.services import has_conflict

from .gateways import get_gateway
from .models import Invoice, Payment


class PaymentError(Exception):
    """A payment rule was broken. The message is safe to show to the user."""


def get_or_create_invoice(appointment) -> Invoice:
    """The appointment's live invoice, creating it if there is none yet."""
    live = Invoice.objects.filter(appointment=appointment).exclude(status=Invoice.Status.VOID)
    invoice = live.first()
    if invoice is not None:
        return invoice
    try:
        with transaction.atomic():
            return Invoice.objects.create(
                account=appointment.booked_by,
                appointment=appointment,
                subtotal_kobo=appointment.price_kobo,
                insurance_covered_kobo=0,
                patient_due_kobo=appointment.price_kobo,
            )
    except IntegrityError:
        # Someone else created it a moment ago; use theirs.
        return live.get()


@transaction.atomic
def start_payment(invoice) -> Payment:
    """Begin a payment attempt. The patient may retry, so an invoice can have
    several pending payments; only one can ever succeed."""
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    appointment = Appointment.objects.select_for_update().get(pk=invoice.appointment_id)

    if invoice.status != Invoice.Status.UNPAID:
        raise PaymentError("This invoice is not waiting for payment.")
    if appointment.status != Appointment.Status.REQUESTED:
        raise PaymentError("This appointment is no longer waiting for payment.")
    if appointment.hold_expires_at <= timezone.now():
        raise PaymentError("This booking has expired. Please book again.")
    if invoice.patient_due_kobo <= 0:
        raise PaymentError("There is nothing to pay.")

    gateway = get_gateway()
    payment = Payment(
        invoice=invoice,
        gateway=gateway.name,
        reference="MYD-" + uuid.uuid4().hex[:20].upper(),
        amount_kobo=invoice.patient_due_kobo,
    )
    payment.gateway_payload = {"checkout": gateway.create_checkout(payment)}
    payment.save()
    appointment.extend_hold_for_payment()
    return payment


def _flag(payment, reason):
    payment.status = Payment.Status.FLAGGED
    payment.gateway_payload = {**payment.gateway_payload, "flag_reason": reason}
    payment.save(update_fields=["status", "gateway_payload", "updated_at"])
    return payment


@transaction.atomic
def record_payment_result(*, reference, succeeded, amount_kobo=None, payload=None) -> Payment:
    """Apply the gateway's verdict on a payment. Safe to call twice with the
    same reference: a payment that has already been settled is left alone.

    On success the invoice is marked paid and the appointment is confirmed. If
    anything doesn't add up (wrong amount, appointment already cancelled, paid
    twice, time taken by someone else) the payment is FLAGGED for a person to
    review, and nothing else changes.
    """
    try:
        payment = Payment.objects.select_for_update().get(reference=reference)
    except Payment.DoesNotExist:
        raise PaymentError("Unknown payment reference.")

    if payment.status != Payment.Status.PENDING:
        return payment  # a repeated notification

    payment.gateway_payload = {**payment.gateway_payload, "result": payload or {}}

    if not succeeded:
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=["status", "gateway_payload", "updated_at"])
        return payment

    if amount_kobo != payment.amount_kobo:
        return _flag(payment, f"Gateway reported {amount_kobo} kobo; expected {payment.amount_kobo}.")

    invoice = Invoice.objects.select_for_update().get(pk=payment.invoice_id)
    appointment = Appointment.objects.select_for_update().get(pk=invoice.appointment_id)

    if invoice.status != Invoice.Status.UNPAID:
        return _flag(payment, "The invoice was already settled. This looks like a double payment.")
    if appointment.status != Appointment.Status.REQUESTED:
        return _flag(payment, f"The appointment is '{appointment.status}', not waiting for payment. Refund needed.")

    # Paid after the hold ran out: fine if the time is still free, otherwise it needs a refund.
    if appointment.hold_expires_at <= timezone.now() and has_conflict(appointment):
        return _flag(payment, "The booking expired and its time has since been taken. Refund needed.")

    payment.status = Payment.Status.SUCCESS
    payment.paid_at = timezone.now()
    payment.save(update_fields=["status", "paid_at", "gateway_payload", "updated_at"])
    invoice.status = Invoice.Status.PAID
    invoice.save(update_fields=["status", "updated_at"])
    appointment.transition_to(Appointment.Status.CONFIRMED, by=None)
    return payment