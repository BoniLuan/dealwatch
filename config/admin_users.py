"""Project-specific presentation for Django's users and groups."""

from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import Count, Exists, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy as _

from alerts.models import Alert
from monitoring.models import TelegramLink

from .admin_models import DiscoveryListAdmin


class DiscoveryUserAdmin(UserAdmin, DiscoveryListAdmin):
    change_form_template = "admin/discovery_user.html"
    list_display = ("username", "email", "is_active", "is_staff", "last_login")
    list_filter = ("is_active", "is_staff", "is_superuser", "groups")
    fieldsets = (
        (_("Conta"), {"fields": ("username", "is_active")}),
        (_("Contato"), {"fields": ("first_name", "last_name", "email")}),
        (_("Acesso administrativo"), {
            "fields": ("is_staff", "is_superuser", "groups", "user_permissions"),
            "classes": ("collapse",),
        }),
        (_("Datas da conta"), {"fields": ("last_login", "date_joined"), "classes": ("collapse",)}),
    )

    def can_view_links(self, request):
        return request.user.has_perm("monitoring.view_telegramlink")

    def can_view_alerts(self, request):
        return self.admin_site.get_model_admin(Alert).has_view_or_change_permission(request)

    def get_list_display(self, request):
        columns = super().get_list_display(request)
        if self.can_view_links(request):
            columns += ("telegram_linked",)
        if self.can_view_alerts(request):
            columns += ("alert_count",)
        return columns

    def get_queryset(self, request):
        users = super().get_queryset(request)
        if self.can_view_links(request):
            users = users.annotate(
                has_telegram=Exists(TelegramLink.objects.filter(user_id=OuterRef("pk"), chat_id__isnull=False)),
            )
        if self.can_view_alerts(request):
            alerts = Alert.objects.filter(owner_id=OuterRef("pk")).order_by().values("owner_id")
            users = users.annotate(alert_total=Coalesce(Subquery(alerts.annotate(total=Count("pk")).values("total")), Value(0)))
        return users

    @admin.display(description=_("Telegram vinculado"), boolean=True, ordering="has_telegram")
    def telegram_linked(self, user):
        return user.has_telegram

    @admin.display(description=_("Alertas"), ordering="alert_total")
    def alert_count(self, user):
        return user.alert_total


class DiscoveryGroupAdmin(GroupAdmin, DiscoveryListAdmin):
    pass


def register_accounts(site):
    for model, model_admin in ((get_user_model(), DiscoveryUserAdmin), (Group, DiscoveryGroupAdmin)):
        site.unregister(model)
        site.register(model, model_admin)
