from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.models import Appointment
from apps.common.testing import make_appointment, make_bookable_provider, make_patient
from apps.payments.services import PaymentError, get_or_create_invoice, record_payment_result, start_payment

S = Appointment.Status


class PaymentWindowTests(TestCase):
    def setUp(self):
        _, self.doctor = make_bookable_provider()
        self.patient = make_patient()
        self.appt = make_appointment(self.patient, self.doctor, status=S.REQUESTED)

    def set_hold(self, **delta):
        Appointment.objects.filter(pk=self.appt.pk).update(hold_expires_at=timezone.now() + timedelta(**delta))
        self.appt.refresh_from_db()

    def payment(self):
        return start_payment(get_or_create_invoice(self.appt))

    def settle(self, payment):
        return record_payment_result(reference=payment.reference, succeeded=True, amount_kobo=payment.amount_kobo)

    def test_starting_a_payment_extends_a_hold_that_is_about_to_run_out(self):
        self.set_hold(minutes=1)
        self.payment()
        self.appt.refresh_from_db()
        self.assertGreater(self.appt.hold_expires_at, timezone.now() + timedelta(minutes=9))

    def test_the_extension_never_goes_past_the_hard_limit(self):
        Appointment.objects.filter(pk=self.appt.pk).update(created_at=timezone.now() - timedelta(minutes=55))
        self.set_hold(minutes=1)
        self.payment()
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.hold_expires_at, self.appt.created_at + timedelta(minutes=60))

    def test_an_attempt_does_not_shorten_a_longer_hold(self):
        self.set_hold(minutes=14)
        before = self.appt.hold_expires_at
        self.payment()
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.hold_expires_at, before)

    def test_cannot_start_a_payment_for_an_expired_booking(self):
        invoice = get_or_create_invoice(self.appt)
        self.set_hold(minutes=-1)
        with self.assertRaises(PaymentError) as ctx:
            start_payment(invoice)
        self.assertIn("expired", str(ctx.exception))

    def test_the_pay_endpoint_refuses_an_expired_booking(self):
        self.set_hold(minutes=-1)
        client = APIClient()
        client.force_authenticate(self.patient.account)
        res = client.post(reverse("appointment-pay", args=[self.appt.pk]))
        self.assertEqual(res.status_code, 400)
        self.assertIn("expired", res.data["detail"])

    def test_a_payment_that_lands_just_after_expiry_is_accepted_if_the_time_is_still_free(self):
        payment = self.payment()
        self.set_hold(minutes=-1)
        self.settle(payment)
        payment.refresh_from_db()
        self.appt.refresh_from_db()
        self.assertEqual((payment.status, self.appt.status), ("success", S.CONFIRMED))

    def test_a_late_payment_is_flagged_if_someone_else_has_taken_the_time(self):
        payment = self.payment()
        self.set_hold(minutes=-1)
        make_appointment(
            make_patient(), self.doctor, status=S.CONFIRMED,
            scheduled_start=self.appt.scheduled_start, scheduled_end=self.appt.scheduled_end,
        )
        self.settle(payment)
        payment.refresh_from_db()
        self.appt.refresh_from_db()
        self.assertEqual((payment.status, self.appt.status), ("flagged", S.REQUESTED))
        self.assertIn("Refund", payment.gateway_payload["flag_reason"])

    def test_a_payment_inside_the_window_is_not_affected_by_other_bookings_nearby(self):
        payment = self.payment()
        make_appointment(
            make_patient(), self.doctor, status=S.CONFIRMED,
            scheduled_start=self.appt.scheduled_end,
            scheduled_end=self.appt.scheduled_end + timedelta(minutes=30),
        )
        self.settle(payment)
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.CONFIRMED)