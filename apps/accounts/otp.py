"""Phone OTP login: request a code, then verify it."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.notifications.sms import send_sms

from .models import OTPChallenge, User
from .phone import InvalidPhone, normalize_phone  # noqa: F401


class OTPThrottled(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__("Too many code requests")


class OTPInvalid(Exception):
    """Wrong, expired, used or locked-out code. Deliberately not specific."""


def _hash(phone: str, code: str) -> str:
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def request_otp(phone: str, ip: str | None = None) -> None:
    now = timezone.now()
    recent = OTPChallenge.objects.filter(phone=phone).order_by("-created_at")

    last = recent.first()
    if last:
        wait = settings.OTP_RESEND_COOLDOWN_SECONDS - (now - last.created_at).total_seconds()
        if wait > 0:
            raise OTPThrottled(int(wait) + 1)

    sent_today = recent.filter(created_at__gte=now - timedelta(days=1)).count()
    if sent_today >= settings.OTP_MAX_PER_PHONE_PER_DAY:
        raise OTPThrottled(3600)

    code = f"{secrets.randbelow(10**6):06d}"
    OTPChallenge.objects.create(
        phone=phone,
        code_hash=_hash(phone, code),
        expires_at=now + timedelta(seconds=settings.OTP_TTL_SECONDS),
        ip_address=ip,
    )
    minutes = settings.OTP_TTL_SECONDS // 60
    send_sms(phone, f"Your mydoktos code is {code}. It expires in {minutes} minutes. Do not share it.")


@transaction.atomic
def _consume_challenge(phone: str, code: str) -> bool:
    """Check the code and record the attempt. Returns True on success.

    It returns a result instead of raising, on purpose: an exception inside a
    transaction would roll back the attempt counter and disable the lockout.
    """
    now = timezone.now()
    challenge = (
        OTPChallenge.objects.select_for_update()
        .filter(phone=phone, consumed_at__isnull=True, expires_at__gt=now)
        .order_by("-created_at")
        .first()
    )
    if challenge is None or challenge.attempts >= settings.OTP_MAX_ATTEMPTS:
        return False

    challenge.attempts += 1
    if not hmac.compare_digest(challenge.code_hash, _hash(phone, code or "")):
        challenge.save(update_fields=["attempts", "updated_at"])
        return False

    challenge.consumed_at = now
    challenge.save(update_fields=["attempts", "consumed_at", "updated_at"])
    return True


def verify_otp(phone: str, code: str) -> User:
    """Verify the code and return the user, creating a patient on first login."""
    user = User.objects.filter(phone=phone).first()
    if user is not None and not user.is_active:
        raise OTPInvalid()

    if not _consume_challenge(phone, code):
        raise OTPInvalid()

    if user is None:
        user = User(phone=phone, role=User.Role.PATIENT)
        user.set_unusable_password()
        user.save()
    return user