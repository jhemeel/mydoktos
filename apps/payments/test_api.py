import json
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from apps.bookings.models import Appointment, AppointmentStatusChange
from apps.common.testing import make_appointment, make_bookable_provider, make_patient, make_user
from apps.payments.gateways import FakeGateway
from apps.payments.models import Invoice, Payment
from apps.payments.services import get_or_create_invoice, start_payment

S = Appointment.Status


def api_as(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


class PayEndpointTests(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        self.doctor_user, self.doctor = make_bookable_provider()
        self.appt = make_appointment(self.patient, self.doctor, status=S.REQUESTED)
        self.url = reverse("appointment-pay", args=[self.appt.pk])
        self.client = api_as(self.account)

    def test_booker_gets_a_payment_to_complete(self):
        res = self.client.post(self.url)
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["status"], "pending")
        self.assertEqual(res.data["amount_kobo"], 500000)
        self.assertTrue(res.data["reference"].startswith("MYD-"))
        self.assertIn("checkout_url", res.data["checkout"])
        self.assertEqual(Invoice.objects.count(), 1)

    def test_calling_again_retries_with_a_new_reference_and_the_same_invoice(self):
        first = self.client.post(self.url).data["reference"]
        second = self.client.post(self.url).data["reference"]
        self.assertNotEqual(first, second)
        self.assertEqual(Invoice.objects.count(), 1)

    def test_the_amount_always_comes_from_the_server(self):
        res = self.client.post(self.url, {"amount_kobo": 1}, format="json")
        self.assertEqual(res.data["amount_kobo"], 500000)

    def test_cannot_pay_for_an_appointment_that_is_not_waiting(self):
        for status in (S.CONFIRMED, S.CANCELLED):
            with self.subTest(status=status):
                appt = make_appointment(make_patient(self.account), self.doctor, status=status)
                res = self.client.post(reverse("appointment-pay", args=[appt.pk]))
                self.assertEqual(res.status_code, 400)

    def test_a_stranger_gets_a_404(self):
        self.assertEqual(api_as(make_user()).post(self.url).status_code, 404)

    def test_the_provider_cannot_pay_on_the_patients_behalf(self):
        self.appt.status = S.CONFIRMED
        self.appt.save()
        self.assertEqual(api_as(self.doctor_user).post(self.url).status_code, 403)

    def test_login_is_required(self):
        self.assertEqual(APIClient().post(self.url).status_code, 401)


class WebhookTests(TestCase):
    def setUp(self):
        self.gateway = FakeGateway()
        self.doctor_user, self.doctor = make_bookable_provider()
        self.patient = make_patient()
        self.appt = make_appointment(self.patient, self.doctor, status=S.REQUESTED)
        self.payment = start_payment(get_or_create_invoice(self.appt))
        self.url = reverse("payment-webhook", args=["fake"])
        # the webhook must work for a caller with no login and no CSRF token
        self.client = Client(enforce_csrf_checks=True)

    def send(self, status="success", amount=None, reference=None, signature=None, raw=None):
        body = raw if raw is not None else json.dumps(
            {
                "reference": reference or self.payment.reference,
                "status": status,
                "amount_kobo": self.payment.amount_kobo if amount is None else amount,
            }
        ).encode()
        headers = {} if signature == "" else {"HTTP_X_FAKE_SIGNATURE": signature or self.gateway.sign(body)}
        return self.client.post(self.url, data=body, content_type="application/json", **headers)

    def refresh(self):
        self.payment.refresh_from_db()
        self.appt.refresh_from_db()

    def test_a_signed_success_confirms_the_appointment(self):
        res = self.send()
        self.assertEqual(res.status_code, 200)
        self.refresh()
        self.assertEqual(self.payment.status, "success")
        self.assertEqual(self.appt.status, S.CONFIRMED)

    def test_a_bad_signature_is_rejected_and_changes_nothing(self):
        res = self.send(signature="0" * 64)
        self.assertEqual(res.status_code, 400)
        self.refresh()
        self.assertEqual((self.payment.status, self.appt.status), ("pending", S.REQUESTED))

    def test_a_missing_signature_is_rejected(self):
        self.assertEqual(self.send(signature="").status_code, 400)
        self.refresh()
        self.assertEqual(self.appt.status, S.REQUESTED)

    def test_a_body_changed_after_signing_is_rejected(self):
        good_body = json.dumps({"reference": self.payment.reference, "status": "failed", "amount_kobo": 1}).encode()
        forged = json.dumps(
            {"reference": self.payment.reference, "status": "success", "amount_kobo": self.payment.amount_kobo}
        ).encode()
        res = self.send(raw=forged, signature=self.gateway.sign(good_body))
        self.assertEqual(res.status_code, 400)
        self.refresh()
        self.assertEqual(self.appt.status, S.REQUESTED)

    def test_a_signed_but_malformed_body_is_rejected(self):
        bodies = (b"not json", b"[]", b'{"reference": 5, "status": "success"}', b'{"reference": "x", "status": "maybe"}')
        for body in bodies:
            with self.subTest(body=body):
                res = self.client.post(
                    self.url, data=body, content_type="application/json",
                    HTTP_X_FAKE_SIGNATURE=self.gateway.sign(body),
                )
                self.assertEqual(res.status_code, 400)

    def test_the_same_notification_twice_is_harmless(self):
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(AppointmentStatusChange.objects.count(), 1)
        self.assertEqual(Payment.objects.filter(status="success").count(), 1)

    def test_a_failed_payment_leaves_the_appointment_waiting(self):
        self.assertEqual(self.send(status="failed").status_code, 200)
        self.refresh()
        self.assertEqual((self.payment.status, self.appt.status), ("failed", S.REQUESTED))

    def test_a_wrong_amount_is_flagged_and_still_answered_200(self):
        self.assertEqual(self.send(amount=100).status_code, 200)
        self.refresh()
        self.assertEqual((self.payment.status, self.appt.status), ("flagged", S.REQUESTED))

    def test_an_unknown_reference_is_acknowledged_but_ignored(self):
        self.assertEqual(self.send(reference="MYD-DOESNOTEXIST").status_code, 200)
        self.refresh()
        self.assertEqual(self.appt.status, S.REQUESTED)

    def test_the_url_must_name_the_configured_gateway(self):
        res = self.client.post(
            reverse("payment-webhook", args=["paystack"]), data=b"{}", content_type="application/json"
        )
        self.assertEqual(res.status_code, 404)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)


