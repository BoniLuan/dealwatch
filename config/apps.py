from django.contrib.admin.apps import AdminConfig


class DiscoveryAdminConfig(AdminConfig):
    default_site = "config.admin_site.DiscoveryAdminSite"
