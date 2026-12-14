from django.contrib import admin


class DiscoveryListAdmin(admin.ModelAdmin):
    list_per_page = 25
    list_max_show_all = 0
    show_full_result_count = False
    show_facets = admin.ShowFacets.NEVER
    change_list_template = "admin/discovery_list.html"
    change_form_template = "admin/discovery_form.html"


class OperationalReadOnlyAdmin(DiscoveryListAdmin):
    """Expose operational records through the native view permission."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
