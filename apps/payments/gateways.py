"""Payment gateways behind a small interface, so providers can be swapped.

A gateway is a class with:
- `name`: used in the webhook URL, /api/payments/webhook/<name>/
- `create_checkout(payment)`: returns data the app uses to open the payment page
- `parse_webhook(body, headers)`: checks the gateway's signature and returns a
  WebhookResult, or raises InvalidWebhook. Never trust a webhook without this.

Point the PAYMENT_GATEWAY setting at the class to use.
"""
import hashlib
import hmac
import json
from typing import NamedTuple

from django.conf import settings
from django.utils.module_loading import import_string


class InvalidWebhook(Exception):
    """The webhook's signature or content is not valid."""


class WebhookResult(NamedTuple):
    reference: str
    succeeded: bool
    amount_kobo: int | None
    payload: dict


class FakeGateway:
    """Development only. Moves no money; payments are completed with
    `python manage.py simulate_payment`."""

    name = "fake"
    signature_header = "X-Fake-Signature"

    def create_checkout(self, payment) -> dict:
        return {"checkout_url": f"https://fake-gateway.invalid/pay/{payment.reference}"}

    def sign(self, body: bytes) -> str:
        return hmac.new(settings.FAKE_GATEWAY_SECRET.encode(), body, hashlib.sha256).hexdigest()

    def parse_webhook(self, body: bytes, headers) -> WebhookResult:
        signature = headers.get(self.signature_header, "")
        if not hmac.compare_digest(signature, self.sign(body)):
            raise InvalidWebhook("Bad signature")
        try:
            data = json.loads(body)
            reference, status = data["reference"], data["status"]
            amount = data.get("amount_kobo")
        except (ValueError, KeyError, TypeError):
            raise InvalidWebhook("Malformed body")
        if not isinstance(reference, str) or status not in ("success", "failed"):
            raise InvalidWebhook("Malformed body")
        if amount is not None and not isinstance(amount, int):
            raise InvalidWebhook("Malformed body")
        return WebhookResult(reference, status == "success", amount, data)


def get_gateway():
    return import_string(settings.PAYMENT_GATEWAY)()