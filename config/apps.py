from django.contrib.admin.apps import AdminConfig


class DiscoveryAdminConfig(AdminConfig):
    default_site = "config.admin_site.DiscoveryAdminSite"

    def ready(self):
        super().ready()
        from django.contrib import admin

        from .admin_users import register_accounts

        register_accounts(admin.site)
