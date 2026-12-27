from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.notifications.sms import LocMemBackend

PHONE = "+2348012345678"


def last_code():
    return LocMemBackend.outbox[-1]["body"].split("code is ")[1][:6]


@override_settings(SMS_BACKEND="apps.notifications.sms.LocMemBackend")
class AuthAPITests(TestCase):
    def setUp(self):
        LocMemBackend.outbox.clear()
        cache.clear()  # throttle counters live in the cache; start each test clean
        self.client = APIClient()
        self.request_url = reverse("otp-request")
        self.verify_url = reverse("otp-verify")

    def request_code(self, phone="08012345678"):
        return self.client.post(self.request_url, {"phone": phone}, format="json")

    def verify(self, code, phone="08012345678", **extra):
        return self.client.post(self.verify_url, {"phone": phone, "code": code, **extra}, format="json")

    def log_in(self):
        self.request_code()
        token = self.verify(last_code()).data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_request_returns_202_and_sends_an_sms(self):
        res = self.request_code()
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(LocMemBackend.outbox), 1)
        self.assertEqual(LocMemBackend.outbox[0]["to"], PHONE)

    def test_invalid_phone_is_a_400(self):
        self.assertEqual(self.request_code("abc").status_code, 400)
        self.assertEqual(len(LocMemBackend.outbox), 0)

    def test_answer_is_the_same_for_known_and_unknown_numbers(self):
        User.objects.create_user(PHONE)
        known = self.request_code("08012345678")
        cache.clear()
        unknown = self.request_code("08099999999")
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)

    def test_second_request_within_cooldown_is_429_with_retry_after(self):
        self.assertEqual(self.request_code().status_code, 202)
        res = self.request_code()
        self.assertEqual(res.status_code, 429)
        self.assertIn("Retry-After", res)
        self.assertEqual(len(LocMemBackend.outbox), 1)

    def test_verify_returns_tokens_and_a_patient_user(self):
        self.request_code()
        res = self.verify(last_code())
        self.assertEqual(res.status_code, 200)
        self.assertIn("access", res.data)
        self.assertIn("refresh", res.data)
        self.assertEqual(res.data["user"]["role"], "patient")

    def test_wrong_code_is_400_with_no_tokens(self):
        self.request_code()
        good = last_code()
        bad = "000000" if good != "000000" else "111111"
        res = self.verify(bad)
        self.assertEqual(res.status_code, 400)
        self.assertNotIn("access", res.data)

    def test_malformed_code_is_400(self):
        self.request_code()
        self.assertEqual(self.verify("12ab").status_code, 400)

    def test_client_cannot_choose_a_role_at_login(self):
        self.request_code()
        res = self.verify(last_code(), role="admin", is_staff=True, is_superuser=True)
        self.assertEqual(res.status_code, 200)
        user = User.objects.get(phone=PHONE)
        self.assertEqual(user.role, User.Role.PATIENT)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_me_requires_a_token(self):
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)

    def test_me_works_with_a_token(self):
        self.log_in()
        res = self.client.get(reverse("me"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["phone"], PHONE)

    def test_a_garbage_token_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer not-a-real-token")
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)

    def test_user_can_update_name_but_not_role_or_phone(self):
        self.log_in()
        self.client.patch(
            reverse("me"),
            {"first_name": "Ada", "role": "admin", "phone": "+2348099999999"},
            format="json",
        )
        user = User.objects.get(phone=PHONE)
        self.assertEqual(user.first_name, "Ada")
        self.assertEqual(user.role, User.Role.PATIENT)

    def test_refresh_token_works_once_then_is_blacklisted(self):
        self.request_code()
        refresh = self.verify(last_code()).data["refresh"]
        url = reverse("token-refresh")
        first = self.client.post(url, {"refresh": refresh}, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertIn("access", first.data)
        again = self.client.post(url, {"refresh": refresh}, format="json")
        self.assertEqual(again.status_code, 401)

    def test_deactivated_user_loses_access_immediately(self):
        self.log_in()
        User.objects.filter(phone=PHONE).update(is_active=False)
        self.assertEqual(self.client.get(reverse("me")).status_code, 401)