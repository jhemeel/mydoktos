from django.contrib import admin

# Register your models here.
from django.contrib import admin, messages

from .models import Facility, FacilityStaff, ProviderAvailability, ProviderProfile


class AvailabilityInline(admin.TabularInline):
    model = ProviderAvailability
    extra = 1


@admin.register(ProviderProfile)
class ProviderProfileAdmin(admin.ModelAdmin):
    inlines = [AvailabilityInline]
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


class FacilityStaffInline(admin.TabularInline):
    model = FacilityStaff
    extra = 1


@admin.register(Facility)
class FacilityAdmin(admin.ModelAdmin):
    inlines = [FacilityStaffInline]
    list_display = ("name", "kind", "state", "is_verified", "is_active")
    list_filter = ("kind", "state", "is_verified", "is_active")
    search_fields = ("name", "licence_number")
    # Verification goes through the actions below, so it needs the permission.
    readonly_fields = ("is_verified",)
    actions = ["verify_selected", "unverify_selected"]

    def has_verify_permission(self, request):
        return request.user.has_perm("providers.verify_facility")

    @admin.action(description="Verify selected facilities", permissions=["verify"])
    def verify_selected(self, request, queryset):
        count = queryset.update(is_verified=True)
        self.message_user(request, f"{count} facility(ies) verified.", messages.SUCCESS)

    @admin.action(description="Remove verification from selected facilities", permissions=["verify"])
    def unverify_selected(self, request, queryset):
        count = queryset.update(is_verified=False)
        self.message_user(request, f"{count} facility(ies) unverified.", messages.WARNING)