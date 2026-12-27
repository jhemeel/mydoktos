from django.contrib import admin

# Register your models here.
from .models import Service


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "base_price_kobo", "default_duration_min", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "name")