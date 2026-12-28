from datetime import timedelta

from django.test import TestCase

from apps.accounts.models import User
from apps.bookings.models import Appointment
from apps.bookings.services import BookingError, create_appointment
from apps.common.testing import (
    local_time,
    make_address,
    make_bookable_provider,
    make_patient,
    make_provider,
    make_service,
    make_user,
)

M = Appointment.Mode
S = Appointment.Status


class BookingTestCase(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        self.doctor_user, self.doctor = make_bookable_provider()
        self.service = make_service("GP_VIDEO", price=500000)

    def book(self, **overrides):
        args = dict(
            booked_by=self.account,
            patient=self.patient,
            provider=self.doctor,
            service=self.service,
            mode=M.VIDEO,
            start=local_time(3, 10, 0),
        )
        args.update(overrides)
        return create_appointment(**args)

    def assertRefused(self, **overrides):
        before = Appointment.objects.count()
        with self.assertRaises(BookingError):
            self.book(**overrides)
        # a refused booking must leave nothing behind
        self.assertEqual(Appointment.objects.count(), before)


class HappyPathTests(BookingTestCase):
    def test_a_valid_booking_is_created_as_requested(self):
        appt = self.book(reason="Fever for two days")
        self.assertEqual(appt.status, S.REQUESTED)
        self.assertEqual(appt.booked_by, self.account)
        self.assertEqual(appt.patient, self.patient)
        self.assertEqual(appt.provider, self.doctor)
        self.assertEqual(appt.reason, "Fever for two days")

    def test_price_is_copied_from_the_service_and_end_is_calculated(self):
        appt = self.book()
        self.assertEqual(appt.price_kobo, 500000)
        self.assertEqual(appt.scheduled_end - appt.scheduled_start, timedelta(minutes=30))

    def test_a_home_visit_with_my_address_works(self):
        appt = self.book(mode=M.HOME, address=make_address(self.account))
        self.assertEqual(appt.mode, M.HOME)
        self.assertIsNotNone(appt.address)

    def test_an_address_is_ignored_for_video_calls(self):
        appt = self.book(mode=M.VIDEO, address=make_address(self.account))
        self.assertIsNone(appt.address)

    def test_booking_up_to_the_very_end_of_the_window_is_allowed(self):
        self.book(start=local_time(3, 17, 30))  # 17:30 + 30 min = 18:00 exactly


class WhoAndWhatTests(BookingTestCase):
    def test_cannot_book_for_someone_elses_patient(self):
        self.assertRefused(patient=make_patient())

    def test_staff_accounts_cannot_book(self):
        doctor_account = make_user(role=User.Role.DOCTOR)
        self.assertRefused(booked_by=doctor_account)

    def test_inactive_service_is_refused(self):
        self.service.is_active = False
        self.service.save()
        self.assertRefused()

    def test_unverified_provider_is_refused(self):
        self.doctor.verification_status = "pending"
        self.doctor.save()
        self.assertRefused()

    def test_suspended_provider_is_refused(self):
        self.doctor.suspend(by=make_user(role=User.Role.ADMIN))
        self.assertRefused()

    def test_phlebotomists_cannot_be_booked_for_appointments(self):
        _, phleb = make_bookable_provider(kind="phlebotomist")
        self.assertRefused(provider=phleb)

    def test_mode_must_be_offered_by_the_provider(self):
        _, video_only = make_bookable_provider(modes=("video",))
        self.assertRefused(provider=video_only, mode=M.HOME, address=make_address(self.account))
        self.assertRefused(provider=video_only, mode=M.AUDIO)


class AddressTests(BookingTestCase):
    def test_home_visit_needs_an_address(self):
        self.assertRefused(mode=M.HOME, address=None)

    def test_home_visit_cannot_use_someone_elses_address(self):
        self.assertRefused(mode=M.HOME, address=make_address(make_user()))


class TimeRuleTests(BookingTestCase):
    def test_times_in_the_past_are_refused(self):
        self.assertRefused(start=local_time(-1, 10, 0))

    def test_too_soon_is_refused(self):
        from django.utils import timezone

        self.assertRefused(start=timezone.now() + timedelta(minutes=10))

    def test_naive_times_are_refused(self):
        self.assertRefused(start=local_time(3, 10, 0).replace(tzinfo=None))

    def test_before_the_window_opens_is_refused(self):
        self.assertRefused(start=local_time(3, 7, 30))

    def test_ending_after_the_window_closes_is_refused(self):
        self.assertRefused(start=local_time(3, 17, 45))  # ends 18:15

    def test_a_weekday_the_provider_does_not_work_is_refused(self):
        _, weekday_only = make_bookable_provider(weekdays=[0, 1, 2, 3, 4])
        saturday = next(local_time(d, 10, 0) for d in range(3, 10) if local_time(d, 10, 0).weekday() == 5)
        self.assertRefused(provider=weekday_only, start=saturday)

    def test_a_provider_with_no_schedule_is_refused(self):
        _, nobody = make_bookable_provider(weekdays=[])
        self.assertRefused(provider=nobody)


class ClashTests(BookingTestCase):
    def setUp(self):
        super().setUp()
        self.first = self.book()

    def test_same_time_with_the_same_provider_is_refused(self):
        other_patient = make_patient()
        self.assertRefused(booked_by=other_patient.account, patient=other_patient)

    def test_overlapping_time_is_refused(self):
        other_patient = make_patient()
        self.assertRefused(
            booked_by=other_patient.account, patient=other_patient, start=local_time(3, 10, 15)
        )

    def test_back_to_back_appointments_are_fine(self):
        other_patient = make_patient()
        self.book(booked_by=other_patient.account, patient=other_patient, start=local_time(3, 10, 30))

    def test_a_cancelled_appointment_frees_the_slot(self):
        self.first.transition_to(S.CANCELLED, reason="Changed my mind")
        other_patient = make_patient()
        self.book(booked_by=other_patient.account, patient=other_patient)

    def test_a_different_provider_at_the_same_time_is_fine(self):
        _, other_doctor = make_bookable_provider()
        other_patient = make_patient()
        self.book(booked_by=other_patient.account, patient=other_patient, provider=other_doctor)

    def test_a_patient_cannot_be_in_two_places_at_once(self):
        _, other_doctor = make_bookable_provider()
        self.assertRefused(provider=other_doctor)