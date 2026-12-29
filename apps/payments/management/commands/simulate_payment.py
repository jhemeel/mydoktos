"""Development only: complete a fake payment through the real webhook."""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test import Client
from django.urls import reverse

from apps.payments.gateways import FakeGateway
from apps.payments.models import Payment


class Command(BaseCommand):
    help = "Development only: report a fake payment as paid (or failed) through the real webhook."

    def add_arguments(self, parser):
        parser.add_argument("reference", help="The payment reference, e.g. MYD-1234...")
        parser.add_argument("--fail", action="store_true", help="Report the payment as failed")
        parser.add_argument("--amount", type=int, help="Report this amount in kobo (default: the right amount)")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("This command only runs when DJANGO_DEBUG is on.")
        try:
            payment = Payment.objects.get(reference=options["reference"])
        except Payment.DoesNotExist:
            raise CommandError("No payment has that reference.")

        amount = options["amount"] if options["amount"] is not None else payment.amount_kobo
        body = json.dumps(
            {
                "reference": payment.reference,
                "status": "failed" if options["fail"] else "success",
                "amount_kobo": amount,
            }
        ).encode()
        gateway = FakeGateway()
        response = Client(HTTP_HOST="127.0.0.1").post(
            reverse("payment-webhook", args=[gateway.name]),
            data=body,
            content_type="application/json",
            HTTP_X_FAKE_SIGNATURE=gateway.sign(body),
        )
        payment.refresh_from_db()
        self.stdout.write(f"Webhook answered {response.status_code}. Payment is now: {payment.status}")