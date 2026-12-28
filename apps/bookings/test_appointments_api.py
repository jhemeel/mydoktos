import uuid

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AccessLog
from apps.bookings.models import Appointment, AppointmentStatusChange
from apps.common.testing import (
    local_time,
    make_address,
    make_appointment,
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


class BookingAPITestCase(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        self.doctor_user, self.doctor = make_bookable_provider()
        self.service = make_service("GP_VIDEO", price=500000)
        self.client = api_as(self.account)

    def payload(self, **overrides):
        data = {
            "patient": str(self.patient.pk),
            "provider": str(self.doctor.pk),
            "service": "GP_VIDEO",
            "mode": "video",
            "start": local_time(3, 10, 0).isoformat(),
        }
        data.update(overrides)
        return data

    def book(self, client=None, **overrides):
        return (client or self.client).post(reverse("appointment-list"), self.payload(**overrides), format="json")


class CreateTests(BookingAPITestCase):
    def test_a_valid_booking_returns_201_with_a_requested_appointment(self):
        res = self.book(reason="Cough for a week")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["status"], "requested")
        self.assertEqual(res.data["price_kobo"], 500000)
        self.assertEqual(res.data["patient"]["full_name"], self.patient.full_name)
        self.assertEqual(res.data["service"]["code"], "GP_VIDEO")
        self.assertEqual(Appointment.objects.count(), 1)

    def test_creating_is_audit_logged(self):
        self.book()
        log = AccessLog.objects.get()
        self.assertEqual(
            (log.user, log.patient, log.action, log.object_type),
            (self.account, self.patient, "create", "Appointment"),
        )

    def test_a_time_without_an_offset_is_read_as_lagos_time(self):
        res = self.book(start=local_time(3, 10, 0).replace(tzinfo=None).isoformat())
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Appointment.objects.get().scheduled_start, local_time(3, 10, 0))

    def test_client_cannot_set_price_status_or_booker(self):
        stranger = make_user()
        res = self.book(price_kobo=1, status="completed", booked_by=str(stranger.pk))
        self.assertEqual(res.status_code, 201)
        appt = Appointment.objects.get()
        self.assertEqual((appt.price_kobo, appt.status, appt.booked_by), (500000, S.REQUESTED, self.account))

    def test_someone_elses_patient_looks_the_same_as_a_missing_one(self):
        other = make_patient()
        theirs = self.book(patient=str(other.pk))
        missing = self.book(patient=str(uuid.uuid4()))
        self.assertEqual(theirs.status_code, 400)
        self.assertEqual(theirs.data, missing.data)
        self.assertEqual(Appointment.objects.count(), 0)

    def test_someone_elses_address_is_refused(self):
        res = self.book(mode="home", address=str(make_address(make_user()).pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("address", res.data)

    def test_home_visit_with_my_address_works(self):
        res = self.book(mode="home", address=str(make_address(self.account, line1="5 Palm Street").pk))
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["address"]["line1"], "5 Palm Street")

    def test_home_visit_without_an_address_is_a_400_with_a_reason(self):
        res = self.book(mode="home")
        self.assertEqual(res.status_code, 400)
        self.assertIn("address", res.data["detail"].lower())

    def test_a_taken_slot_is_a_400_with_a_clear_message(self):
        self.assertEqual(self.book().status_code, 201)
        other_patient = make_patient()
        res = self.book(client=api_as(other_patient.account), patient=str(other_patient.pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("taken", res.data["detail"])
        self.assertEqual(Appointment.objects.count(), 1)

    def test_a_provider_who_is_not_verified_is_refused(self):
        _, pending = make_provider("doctor", verified=False)
        res = self.book(provider=str(pending.pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("provider", res.data)

    def test_unknown_service_is_refused(self):
        res = self.book(service="NOPE")
        self.assertEqual(res.status_code, 400)
        self.assertIn("service", res.data)

    def test_missing_fields_are_refused(self):
        res = self.client.post(reverse("appointment-list"), {"service": "GP_VIDEO"}, format="json")
        self.assertEqual(res.status_code, 400)
        for field in ("patient", "provider", "mode", "start"):
            self.assertIn(field, res.data)

    def test_staff_accounts_cannot_book(self):
        res = self.book(client=api_as(self.doctor_user))
        self.assertEqual(res.status_code, 403)

    def test_login_is_required(self):
        res = APIClient().post(reverse("appointment-list"), self.payload(), format="json")
        self.assertEqual(res.status_code, 401)


class ListAndDetailTests(BookingAPITestCase):
    def test_patient_sees_only_their_own_bookings(self):
        mine = make_appointment(self.patient, self.doctor)
        make_appointment(make_patient(), self.doctor)
        res = self.client.get(reverse("appointment-list"))
        self.assertEqual([row["id"] for row in res.data["results"]], [str(mine.pk)])

    def test_someone_elses_appointment_is_a_404(self):
        theirs = make_appointment(make_patient(), self.doctor)
        self.assertEqual(self.client.get(reverse("appointment-detail", args=[theirs.pk])).status_code, 404)

    def test_doctor_sees_only_their_confirmed_or_later_appointments(self):
        visible = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        make_appointment(make_patient(), self.doctor, status=S.REQUESTED)
        make_appointment(make_patient(), self.doctor, status=S.CANCELLED)
        _, other_doctor = make_bookable_provider()
        make_appointment(make_patient(), other_doctor, status=S.CONFIRMED)
        res = api_as(self.doctor_user).get(reverse("appointment-list"))
        self.assertEqual([row["id"] for row in res.data["results"]], [str(visible.pk)])

    def test_unverified_doctor_sees_nothing(self):
        user, profile = make_provider("doctor", verified=False)
        make_appointment(self.patient, profile, status=S.CONFIRMED)
        self.assertEqual(api_as(user).get(reverse("appointment-list")).data["results"], [])

    def test_support_and_admin_see_nothing(self):
        make_appointment(self.patient, self.doctor)
        for role in (User.Role.SUPPORT, User.Role.ADMIN):
            res = api_as(make_user(role=role)).get(reverse("appointment-list"))
            self.assertEqual(res.data["results"], [])

    def test_doctor_opening_an_appointment_is_logged(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        res = api_as(self.doctor_user).get(reverse("appointment-detail", args=[appt.pk]))
        self.assertEqual(res.status_code, 200)
        log = AccessLog.objects.get()
        self.assertEqual(
            (log.user, log.patient, log.action, log.object_type),
            (self.doctor_user, self.patient, "view", "Appointment"),
        )
        self.assertEqual(log.object_id, str(appt.pk))

    def test_provider_details_do_not_leak_licence_information(self):
        appt = make_appointment(self.patient, self.doctor)
        res = self.client.get(reverse("appointment-detail", args=[appt.pk]))
        self.assertEqual(set(res.data["provider"]), {"id", "name", "kind"})

    def test_appointments_cannot_be_edited_or_deleted_through_the_api(self):
        appt = make_appointment(self.patient, self.doctor)
        url = reverse("appointment-detail", args=[appt.pk])
        self.assertEqual(self.client.patch(url, {"status": "completed"}, format="json").status_code, 405)
        self.assertEqual(self.client.delete(url).status_code, 405)


class CancelTests(BookingAPITestCase):
    def cancel(self, appt, client=None, reason="Feeling better"):
        return (client or self.client).post(
            reverse("appointment-cancel", args=[appt.pk]), {"reason": reason}, format="json"
        )

    def test_booker_can_cancel_a_requested_or_confirmed_appointment(self):
        for status in (S.REQUESTED, S.CONFIRMED):
            with self.subTest(status=status):
                appt = make_appointment(make_patient(self.account), self.doctor, status=status)
                res = self.cancel(appt)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.data["status"], "cancelled")
                self.assertEqual(res.data["cancelled_reason"], "Feeling better")

    def test_cancelling_records_history_and_audit(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        self.cancel(appt)
        change = AppointmentStatusChange.objects.get()
        self.assertEqual(
            (change.from_status, change.to_status, change.changed_by), ("confirmed", "cancelled", self.account)
        )
        self.assertEqual(AccessLog.objects.get().action, "cancel")

    def test_a_reason_is_required(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        res = self.client.post(reverse("appointment-cancel", args=[appt.pk]), {}, format="json")
        self.assertEqual(res.status_code, 400)
        appt.refresh_from_db()
        self.assertEqual(appt.status, S.CONFIRMED)

    def test_appointments_already_under_way_cannot_be_cancelled(self):
        for status in (S.EN_ROUTE, S.IN_PROGRESS, S.COMPLETED, S.NO_SHOW):
            with self.subTest(status=status):
                appt = make_appointment(make_patient(self.account), self.doctor, status=status)
                self.assertEqual(self.cancel(appt).status_code, 400)
                appt.refresh_from_db()
                self.assertEqual(appt.status, status)

    def test_cancelling_twice_is_a_400(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        self.assertEqual(self.cancel(appt).status_code, 200)
        self.assertEqual(self.cancel(appt).status_code, 400)

    def test_the_provider_cannot_cancel_on_the_patients_behalf(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        self.assertEqual(self.cancel(appt, client=api_as(self.doctor_user)).status_code, 403)
        appt.refresh_from_db()
        self.assertEqual(appt.status, S.CONFIRMED)

    def test_a_stranger_gets_a_404(self):
        appt = make_appointment(self.patient, self.doctor, status=S.CONFIRMED)
        self.assertEqual(self.cancel(appt, client=api_as(make_user())).status_code, 404)

    def test_cancelling_frees_the_slot_for_someone_else(self):
        first = self.book()
        self.assertEqual(first.status_code, 201)
        appt = Appointment.objects.get(pk=first.data["id"])
        self.cancel(appt)
        other = make_patient()
        again = self.book(client=api_as(other.account), patient=str(other.pk))
        self.assertEqual(again.status_code, 201)