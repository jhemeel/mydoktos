from django.test import TestCase

# Create your tests here.
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.bookings.models import Appointment, AppointmentStatusChange
from apps.common.testing import make_appointment, make_patient, make_provider
from apps.patients.access import can_view_patient
from apps.payments.models import Invoice, Payment
from apps.payments.services import PaymentError, get_or_create_invoice, record_payment_result, start_payment

S = Appointment.Status


class PaymentTestCase(TestCase):
    def setUp(self):
        self.doctor_user, self.doctor = make_provider("doctor")
        self.patient = make_patient()
        self.appt = make_appointment(self.patient, self.doctor, status=S.REQUESTED, price_kobo=500000)

    def pay(self, payment, **overrides):
        args = dict(reference=payment.reference, succeeded=True, amount_kobo=payment.amount_kobo, payload={"id": 1})
        args.update(overrides)
        return record_payment_result(**args)

    def new_payment(self):
        return start_payment(get_or_create_invoice(self.appt))


class InvoiceTests(PaymentTestCase):
    def test_invoice_copies_the_price_and_belongs_to_the_booker(self):
        invoice = get_or_create_invoice(self.appt)
        self.assertEqual(invoice.account, self.patient.account)
        self.assertEqual(
            (invoice.subtotal_kobo, invoice.insurance_covered_kobo, invoice.patient_due_kobo), (500000, 0, 500000)
        )
        self.assertEqual((invoice.status, invoice.currency), ("unpaid", "NGN"))

    def test_asking_twice_gives_the_same_invoice(self):
        self.assertEqual(get_or_create_invoice(self.appt).pk, get_or_create_invoice(self.appt).pk)
        self.assertEqual(Invoice.objects.count(), 1)

    def test_a_void_invoice_can_be_replaced(self):
        old = get_or_create_invoice(self.appt)
        old.status = Invoice.Status.VOID
        old.save()
        new = get_or_create_invoice(self.appt)
        self.assertNotEqual(old.pk, new.pk)

    def test_database_refuses_two_live_invoices_for_one_appointment(self):
        get_or_create_invoice(self.appt)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Invoice.objects.create(
                account=self.patient.account, appointment=self.appt,
                subtotal_kobo=1, insurance_covered_kobo=0, patient_due_kobo=1,
            )

    def test_database_refuses_amounts_that_do_not_add_up(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Invoice.objects.create(
                account=self.patient.account, appointment=self.appt,
                subtotal_kobo=1000, insurance_covered_kobo=200, patient_due_kobo=1000,
            )


class StartPaymentTests(PaymentTestCase):
    def test_creates_a_pending_payment_for_the_amount_due(self):
        payment = self.new_payment()
        self.assertEqual((payment.status, payment.amount_kobo, payment.gateway), ("pending", 500000, "fake"))
        self.assertTrue(payment.reference.startswith("MYD-"))
        self.assertIn(payment.reference, payment.gateway_payload["checkout"]["checkout_url"])

    def test_a_retry_makes_a_new_payment_with_a_new_reference(self):
        first, second = self.new_payment(), self.new_payment()
        self.assertNotEqual(first.reference, second.reference)
        self.assertEqual(Payment.objects.count(), 2)

    def test_not_allowed_once_the_appointment_is_no_longer_waiting(self):
        invoice = get_or_create_invoice(self.appt)
        for status in (S.CONFIRMED, S.CANCELLED, S.COMPLETED):
            with self.subTest(status=status):
                Appointment.objects.filter(pk=self.appt.pk).update(status=status)
                with self.assertRaises(PaymentError):
                    start_payment(invoice)

    def test_not_allowed_for_an_invoice_that_is_already_paid(self):
        payment = self.new_payment()
        self.pay(payment)
        with self.assertRaises(PaymentError):
            start_payment(payment.invoice)

    def test_nothing_to_pay_is_refused(self):
        invoice = get_or_create_invoice(self.appt)
        Invoice.objects.filter(pk=invoice.pk).update(subtotal_kobo=0, patient_due_kobo=0)
        with self.assertRaises(PaymentError):
            start_payment(invoice)


class SettlementTests(PaymentTestCase):
    def test_success_confirms_the_appointment_and_records_everything(self):
        payment = self.pay(self.new_payment())
        payment.refresh_from_db()
        self.appt.refresh_from_db()
        self.assertEqual(payment.status, "success")
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(payment.invoice.status, "paid")
        self.assertEqual(self.appt.status, S.CONFIRMED)
        change = AppointmentStatusChange.objects.get()
        self.assertEqual((change.from_status, change.to_status, change.changed_by), ("requested", "confirmed", None))

    def test_the_gateway_response_is_kept_for_the_record(self):
        payment = self.pay(self.new_payment(), payload={"gateway_id": "abc123"})
        self.assertEqual(payment.gateway_payload["result"], {"gateway_id": "abc123"})

    def test_a_failed_payment_changes_nothing_else_and_can_be_retried(self):
        failed = self.pay(self.new_payment(), succeeded=False, amount_kobo=None)
        self.assertEqual(failed.status, "failed")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.REQUESTED)
        self.assertEqual(failed.invoice.status, "unpaid")
        retry = self.pay(self.new_payment())
        self.assertEqual(retry.status, "success")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.CONFIRMED)

    def test_a_repeated_success_notification_does_nothing_more(self):
        payment = self.new_payment()
        self.pay(payment)
        again = self.pay(payment)
        self.assertEqual(again.status, "success")
        self.assertEqual(AppointmentStatusChange.objects.count(), 1)
        self.assertEqual(Payment.objects.filter(status="success").count(), 1)

    def test_a_late_failure_notice_does_not_undo_a_success(self):
        payment = self.new_payment()
        self.pay(payment)
        late = self.pay(payment, succeeded=False, amount_kobo=None)
        self.assertEqual(late.status, "success")
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.CONFIRMED)

    def test_unknown_reference_is_an_error(self):
        with self.assertRaises(PaymentError):
            record_payment_result(reference="NOPE", succeeded=True, amount_kobo=1)


