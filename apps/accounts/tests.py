from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts import otp
from apps.accounts.models import OTPChallenge, User
from apps.accounts.phone import InvalidPhone, normalize_phone
from apps.notifications.sms import LocMemBackend

PHONE = "+2348012345678"


def last_code():
    """The 6-digit code from the most recent fake SMS."""
    return LocMemBackend.outbox[-1]["body"].split("code is ")[1][:6]


class PhoneTests(TestCase):
    def test_nigerian_formats_all_normalise(self):
        for raw in ["08012345678", "2348012345678", "+2348012345678", " 0801 234 5678 "]:
            self.assertEqual(normalize_phone(raw), PHONE)

    def test_garbage_is_rejected(self):
        for raw in ["", "abc", "12345", "0801"]:
            with self.assertRaises(InvalidPhone):
                normalize_phone(raw)


@override_settings(SMS_BACKEND="apps.notifications.sms.LocMemBackend")
class OTPServiceTests(TestCase):
    def setUp(self):
        LocMemBackend.outbox.clear()

    def test_good_code_logs_in_and_creates_a_patient(self):
        otp.request_otp(PHONE)
        user = otp.verify_otp(PHONE, last_code())
        self.assertEqual(user.phone, PHONE)
        self.assertEqual(user.role, User.Role.PATIENT)
        self.assertFalse(user.has_usable_password())

    def test_existing_user_is_reused_not_duplicated(self):
        existing = User.objects.create_user(PHONE, role=User.Role.DOCTOR)
        otp.request_otp(PHONE)
        user = otp.verify_otp(PHONE, last_code())
        self.assertEqual(user.pk, existing.pk)
        self.assertEqual(user.role, User.Role.DOCTOR)
        self.assertEqual(User.objects.count(), 1)

    def test_code_cannot_be_used_twice(self):
        otp.request_otp(PHONE)
        code = last_code()
        otp.verify_otp(PHONE, code)
        with self.assertRaises(otp.OTPInvalid):
            otp.verify_otp(PHONE, code)

    def test_code_is_not_stored_in_plain_text(self):
        otp.request_otp(PHONE)
        challenge = OTPChallenge.objects.get(phone=PHONE)
        self.assertNotIn(last_code(), challenge.code_hash)
        self.assertEqual(len(challenge.code_hash), 64)

    def test_wrong_code_is_rejected(self):
        otp.request_otp(PHONE)
        good = last_code()
        bad = "000000" if good != "000000" else "111111"
        with self.assertRaises(otp.OTPInvalid):
            otp.verify_otp(PHONE, bad)

    def test_lockout_after_max_wrong_attempts_even_for_the_right_code(self):
        otp.request_otp(PHONE)
        good = last_code()
        bad = "000000" if good != "000000" else "111111"
        for _ in range(5):
            with self.assertRaises(otp.OTPInvalid):
                otp.verify_otp(PHONE, bad)
        with self.assertRaises(otp.OTPInvalid):
            otp.verify_otp(PHONE, good)
        # the failed attempts must really be saved, not rolled back
        self.assertEqual(OTPChallenge.objects.get(phone=PHONE).attempts, 5)

    def test_expired_code_is_rejected(self):
        otp.request_otp(PHONE)
        code = last_code()
        OTPChallenge.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(otp.OTPInvalid):
            otp.verify_otp(PHONE, code)

    def test_cannot_request_again_during_cooldown(self):
        otp.request_otp(PHONE)
        with self.assertRaises(otp.OTPThrottled) as ctx:
            otp.request_otp(PHONE)
        self.assertGreater(ctx.exception.retry_after, 0)
        self.assertEqual(len(LocMemBackend.outbox), 1)

    def test_daily_limit_per_phone(self):
        for _ in range(10):
            OTPChallenge.objects.create(
                phone=PHONE, code_hash="x" * 64, expires_at=timezone.now() - timedelta(minutes=1)
            )
        OTPChallenge.objects.update(created_at=timezone.now() - timedelta(hours=2))
        with self.assertRaises(otp.OTPThrottled):
            otp.request_otp(PHONE)

    def test_inactive_user_cannot_log_in(self):
        User.objects.create_user(PHONE, is_active=False)
        otp.request_otp(PHONE)
        with self.assertRaises(otp.OTPInvalid):
            otp.verify_otp(PHONE, last_code())