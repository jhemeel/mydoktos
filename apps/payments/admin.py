from django.contrib import admin

# Register your models here.
"""Finance records are visible to staff but can never be edited or deleted here."""

from .models import Invoice, Payment


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ("reference", "status", "amount_kobo", "gateway", "paid_at", "created_at")
    list_filter = ("status", "gateway")
    search_fields = ("reference",)


@admin.register(Invoice)
class InvoiceAdmin(ReadOnlyAdmin):
    list_display = ("id", "status", "subtotal_kobo", "patient_due_kobo", "currency", "created_at")
    list_filter = ("status",)