from datetime import time

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase

from apps.accounts.models import User
from apps.common.testing import make_facility, make_provider, make_staff, make_user
from apps.providers.models import Facility, FacilityStaff, ProviderAvailability


class AvailabilityTests(TestCase):
    def test_a_normal_window_is_saved_and_shown_in_order(self):
        _, profile = make_provider()
        ProviderAvailability.objects.create(provider=profile, weekday=2, start_time=time(14), end_time=time(17))
        ProviderAvailability.objects.create(provider=profile, weekday=0, start_time=time(9), end_time=time(12))
        self.assertEqual([a.weekday for a in profile.availability.all()], [0, 2])

    def test_end_must_be_after_start(self):
        _, profile = make_provider()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProviderAvailability.objects.create(provider=profile, weekday=1, start_time=time(12), end_time=time(9))

    def test_weekday_must_be_0_to_6(self):
        _, profile = make_provider()
        window = ProviderAvailability(provider=profile, weekday=9, start_time=time(9), end_time=time(12))
        with self.assertRaises(ValidationError):
            window.full_clean()


class FacilityTests(TestCase):
    def test_same_licence_cannot_be_used_twice_for_the_same_kind(self):
        first = make_facility("pharmacy")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Facility.objects.create(
                kind="pharmacy", name="Copy", licence_number=first.licence_number, address_line="x", state="Lagos"
            )

    def test_same_licence_number_for_a_different_kind_is_allowed(self):
        first = make_facility("pharmacy")
        Facility.objects.create(
            kind="lab", name="Lab", licence_number=first.licence_number, address_line="x", state="Lagos"
        )

    def test_new_facility_is_unverified_by_default(self):
        facility = Facility.objects.create(
            kind="lab", name="New lab", licence_number="L1", address_line="x", state="Lagos"
        )
        self.assertFalse(facility.is_verified)

    def test_staff_role_must_match_the_facility_kind(self):
        pharmacy = make_facility("pharmacy")
        lab_worker = make_user(role=User.Role.LAB_STAFF)
        with self.assertRaises(ValidationError):
            FacilityStaff(facility=pharmacy, user=lab_worker).clean()

    def test_matching_staff_role_is_accepted(self):
        pharmacy = make_facility("pharmacy")
        FacilityStaff(facility=pharmacy, user=make_user(role=User.Role.PHARMACY_STAFF)).clean()

    def test_a_person_cannot_be_added_to_the_same_facility_twice(self):
        pharmacy = make_facility("pharmacy")
        worker = make_staff(pharmacy)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FacilityStaff.objects.create(facility=pharmacy, user=worker)


class FacilityAdminTests(TestCase):
    URL = "/admin/providers/facility/"

    def _verify(self, client, facility):
        client.post(self.URL, {"action": "verify_selected", "_selected_action": [str(facility.pk)]}, follow=True)
        facility.refresh_from_db()

    def test_superuser_can_verify(self):
        facility = make_facility(verified=False)
        client = Client()
        client.force_login(make_user(role=User.Role.ADMIN, is_staff=True, is_superuser=True))
        self._verify(client, facility)
        self.assertTrue(facility.is_verified)

    def test_staff_without_the_permission_cannot_verify(self):
        facility = make_facility(verified=False)
        clerk = make_user(role=User.Role.SUPPORT, is_staff=True)
        clerk.user_permissions.add(
            Permission.objects.get(codename="view_facility"),
            Permission.objects.get(codename="change_facility"),
        )
        client = Client()
        client.force_login(clerk)
        self._verify(client, facility)
        self.assertFalse(facility.is_verified)

    def test_staff_with_the_permission_can_verify(self):
        facility = make_facility(verified=False)
        officer = make_user(role=User.Role.SUPPORT, is_staff=True)
        officer.user_permissions.add(
            Permission.objects.get(codename="view_facility"),
            Permission.objects.get(codename="change_facility"),
            Permission.objects.get(codename="verify_facility"),
        )
        client = Client()
        client.force_login(officer)
        self._verify(client, facility)
        self.assertTrue(facility.is_verified)