class PaymentStatusTests(TestCase):
    def setUp(self):
        self.account = make_user()
        self.patient = make_patient(self.account, relationship="self")
        _, self.doctor = make_bookable_provider()
        self.appt = make_appointment(self.patient, self.doctor, status=S.REQUESTED)
        self.payment = start_payment(get_or_create_invoice(self.appt))
        self.url = reverse("payment-detail", args=[self.payment.reference])

    def test_owner_sees_the_status_and_the_appointment_state(self):
        res = api_as(self.account).get(self.url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "pending")
        self.assertEqual(res.data["appointment"], {"id": str(self.appt.pk), "status": "requested"})

    def test_status_follows_the_payment(self):
        from apps.payments.services import record_payment_result

        record_payment_result(reference=self.payment.reference, succeeded=True, amount_kobo=self.payment.amount_kobo)
        res = api_as(self.account).get(self.url)
        self.assertEqual(res.data["status"], "paid")
        self.assertEqual(res.data["appointment"]["status"], "confirmed")

    def test_flagged_payments_show_as_under_review_with_no_internal_detail(self):
        from apps.payments.services import record_payment_result

        record_payment_result(reference=self.payment.reference, succeeded=True, amount_kobo=1)
        res = api_as(self.account).get(self.url)
        self.assertEqual(res.data["status"], "under_review")
        self.assertNotIn("gateway_payload", res.data)
        self.assertNotIn("flag_reason", json.dumps(res.data, default=str))

    def test_someone_elses_payment_is_a_404(self):
        self.assertEqual(api_as(make_user()).get(self.url).status_code, 404)

    def test_login_is_required(self):
        self.assertEqual(APIClient().get(self.url).status_code, 401)


class SimulatePaymentCommandTests(TestCase):
    def setUp(self):
        _, doctor = make_bookable_provider()
        self.appt = make_appointment(make_patient(), doctor, status=S.REQUESTED)
        self.payment = start_payment(get_or_create_invoice(self.appt))

    def run_command(self, *args):
        out = StringIO()
        call_command("simulate_payment", self.payment.reference, *args, stdout=out)
        return out.getvalue()

    @override_settings(DEBUG=True)
    def test_it_completes_a_payment_through_the_real_webhook(self):
        self.assertIn("success", self.run_command())
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.CONFIRMED)

    @override_settings(DEBUG=True)
    def test_it_can_report_a_failure(self):
        self.assertIn("failed", self.run_command("--fail"))
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.REQUESTED)

    @override_settings(DEBUG=True)
    def test_it_can_report_a_wrong_amount(self):
        self.assertIn("flagged", self.run_command("--amount", "100"))

    def test_it_refuses_to_run_outside_debug(self):
        with self.assertRaises(CommandError):
            self.run_command()
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, S.REQUESTED)

    @override_settings(DEBUG=True)
    def test_unknown_reference_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command("simulate_payment", "MYD-NOPE", stdout=StringIO())