from django.test import TestCase

# Create your tests here.
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.bookings.models import Appointment, AppointmentStatusChange, InvalidTransition, Service
from apps.common.testing import make_address, make_appointment, make_patient, make_service, make_user

S = Appointment.Status


class ServiceTests(TestCase):
    def test_service_codes_are_unique(self):
        make_service("NURSE_HOME")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Service.objects.create(code="NURSE_HOME", name="Dup", base_price_kobo=1)


class AppointmentRuleTests(TestCase):
    def test_end_must_be_after_start(self):
        start = make_appointment().scheduled_start
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_appointment(scheduled_start=start, scheduled_end=start - timedelta(minutes=5))

    def test_home_visit_needs_an_address(self):
        patient = make_patient()
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_appointment(patient, mode="home", address=None)

    def test_video_call_does_not_need_an_address(self):
        make_appointment(mode="video")

    def test_only_the_managing_account_can_book_for_a_patient(self):
        patient = make_patient()
        stranger = make_user()
        appt = make_appointment(patient)
        appt.booked_by = stranger
        with self.assertRaises(ValidationError):
            appt.clean()

    def test_address_must_belong_to_the_booker(self):
        patient = make_patient()
        appt = make_appointment(patient, mode="home")
        appt.address = make_address(make_user())
        with self.assertRaises(ValidationError):
            appt.clean()

    def test_price_is_kept_even_if_the_service_price_changes(self):
        appt = make_appointment(price_kobo=500000)
        appt.service.base_price_kobo = 900000
        appt.service.save()
        appt.refresh_from_db()
        self.assertEqual(appt.price_kobo, 500000)


class StatusTransitionTests(TestCase):
    def test_the_normal_journey_works(self):
        appt = make_appointment(status=S.REQUESTED)
        for step in (S.CONFIRMED, S.IN_PROGRESS, S.COMPLETED):
            appt.transition_to(step)
        self.assertEqual(appt.status, S.COMPLETED)

    def test_home_visit_journey_includes_en_route(self):
        appt = make_appointment(mode="home", status=S.CONFIRMED)
        for step in (S.EN_ROUTE, S.IN_PROGRESS, S.COMPLETED):
            appt.transition_to(step)
        self.assertEqual(appt.status, S.COMPLETED)

    def test_cannot_skip_steps(self):
        appt = make_appointment(status=S.REQUESTED)
        with self.assertRaises(InvalidTransition):
            appt.transition_to(S.COMPLETED)
        appt.refresh_from_db()
        self.assertEqual(appt.status, S.REQUESTED)

    def test_finished_appointments_cannot_move_again(self):
        for end_state in (S.COMPLETED, S.CANCELLED, S.NO_SHOW):
            with self.subTest(end_state=end_state):
                appt = make_appointment(status=end_state)
                for target in S.values:
                    with self.assertRaises(InvalidTransition):
                        appt.transition_to(target, reason="x")

    def test_only_home_visits_can_be_en_route(self):
        appt = make_appointment(mode="video", status=S.CONFIRMED)
        with self.assertRaises(InvalidTransition):
            appt.transition_to(S.EN_ROUTE)

    def test_cancelling_needs_a_reason_and_stores_it(self):
        appt = make_appointment(status=S.CONFIRMED)
        with self.assertRaises(InvalidTransition):
            appt.transition_to(S.CANCELLED)
        appt.transition_to(S.CANCELLED, reason="Patient unwell")
        self.assertEqual(appt.status, S.CANCELLED)
        self.assertEqual(appt.cancelled_reason, "Patient unwell")

    def test_each_change_is_recorded_with_who_made_it(self):
        appt = make_appointment(status=S.REQUESTED)
        clerk = make_user(role="support")
        appt.transition_to(S.CONFIRMED, by=clerk)
        change = AppointmentStatusChange.objects.get()
        self.assertEqual((change.from_status, change.to_status, change.changed_by), ("requested", "confirmed", clerk))

    def test_a_refused_change_leaves_no_history(self):
        appt = make_appointment(status=S.REQUESTED)
        with self.assertRaises(InvalidTransition):
            appt.transition_to(S.COMPLETED)
        self.assertEqual(AppointmentStatusChange.objects.count(), 0)

    def test_history_cannot_be_edited(self):
        appt = make_appointment(status=S.REQUESTED)
        appt.transition_to(S.CONFIRMED)
        change = AppointmentStatusChange.objects.get()
        change.to_status = "completed"
        with self.assertRaises(RuntimeError):
            change.save()

    def test_a_stale_copy_cannot_overwrite_a_newer_status(self):
        appt = make_appointment(status=S.CONFIRMED)
        stale = Appointment.objects.get(pk=appt.pk)
        appt.transition_to(S.CANCELLED, reason="First request wins")
        with self.assertRaises(InvalidTransition):
            stale.transition_to(S.IN_PROGRESS)
        stale.refresh_from_db()
        self.assertEqual(stale.status, S.CANCELLED)