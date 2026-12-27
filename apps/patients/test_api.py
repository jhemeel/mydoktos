from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AccessLog
from apps.common.testing import make_patient, make_user
from apps.patients.models import Patient

VALID = {
    "full_name": "Ada Okafor",
    "date_of_birth": "1980-05-05",
    "sex": "F",
    "relationship": "self",
}


def api_as(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def detail(patient):
    return reverse("patient-detail", args=[patient.pk])


class PatientListAndDetailTests(TestCase):
    def test_list_shows_only_my_patients(self):
        alice, bob = make_user(), make_user()
        mine = make_patient(alice)
        make_patient(bob)
        res = api_as(alice).get(reverse("patient-list"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual([row["id"] for row in res.data["results"]], [str(mine.pk)])

    def test_someone_elses_patient_is_a_404(self):
        alice, bob = make_user(), make_user()
        theirs = make_patient(bob)
        self.assertEqual(api_as(alice).get(detail(theirs)).status_code, 404)

    def test_unauthenticated_is_401(self):
        self.assertEqual(APIClient().get(reverse("patient-list")).status_code, 401)

    def test_staff_cannot_list_patients_yet(self):
        make_patient()
        res = api_as(make_user(role=User.Role.DOCTOR)).get(reverse("patient-list"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["results"], [])

    def test_viewing_a_patient_is_audit_logged(self):
        alice = make_user()
        patient = make_patient(alice)
        api_as(alice).get(detail(patient))
        log = AccessLog.objects.get()
        self.assertEqual((log.user, log.patient, log.action), (alice, patient, "view"))

    def test_a_denied_request_is_not_logged(self):
        api_as(make_user()).get(detail(make_patient()))
        self.assertEqual(AccessLog.objects.count(), 0)


class PatientWriteTests(TestCase):
    def test_create_ties_the_patient_to_the_caller(self):
        alice = make_user()
        res = api_as(alice).post(reverse("patient-list"), VALID, format="json")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Patient.objects.get(pk=res.data["id"]).account, alice)
        self.assertEqual(AccessLog.objects.get().action, "create")

    def test_account_field_in_the_payload_is_ignored(self):
        alice, bob = make_user(), make_user()
        res = api_as(alice).post(reverse("patient-list"), {**VALID, "account": str(bob.pk)}, format="json")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Patient.objects.get(pk=res.data["id"]).account, alice)

    def test_one_account_can_add_family_members(self):
        alice = make_user()
        client = api_as(alice)
        client.post(reverse("patient-list"), VALID, format="json")
        res = client.post(
            reverse("patient-list"), {**VALID, "full_name": "Mama Ada", "relationship": "parent"}, format="json"
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(alice.patients.count(), 2)

    def test_second_self_patient_is_a_clear_400_not_a_server_error(self):
        client = api_as(make_user())
        client.post(reverse("patient-list"), VALID, format="json")
        res = client.post(reverse("patient-list"), VALID, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("relationship", res.data)

    def test_future_date_of_birth_is_rejected(self):
        res = api_as(make_user()).post(
            reverse("patient-list"), {**VALID, "date_of_birth": "2999-01-01"}, format="json"
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("date_of_birth", res.data)

    def test_missing_required_fields_is_400(self):
        res = api_as(make_user()).post(reverse("patient-list"), {"full_name": "X"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_staff_accounts_cannot_create_patients(self):
        res = api_as(make_user(role=User.Role.DOCTOR)).post(reverse("patient-list"), VALID, format="json")
        self.assertEqual(res.status_code, 403)

    def test_owner_can_edit_and_it_is_logged(self):
        alice = make_user()
        patient = make_patient(alice)
        res = api_as(alice).patch(detail(patient), {"full_name": "New Name"}, format="json")
        self.assertEqual(res.status_code, 200)
        patient.refresh_from_db()
        self.assertEqual(patient.full_name, "New Name")
        self.assertEqual(AccessLog.objects.get().action, "update")

    def test_cannot_move_a_patient_to_another_account(self):
        alice, bob = make_user(), make_user()
        patient = make_patient(alice)
        api_as(alice).patch(detail(patient), {"account": str(bob.pk)}, format="json")
        patient.refresh_from_db()
        self.assertEqual(patient.account, alice)

    def test_cannot_edit_someone_elses_patient(self):
        alice, bob = make_user(), make_user()
        theirs = make_patient(bob, full_name="Original")
        res = api_as(alice).patch(detail(theirs), {"full_name": "Hacked"}, format="json")
        self.assertEqual(res.status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.full_name, "Original")

    def test_patients_cannot_be_deleted(self):
        alice = make_user()
        patient = make_patient(alice)
        self.assertEqual(api_as(alice).delete(detail(patient)).status_code, 405)
        self.assertTrue(Patient.objects.filter(pk=patient.pk).exists())