from datetime import datetime, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.bookings.models import Appointment
from apps.bookings.services import available_slots, create_appointment
from apps.common.testing import (
    local_time,
    make_address,
    make_bookable_provider,
    make_patient,
    make_provider,
    make_service,
    make_user,
)

S = Appointment.Status


def api_as(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def day_string(days_ahead=3):
    return local_time(days_ahead, 10, 0).date().isoformat()


class ServiceListTests(TestCase):
    def test_lists_only_active_services(self):
        make_service("GP_VIDEO")
        retired = make_service("OLD_SERVICE")
        retired.is_active = False
        retired.save()
        res = api_as(make_user()).get(reverse("service-list"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual([row["code"] for row in res.data["results"]], ["GP_VIDEO"])

    def test_price_and_duration_are_shown(self):
        make_service("GP_VIDEO", price=500000)
        row = api_as(make_user()).get(reverse("service-list")).data["results"][0]
        self.assertEqual(row["base_price_kobo"], 500000)
        self.assertEqual(row["default_duration_min"], 30)

    def test_login_is_required(self):
        self.assertEqual(APIClient().get(reverse("service-list")).status_code, 401)


class ProviderListTests(TestCase):
    def setUp(self):
        self.patient_user = make_user()

    def names(self, **params):
        res = api_as(self.patient_user).get(reverse("provider-list"), params)
        self.assertEqual(res.status_code, 200)
        return {row["id"] for row in res.data["results"]}

    def test_only_verified_doctors_and_nurses_are_listed(self):
        _, doctor = make_bookable_provider("doctor")
        _, nurse = make_bookable_provider("nurse")
        _, phleb = make_bookable_provider("phlebotomist")
        _, pending = make_provider("doctor", verified=False)
        _, suspended = make_bookable_provider("doctor")
        suspended.suspend(by=make_user(role=User.Role.ADMIN))
        self.assertEqual(self.names(), {str(doctor.pk), str(nurse.pk)})

    def test_filter_by_mode(self):
        _, video_only = make_bookable_provider(modes=("video",))
        _, home_nurse = make_bookable_provider("nurse", modes=("home",))
        self.assertEqual(self.names(mode="home"), {str(home_nurse.pk)})
        self.assertEqual(self.names(mode="video"), {str(video_only.pk)})

    def test_private_details_are_not_exposed(self):
        make_bookable_provider()
        row = api_as(self.patient_user).get(reverse("provider-list")).data["results"][0]
        for hidden in ("licence_number", "licence_body", "phone", "user", "verified_by"):
            self.assertNotIn(hidden, row)

    def test_name_comes_from_the_user_profile(self):
        user, _ = make_bookable_provider()
        user.first_name, user.last_name = "Ngozi", "Eze"
        user.save()
        row = api_as(self.patient_user).get(reverse("provider-list")).data["results"][0]
        self.assertEqual(row["name"], "Ngozi Eze")

    def test_login_is_required(self):
        self.assertEqual(APIClient().get(reverse("provider-list")).status_code, 401)


class SlotSearchTests(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        _, self.doctor = make_bookable_provider()
        self.service = make_service("GP_VIDEO")

    def search(self, provider=None, **params):
        provider = provider or self.doctor
        query = {"service": "GP_VIDEO", "mode": "video", "date": day_string(), **params}
        return api_as(self.account).get(reverse("provider-slots", args=[provider.pk]), query)

    def test_a_full_day_gives_twenty_half_hour_slots(self):
        res = self.search()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data["slots"]), 20)  # 08:00-18:00 in 30 minute steps
        self.assertTrue(res.data["slots"][0].startswith(f"{day_string()}T08:00:00"))
        self.assertTrue(res.data["slots"][-1].startswith(f"{day_string()}T17:30:00"))
        self.assertEqual(res.data["duration_min"], 30)

    def test_times_carry_the_local_utc_offset(self):
        self.assertTrue(self.search().data["slots"][0].endswith("+01:00"))

    def test_a_booked_slot_disappears_and_its_neighbours_stay(self):
        create_appointment(
            booked_by=self.account, patient=self.patient, provider=self.doctor,
            service=self.service, mode="video", start=local_time(3, 10, 0),
        )
        slots = self.search().data["slots"]
        self.assertEqual(len(slots), 19)
        self.assertFalse(any(s.startswith(f"{day_string()}T10:00") for s in slots))
        self.assertTrue(any(s.startswith(f"{day_string()}T09:30") for s in slots))
        self.assertTrue(any(s.startswith(f"{day_string()}T10:30") for s in slots))

    def test_a_cancelled_appointment_gives_the_slot_back(self):
        appt = create_appointment(
            booked_by=self.account, patient=self.patient, provider=self.doctor,
            service=self.service, mode="video", start=local_time(3, 10, 0),
        )
        appt.transition_to(S.CANCELLED, reason="Changed my mind")
        self.assertEqual(len(self.search().data["slots"]), 20)

    def test_slots_that_are_too_soon_are_left_out_today(self):
        today = timezone.localdate().isoformat()
        earliest = timezone.localtime() + timedelta(minutes=60)
        for slot in self.search(date=today).data["slots"]:
            self.assertGreaterEqual(datetime.fromisoformat(slot), earliest - timedelta(seconds=1))

    def test_a_day_the_provider_does_not_work_has_no_slots(self):
        _, weekday_only = make_bookable_provider(weekdays=[0, 1, 2, 3, 4])
        sunday = next(local_time(d, 10).date() for d in range(1, 10) if local_time(d, 10).weekday() == 6)
        res = self.search(provider=weekday_only, date=sunday.isoformat())
        self.assertEqual(res.data["slots"], [])

    def test_a_mode_the_provider_does_not_offer_has_no_slots(self):
        _, video_only = make_bookable_provider(modes=("video",))
        self.assertEqual(self.search(provider=video_only, mode="home").data["slots"], [])

    def test_two_windows_in_one_day_both_appear(self):
        from datetime import time

        from apps.providers.models import ProviderAvailability

        _, split = make_bookable_provider(weekdays=[])
        day = local_time(3, 10).weekday()
        ProviderAvailability.objects.create(provider=split, weekday=day, start_time=time(9), end_time=time(10))
        ProviderAvailability.objects.create(provider=split, weekday=day, start_time=time(14), end_time=time(15))
        slots = self.search(provider=split).data["slots"]
        self.assertEqual(len(slots), 4)

    def test_a_provider_who_is_not_listed_is_a_404(self):
        _, unverified = make_provider("doctor", verified=False)
        self.assertEqual(self.search(provider=unverified).status_code, 404)

    def test_bad_requests_are_400(self):
        bad_queries = [
            {"service": "NOPE"},
            {"mode": "teleport"},
            {"date": "not-a-date"},
            {"date": (timezone.localdate() - timedelta(days=1)).isoformat()},
            {"date": (timezone.localdate() + timedelta(days=500)).isoformat()},
        ]
        for params in bad_queries:
            with self.subTest(params=params):
                self.assertEqual(self.search(**params).status_code, 400)

    def test_missing_parameters_are_400(self):
        res = api_as(self.account).get(reverse("provider-slots", args=[self.doctor.pk]))
        self.assertEqual(res.status_code, 400)

    def test_login_is_required(self):
        res = APIClient().get(reverse("provider-slots", args=[self.doctor.pk]))
        self.assertEqual(res.status_code, 401)


class SlotsAndBookingAgreeTests(TestCase):
    """Any slot we offer must really be bookable, with no surprises."""

    def test_every_offered_slot_can_be_booked(self):
        account = make_user()
        patient = make_patient(account, relationship="self")
        _, doctor = make_bookable_provider()
        service = make_service("GP_VIDEO")
        day = local_time(3, 10).date()
        slots = available_slots(provider=doctor, service=service, mode="video", day=day)
        self.assertEqual(len(slots), 20)
        for slot in slots:
            booker = make_user()
            person = make_patient(booker, relationship="self")
            create_appointment(
                booked_by=booker, patient=person, provider=doctor, service=service, mode="video", start=slot
            )
        # and now the day is full
        self.assertEqual(available_slots(provider=doctor, service=service, mode="video", day=day), [])

    def test_home_visit_slots_can_be_booked_too(self):
        account = make_user()
        patient = make_patient(account, relationship="self")
        _, nurse = make_bookable_provider("nurse", modes=("home",))
        service = make_service("NURSE_HOME")
        day = local_time(3, 10).date()
        slots = available_slots(provider=nurse, service=service, mode="home", day=day)
        create_appointment(
            booked_by=account, patient=patient, provider=nurse, service=service,
            mode="home", start=slots[0], address=make_address(account),
        )