from django.contrib import admin


class OperationalReadOnlyAdmin(admin.ModelAdmin):
    """Expose operational records through the native view permission."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
