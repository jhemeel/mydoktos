from rest_framework import serializers

from .models import Payment

# What the patient is told. Internal states and gateway data are never shown.
PATIENT_STATUS = {
    Payment.Status.PENDING: "pending",
    Payment.Status.SUCCESS: "paid",
    Payment.Status.FAILED: "failed",
    Payment.Status.FLAGGED: "under_review",
}


class PaymentSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    appointment = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = ["reference", "status", "amount_kobo", "paid_at", "appointment"]

    def get_status(self, payment):
        return PATIENT_STATUS[payment.status]

    def get_appointment(self, payment):
        appointment = payment.invoice.appointment
        return {"id": str(appointment.pk), "status": appointment.status}