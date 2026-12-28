from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AccessLog
from apps.bookings.models import Appointment
from apps.common.testing import make_appointment, make_patient, make_provider, make_user
from apps.patients.access import can_view_patient, visible_patients

S = Appointment.Status


def api_as(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class DoctorAccessTests(TestCase):
    def setUp(self):
        self.patient = make_patient()
        self.doctor, self.profile = make_provider("doctor")

    def test_no_appointment_means_no_access(self):
        self.assertFalse(can_view_patient(self.doctor, self.patient))

    def test_access_starts_when_the_appointment_is_confirmed_and_continues_after(self):
        for status in (S.CONFIRMED, S.EN_ROUTE, S.IN_PROGRESS, S.COMPLETED):
            with self.subTest(status=status):
                patient = make_patient()
                make_appointment(patient, self.profile, status=status)
                self.assertTrue(can_view_patient(self.doctor, patient))

    def test_statuses_that_give_no_access(self):
        for status in (S.REQUESTED, S.CANCELLED, S.NO_SHOW):
            with self.subTest(status=status):
                patient = make_patient()
                make_appointment(patient, self.profile, status=status)
                self.assertFalse(can_view_patient(self.doctor, patient))

    def test_access_is_lost_if_the_appointment_is_cancelled(self):
        appt = make_appointment(self.patient, self.profile, status=S.CONFIRMED)
        self.assertTrue(can_view_patient(self.doctor, self.patient))
        appt.transition_to(S.CANCELLED, reason="Patient unwell")
        self.assertFalse(can_view_patient(self.doctor, self.patient))

    def test_another_doctors_patient_is_invisible(self):
        other_doctor, _ = make_provider("doctor")
        make_appointment(self.patient, self.profile)
        self.assertFalse(can_view_patient(other_doctor, self.patient))

    def test_only_the_patient_with_the_appointment_is_visible_not_their_family(self):
        account = make_user()
        treated = make_patient(account, relationship="self")
        sibling = make_patient(account, relationship="sibling")
        make_appointment(treated, self.profile)
        self.assertEqual(set(visible_patients(self.doctor)), {treated})
        self.assertNotIn(sibling, visible_patients(self.doctor))

    def test_several_appointments_do_not_duplicate_the_patient(self):
        make_appointment(self.patient, self.profile)
        make_appointment(self.patient, self.profile, status=S.COMPLETED)
        self.assertEqual(visible_patients(self.doctor).count(), 1)

    def test_unverified_doctor_has_no_access(self):
        doctor, profile = make_provider("doctor", verified=False)
        make_appointment(self.patient, profile)
        self.assertFalse(can_view_patient(doctor, self.patient))

    def test_suspended_doctor_loses_access(self):
        make_appointment(self.patient, self.profile)
        self.assertTrue(can_view_patient(self.doctor, self.patient))
        self.profile.suspend(by=make_user(role=User.Role.ADMIN))
        self.assertFalse(can_view_patient(self.doctor, self.patient))

    def test_deactivated_doctor_loses_access(self):
        make_appointment(self.patient, self.profile)
        self.doctor.is_active = False
        self.doctor.save()
        self.assertFalse(can_view_patient(self.doctor, self.patient))

    def test_role_must_match_the_profile_kind(self):
        # a nurse profile attached to a user whose role was changed to doctor
        user, profile = make_provider("nurse")
        user.role = User.Role.DOCTOR
        user.save()
        make_appointment(self.patient, profile)
        self.assertFalse(can_view_patient(user, self.patient))

    def test_nurses_follow_the_same_rule(self):
        nurse, nurse_profile = make_provider("nurse")
        self.assertFalse(can_view_patient(nurse, self.patient))
        make_appointment(self.patient, nurse_profile, mode="home")
        self.assertTrue(can_view_patient(nurse, self.patient))

    def test_phlebotomists_get_no_access_through_appointments(self):
        phleb, phleb_profile = make_provider("phlebotomist")
        make_appointment(self.patient, phleb_profile)
        self.assertFalse(can_view_patient(phleb, self.patient))


class DoctorAPITests(TestCase):
    def setUp(self):
        self.patient = make_patient(full_name="Ada Okafor")
        self.stranger = make_patient(full_name="Not My Patient")
        self.doctor, self.profile = make_provider("doctor")
        make_appointment(self.patient, self.profile)

    def test_list_contains_only_my_patients(self):
        res = api_as(self.doctor).get(reverse("patient-list"))
        self.assertEqual([row["full_name"] for row in res.data["results"]], ["Ada Okafor"])

    def test_doctor_can_open_a_patient_and_it_is_logged(self):
        res = api_as(self.doctor).get(reverse("patient-detail", args=[self.patient.pk]))
        self.assertEqual(res.status_code, 200)
        log = AccessLog.objects.get()
        self.assertEqual((log.user, log.patient, log.action), (self.doctor, self.patient, "view"))

    def test_a_patient_outside_my_care_is_a_404(self):
        res = api_as(self.doctor).get(reverse("patient-detail", args=[self.stranger.pk]))
        self.assertEqual(res.status_code, 404)
        self.assertEqual(AccessLog.objects.count(), 0)

    def test_doctor_cannot_edit_demographics(self):
        res = api_as(self.doctor).patch(
            reverse("patient-detail", args=[self.patient.pk]), {"full_name": "Changed"}, format="json"
        )
        self.assertEqual(res.status_code, 403)
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.full_name, "Ada Okafor")

    def test_doctor_cannot_create_patients(self):
        res = api_as(self.doctor).post(
            reverse("patient-list"),
            {"full_name": "X", "date_of_birth": "1990-01-01", "sex": "M", "relationship": "other"},
            format="json",
        )
        self.assertEqual(res.status_code, 403)