from django.test import TestCase

# Create your tests here.
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.common.testing import make_provider, make_user
from apps.providers.models import ProviderProfile


class ProviderProfileTests(TestCase):
    def test_new_profile_starts_pending_and_not_verified(self):
        _, profile = make_provider(verified=False)
        self.assertEqual(profile.verification_status, ProviderProfile.Verification.PENDING)
        self.assertFalse(profile.is_verified)

    def test_verify_records_who_and_when(self):
        _, profile = make_provider(verified=False)
        admin = make_user(role=User.Role.ADMIN)
        profile.verify(by=admin)
        profile.refresh_from_db()
        self.assertTrue(profile.is_verified)
        self.assertEqual(profile.verified_by, admin)
        self.assertIsNotNone(profile.verified_at)

    def test_suspend_removes_verified_status(self):
        _, profile = make_provider()
        self.assertTrue(profile.is_verified)
        profile.suspend(by=make_user(role=User.Role.ADMIN))
        profile.refresh_from_db()
        self.assertFalse(profile.is_verified)
        self.assertEqual(profile.verification_status, ProviderProfile.Verification.SUSPENDED)

    def test_same_licence_cannot_be_registered_twice(self):
        _, first = make_provider()
        other = make_user(role=User.Role.DOCTOR)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProviderProfile.objects.create(
                user=other, kind="doctor", licence_body=first.licence_body, licence_number=first.licence_number
            )

    def test_same_number_at_a_different_body_is_allowed(self):
        _, first = make_provider(licence_body="mdcn")
        other = make_user(role=User.Role.NURSE)
        ProviderProfile.objects.create(
            user=other, kind="nurse", licence_body="nmcn", licence_number=first.licence_number
        )

    def test_profile_kind_must_match_the_user_role(self):
        wrong = make_user(role=User.Role.PATIENT)
        profile = ProviderProfile(user=wrong, kind="doctor", licence_body="mdcn", licence_number="X1")
        with self.assertRaises(ValidationError):
            profile.clean()

    def test_matching_role_passes_validation(self):
        right = make_user(role=User.Role.DOCTOR)
        ProviderProfile(user=right, kind="doctor", licence_body="mdcn", licence_number="X2").clean()


class ProviderAdminTests(TestCase):
    URL = "/admin/providers/providerprofile/"

    def _post_action(self, client, action, profile):
        return client.post(self.URL, {"action": action, "_selected_action": [str(profile.pk)]}, follow=True)

    def test_superuser_can_verify_from_the_admin(self):
        _, profile = make_provider(verified=False)
        boss = make_user(role=User.Role.ADMIN, is_staff=True, is_superuser=True)
        client = Client()
        client.force_login(boss)
        self._post_action(client, "verify_selected", profile)
        profile.refresh_from_db()
        self.assertTrue(profile.is_verified)
        self.assertEqual(profile.verified_by, boss)

    def test_staff_without_the_permission_cannot_verify(self):
        _, profile = make_provider(verified=False)
        clerk = make_user(role=User.Role.SUPPORT, is_staff=True)
        clerk.user_permissions.add(
            Permission.objects.get(codename="view_providerprofile"),
            Permission.objects.get(codename="change_providerprofile"),
        )
        client = Client()
        client.force_login(clerk)
        self._post_action(client, "verify_selected", profile)
        profile.refresh_from_db()
        self.assertFalse(profile.is_verified)

    def test_staff_with_the_permission_can_verify(self):
        _, profile = make_provider(verified=False)
        officer = make_user(role=User.Role.SUPPORT, is_staff=True)
        officer.user_permissions.add(
            Permission.objects.get(codename="view_providerprofile"),
            Permission.objects.get(codename="change_providerprofile"),
            Permission.objects.get(codename="verify_provider"),
        )
        client = Client()
        client.force_login(officer)
        self._post_action(client, "verify_selected", profile)
        profile.refresh_from_db()
        self.assertTrue(profile.is_verified)