class FlaggedPaymentTests(PaymentTestCase):
    def assertNothingApplied(self, payment):
        payment.refresh_from_db()
        self.appt.refresh_from_db()
        self.assertEqual(payment.status, "flagged")
        self.assertIn("flag_reason", payment.gateway_payload)
        self.assertEqual(payment.invoice.status, "unpaid")
        self.assertEqual(self.appt.status, S.REQUESTED)

    def test_wrong_amount_is_flagged_and_not_applied(self):
        payment = self.new_payment()
        self.pay(payment, amount_kobo=100)
        self.assertNothingApplied(payment)

    def test_missing_amount_is_flagged_and_not_applied(self):
        payment = self.new_payment()
        self.pay(payment, amount_kobo=None)
        self.assertNothingApplied(payment)

    def test_paying_for_a_cancelled_appointment_is_flagged_for_refund(self):
        payment = self.new_payment()
        self.appt.transition_to(S.CANCELLED, reason="Changed my mind")
        self.pay(payment)
        payment.refresh_from_db()
        self.appt.refresh_from_db()
        self.assertEqual(payment.status, "flagged")
        self.assertIn("Refund", payment.gateway_payload["flag_reason"])
        self.assertEqual(self.appt.status, S.CANCELLED)

    def test_a_second_payment_for_the_same_invoice_is_flagged_as_a_double_payment(self):
        first, second = self.new_payment(), self.new_payment()
        self.pay(first)
        self.pay(second)
        second.refresh_from_db()
        self.assertEqual(second.status, "flagged")
        self.assertIn("double payment", second.gateway_payload["flag_reason"])
        self.assertEqual(Payment.objects.filter(status="success").count(), 1)

    def test_database_refuses_two_successful_payments_for_one_invoice(self):
        invoice = get_or_create_invoice(self.appt)
        Payment.objects.create(invoice=invoice, gateway="fake", reference="A1", amount_kobo=1, status="success")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(invoice=invoice, gateway="fake", reference="A2", amount_kobo=1, status="success")


class EndToEndTests(PaymentTestCase):
    def test_paying_is_what_gives_the_doctor_access(self):
        self.assertFalse(can_view_patient(self.doctor_user, self.patient))
        self.pay(self.new_payment())
        self.assertTrue(can_view_patient(self.doctor_user, self.patient))

    def test_a_failed_payment_gives_the_doctor_no_access(self):
        self.pay(self.new_payment(), succeeded=False, amount_kobo=None)
        self.assertFalse(can_view_patient(self.doctor_user, self.patient))