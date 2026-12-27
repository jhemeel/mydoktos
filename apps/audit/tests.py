from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase

from apps.audit.models import AccessLog
from apps.audit.services import log_access
from apps.common.testing import make_patient, make_user


def fake_request(user, ip="10.1.2.3"):
    request = RequestFactory().get("/", REMOTE_ADDR=ip)
    request.user = user
    return request


class AccessLogTests(TestCase):
    def test_records_who_what_and_where(self):
        doctor = make_user(role="doctor")
        patient = make_patient()
        entry = log_access(fake_request(doctor), patient, "view")
        self.assertEqual(entry.user, doctor)
        self.assertEqual(entry.patient, patient)
        self.assertEqual(entry.action, "view")
        self.assertEqual(entry.object_type, "Patient")
        self.assertEqual(entry.object_id, str(patient.pk))
        self.assertEqual(entry.ip_address, "10.1.2.3")
        self.assertIsNotNone(entry.at)

    def test_can_record_a_specific_object(self):
        patient = make_patient()
        other = make_patient()
        entry = log_access(fake_request(make_user()), patient, "view", obj=other)
        self.assertEqual(entry.object_type, "Patient")
        self.assertEqual(entry.object_id, str(other.pk))

    def test_anonymous_access_is_logged_without_a_user(self):
        entry = log_access(fake_request(AnonymousUser()), make_patient(), "view")
        self.assertIsNone(entry.user)

    def test_entries_cannot_be_edited(self):
        entry = log_access(fake_request(make_user()), make_patient(), "view")
        entry.action = "nothing happened"
        with self.assertRaises(RuntimeError):
            entry.save()

    def test_entries_cannot_be_deleted(self):
        entry = log_access(fake_request(make_user()), make_patient(), "view")
        with self.assertRaises(RuntimeError):
            entry.delete()
        self.assertEqual(AccessLog.objects.count(), 1)

    def test_log_survives_deleting_the_user(self):
        user = make_user()
        log_access(fake_request(user), make_patient(), "view")
        user.delete()
        entry = AccessLog.objects.get()
        self.assertIsNone(entry.user)