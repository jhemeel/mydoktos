"""Payment gateways behind a small interface, so providers can be swapped.

A real gateway (Paystack, Flutterwave) is a class with a `name` and a
`create_checkout(payment)` method that returns data for the app to open the
gateway's payment page. Point the PAYMENT_GATEWAY setting at it.
"""
from django.conf import settings
from django.utils.module_loading import import_string


class FakeGateway:
    """Development only. Moves no money; a payment is completed by hand."""

    name = "fake"

    def create_checkout(self, payment) -> dict:
        return {"checkout_url": f"https://fake-gateway.invalid/pay/{payment.reference}"}


def get_gateway():
    return import_string(settings.PAYMENT_GATEWAY)()