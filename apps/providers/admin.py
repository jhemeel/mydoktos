from django.contrib import admin

# Register your models here.
from django.contrib import admin, messages

from .models import ProviderProfile


@admin.register(ProviderProfile)
class ProviderProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "licence_body", "licence_number", "verification_status", "verified_at")
    list_filter = ("kind", "verification_status", "licence_body")
    search_fields = ("licence_number", "user__phone")
    # Status changes go through the actions below, so each one is recorded.
    readonly_fields = ("verification_status", "verified_by", "verified_at")
    actions = ["verify_selected", "suspend_selected"]

    def has_verify_permission(self, request):
        return request.user.has_perm("providers.verify_provider")

    @admin.action(description="Verify selected providers", permissions=["verify"])
    def verify_selected(self, request, queryset):
        for profile in queryset:
            profile.verify(by=request.user)
        self.message_user(request, f"{queryset.count()} provider(s) verified.", messages.SUCCESS)

    @admin.action(description="Suspend selected providers", permissions=["verify"])
    def suspend_selected(self, request, queryset):
        for profile in queryset:
            profile.suspend(by=request.user)
        self.message_user(request, f"{queryset.count()} provider(s) suspended.", messages.WARNING)