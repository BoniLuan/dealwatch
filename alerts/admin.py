from django.contrib import admin

from config.admin_models import OperationalReadOnlyAdmin

from .models import Alert


@admin.register(Alert)
class AlertAdmin(OperationalReadOnlyAdmin):
    list_display = ("name", "is_active", "updated_at")
    fields = ("name", "is_active", "created_at", "updated_at")
    readonly_fields = fields
    list_filter = ("is_active",)
    search_fields = ("name",)
    list_select_related = ()
