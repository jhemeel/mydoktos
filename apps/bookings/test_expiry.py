from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.models import Appointment, AppointmentStatusChange
from apps.bookings.services import BookingError, available_slots, create_appointment, expire_unpaid_appointments
from apps.common.testing import (
    local_time,
    make_appointment,
    make_bookable_provider,
    make_patient,
    make_service,
    make_user,
)

S = Appointment.Status


def expire(appointment):
    """Pretend the payment window ran out."""
    Appointment.objects.filter(pk=appointment.pk).update(hold_expires_at=timezone.now() - timedelta(minutes=1))
    appointment.refresh_from_db()


class HoldTests(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        _, self.doctor = make_bookable_provider()
        self.service = make_service("GP_VIDEO")
        self.day = local_time(3, 10).date()

    def book(self, patient=None, start=None):
        patient = patient or self.patient
        return create_appointment(
            booked_by=patient.account, patient=patient, provider=self.doctor, service=self.service,
            mode="video", start=start or local_time(3, 10, 0),
        )

    def slots(self):
        return available_slots(provider=self.doctor, service=self.service, mode="video", day=self.day)

    def test_a_new_booking_holds_its_slot_for_the_payment_window(self):
        appt = self.book()
        expected = timezone.now() + timedelta(minutes=15)
        self.assertLess(abs(appt.hold_expires_at - expected), timedelta(seconds=30))

    def test_an_unpaid_booking_blocks_the_slot_during_the_window(self):
        self.book()
        with self.assertRaises(BookingError):
            self.book(patient=make_patient())
        self.assertEqual(len(self.slots()), 19)

    def test_once_the_window_runs_out_the_slot_is_free_even_before_the_cleanup_job(self):
        appt = self.book()
        expire(appt)
        self.assertEqual(appt.status, S.REQUESTED)  # the job has not run yet
        self.assertEqual(len(self.slots()), 20)
        self.book(patient=make_patient())  # someone else can take it

    def test_a_confirmed_appointment_blocks_the_slot_whatever_its_hold_says(self):
        appt = self.book()
        appt.transition_to(S.CONFIRMED)
        expire(appt)
        self.assertEqual(len(self.slots()), 19)
        with self.assertRaises(BookingError):
            self.book(patient=make_patient())


class ExpiryJobTests(TestCase):
    def setUp(self):
        _, self.doctor = make_bookable_provider()

    def appt(self, status=S.REQUESTED, expired=False):
        appt = make_appointment(make_patient(), self.doctor, status=status)
        if expired:
            expire(appt)
        return appt

    def test_only_expired_unpaid_bookings_are_cancelled(self):
        stale = self.appt(expired=True)
        fresh = self.appt()
        paid = self.appt(status=S.CONFIRMED, expired=True)
        self.assertEqual(expire_unpaid_appointments(), 1)
        for a in (stale, fresh, paid):
            a.refresh_from_db()
        self.assertEqual((stale.status, fresh.status, paid.status), (S.CANCELLED, S.REQUESTED, S.CONFIRMED))

    def test_the_cancellation_has_a_reason_and_a_history_entry_with_no_user(self):
        stale = self.appt(expired=True)
        expire_unpaid_appointments()
        stale.refresh_from_db()
        self.assertIn("not received", stale.cancelled_reason)
        change = AppointmentStatusChange.objects.get()
        self.assertEqual((change.from_status, change.to_status, change.changed_by), ("requested", "cancelled", None))

    def test_running_it_twice_does_nothing_the_second_time(self):
        self.appt(expired=True)
        self.assertEqual(expire_unpaid_appointments(), 1)
        self.assertEqual(expire_unpaid_appointments(), 0)

    def test_a_booking_extended_by_a_payment_attempt_is_not_cancelled(self):
        appt = self.appt()
        Appointment.objects.filter(pk=appt.pk).update(hold_expires_at=timezone.now() + timedelta(minutes=5))
        self.assertEqual(expire_unpaid_appointments(), 0)

    def test_the_cutoff_can_be_given_explicitly(self):
        appt = self.appt()
        later = timezone.now() + timedelta(hours=2)
        self.assertEqual(expire_unpaid_appointments(now=later), 1)
        appt.refresh_from_db()
        self.assertEqual(appt.status, S.CANCELLED)

    def test_the_command_reports_how_many_it_cancelled(self):
        self.appt(expired=True)
        self.appt(expired=True)
        out = StringIO()
        call_command("expire_unpaid_bookings", stdout=out)
        self.assertIn("Cancelled 2", out.getvalue())


class PaymentDeadlineInTheAPITests(TestCase):
    def test_the_appointment_shows_when_payment_is_due_only_while_unpaid(self):
        account = make_user()
        patient = make_patient(account, relationship="self")
        _, doctor = make_bookable_provider()
        waiting = make_appointment(patient, doctor, status=S.REQUESTED)
        client = APIClient()
        client.force_authenticate(account)
        res = client.get(reverse("appointment-detail", args=[waiting.pk]))
        self.assertIsNotNone(res.data["payment_due_by"])
        waiting.transition_to(S.CONFIRMED)
        res = client.get(reverse("appointment-detail", args=[waiting.pk]))
        self.assertIsNone(res.data["payment_due_by"])