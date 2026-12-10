from django.contrib import admin

from .models import TelegramSource


@admin.register(TelegramSource)
class TelegramSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "identifier", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "identifier")
