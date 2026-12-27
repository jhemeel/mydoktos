from django.contrib.auth.models import AnonymousUser
from django.test import TestCase

from apps.accounts.models import User
from apps.common.testing import make_patient, make_user
from apps.patients.access import can_edit_patient, can_view_patient, visible_patients


class PatientAccessTests(TestCase):
    def test_patient_account_sees_its_own_patients(self):
        parent = make_user()
        mine = make_patient(parent, relationship="self")
        mum = make_patient(parent, relationship="parent")
        self.assertEqual(set(visible_patients(parent)), {mine, mum})

    def test_patient_account_cannot_see_someone_elses_patient(self):
        alice, bob = make_user(), make_user()
        theirs = make_patient(bob)
        self.assertFalse(can_view_patient(alice, theirs))
        self.assertEqual(visible_patients(alice).count(), 0)

    def test_anonymous_user_sees_nobody(self):
        make_patient()
        self.assertEqual(visible_patients(AnonymousUser()).count(), 0)
        self.assertEqual(visible_patients(None).count(), 0)

    def test_inactive_user_sees_nobody(self):
        user = make_user(is_active=False)
        make_patient(user)
        self.assertEqual(visible_patients(user).count(), 0)

    def test_staff_roles_see_nobody_until_a_care_relationship_rule_exists(self):
        patient = make_patient()
        for role in (
            User.Role.DOCTOR,
            User.Role.NURSE,
            User.Role.PHLEBOTOMIST,
            User.Role.PHARMACY_STAFF,
            User.Role.LAB_STAFF,
            User.Role.SUPPORT,
            User.Role.ADMIN,
        ):
            with self.subTest(role=role):
                self.assertFalse(can_view_patient(make_user(role=role), patient))

    def test_superuser_gets_no_special_clinical_access(self):
        patient = make_patient()
        boss = make_user(role=User.Role.ADMIN, is_staff=True, is_superuser=True)
        self.assertFalse(can_view_patient(boss, patient))

    def test_only_the_owning_account_can_edit(self):
        owner, other = make_user(), make_user()
        patient = make_patient(owner)
        self.assertTrue(can_edit_patient(owner, patient))
        self.assertFalse(can_edit_patient(other, patient))
        self.assertFalse(can_edit_patient(make_user(role=User.Role.DOCTOR), patient))
        self.assertFalse(can_edit_patient(AnonymousUser(), patient))