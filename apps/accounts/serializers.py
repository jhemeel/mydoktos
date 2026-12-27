from rest_framework import serializers

from .models import User
from .phone import InvalidPhone, normalize_phone


class PhoneField(serializers.CharField):
    def to_internal_value(self, data):
        raw = super().to_internal_value(data)
        try:
            return normalize_phone(raw)
        except InvalidPhone as exc:
            raise serializers.ValidationError(str(exc))


class OTPRequestSerializer(serializers.Serializer):
    phone = PhoneField()


class OTPVerifySerializer(serializers.Serializer):
    phone = PhoneField()
    code = serializers.RegexField(r"^\d{6}$", error_messages={"invalid": "Enter the 6-digit code"})


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "phone", "role", "first_name", "last_name", "email"]
        read_only_fields = ["id", "phone", "role"]