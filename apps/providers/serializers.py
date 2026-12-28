from rest_framework import serializers

from .models import ProviderProfile


class ProviderSerializer(serializers.ModelSerializer):
    """What a patient may see about a provider when choosing one.
    Deliberately leaves out phone number and licence details."""

    name = serializers.SerializerMethodField()

    class Meta:
        model = ProviderProfile
        fields = ["id", "name", "kind", "specialty", "bio", "offers_home_visits", "offers_video", "offers_audio"]

    def get_name(self, profile):
        return profile.user.get_full_name()