from datetime import date

from rest_framework import serializers

from .models import Patient


class PatientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Patient
        fields = [
            "id",
            "relationship",
            "full_name",
            "date_of_birth",
            "sex",
            "phone",
            "blood_group",
            "genotype",
            "emergency_contact_name",
            "emergency_contact_phone",
        ]
        read_only_fields = ["id"]

    def validate_date_of_birth(self, value):
        if value > date.today():
            raise serializers.ValidationError("Date of birth cannot be in the future.")
        return value

    def validate(self, attrs):
        # The database allows only one "self" patient per account. Check here
        # so the client gets a clear 400 instead of a server error.
        user = self.context["request"].user
        relationship = attrs.get("relationship", getattr(self.instance, "relationship", Patient.Relationship.SELF))
        if relationship == Patient.Relationship.SELF:
            existing = Patient.objects.filter(account=user, relationship=Patient.Relationship.SELF)
            if self.instance is not None:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError(
                    {"relationship": "This account already has a patient marked as 'self'."}
                )
        return attrs