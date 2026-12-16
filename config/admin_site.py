from datetime import timedelta

from django.contrib.admin import AdminSite
from django.contrib.auth import get_user_model
from django.db.models import Count, F, Q
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from alerts.models import Alert
from monitoring.models import Delivery, TelegramSource, WorkerState
from monitoring.policy import POLL_SECONDS

# A late heartbeat is a freshness signal. The process can still be running.
HEARTBEAT_WINDOW = timedelta(seconds=3 * POLL_SECONDS)
ELIGIBLE_SOURCE = Q(is_active=True, is_authorized=True)
COLLECTION_ISSUE = Q(last_failure_at__isnull=False) & (
    Q(last_success_at__isnull=True) | Q(last_failure_at__gt=F("last_success_at"))
)

GROUPS = (
    (_("Usuários"), (
        ("auth.user", _("Contas"), "user"),
    )),
    (_("Monitoramento"), (
        ("monitoring.telegramsource", _("Fontes do Telegram"), "send"),
        ("monitoring.sourceproposal", _("Solicitações de fontes"), "document"),
        ("alerts.alert", _("Alertas"), "tag"),
        ("monitoring.collectedpublication", _("Publicações"), "document"),
    )),
    (_("Notificações"), (
        ("monitoring.delivery", _("Entregas"), "bell"),
    )),
    (_("Operações"), (
        ("monitoring.workerstate", _("Saúde da operação"), "radar"),
    )),
    (_("Configurações"), (
        ("auth.group", _("Grupos e permissões"), "lock"),
    )),
)


class DiscoveryAdminSite(AdminSite):
    site_header = _("Console administrativo do DealWatch")
    site_title = "DealWatch"
    index_title = _("Visão operacional")
    site_url = reverse_lazy("monitoring:history")
    index_template = "admin/discovery_index.html"

    def each_context(self, request):
        context = super().each_context(request)
        available = {
            item["model"]._meta.label_lower: item
            for app in context["available_apps"] for item in app["models"]
        }
        groups = []
        for name, destinations in GROUPS:
            models = [
                {**available[key], "name": label, "icon": icon}
                for key, label, icon in destinations
                if key in available and (available[key]["admin_url"] or available[key]["add_url"])
            ]
            if models:
                groups.append({"name": name, "models": models})
        context["discovery_groups"] = groups
        return context

    def index(self, request, extra_context=None):
        return super().index(request, {
            **self.operations(request),
            **(extra_context or {}),
        })

    def operations(self, request):
        def can_view(model):
            return self.get_model_admin(model).has_view_or_change_permission(request)

        context = {}
        now = timezone.now()
        if can_view(WorkerState):
            state = WorkerState.objects.filter(pk=1).values("heartbeat_at", "last_failure_at").first()
            heartbeat = state["heartbeat_at"] if state else None
            if heartbeat is None:
                status, tone = _("Sem informação"), "neutral"
            elif heartbeat < now - HEARTBEAT_WINDOW:
                status, tone = _("Heartbeat desatualizado"), "warning"
            else:
                status, tone = _("Operacional"), "success"
            context["worker"] = {
                "state": status, "tone": tone, "heartbeat": heartbeat,
                "failure_at": state["last_failure_at"] if state else None,
                "window_seconds": int(HEARTBEAT_WINDOW.total_seconds()),
            }

        if can_view(TelegramSource):
            context["source_totals"] = TelegramSource.objects.aggregate(
                eligible=Count("pk", filter=ELIGIBLE_SOURCE),
                issues=Count("pk", filter=ELIGIBLE_SOURCE & COLLECTION_ISSUE),
            )
            context["sources"] = TelegramSource.objects.annotate(
                collection_issue=COLLECTION_ISSUE,
            ).order_by("-is_active", "-is_authorized", "-collection_issue", "name", "pk").values(
                "pk", "name", "is_active", "is_authorized", "last_success_at", "cursor", "collection_issue",
            )[:6]

        if can_view(Delivery):
            recent = Q(created_at__gte=now - timedelta(days=7))
            context["delivery_totals"] = Delivery.objects.aggregate(
                pending=Count("pk", filter=Q(status=Delivery.Status.PENDING)),
                failed=Count("pk", filter=recent & Q(status__in=(Delivery.Status.FAILED, Delivery.Status.UNCERTAIN))),
                sent=Count("pk", filter=recent & Q(status=Delivery.Status.SENT)),
            )
            context["recent_deliveries"] = Delivery.objects.filter(recent).only("status", "created_at").order_by(
                "-created_at", "-pk",
            )[:5]
        user_model = get_user_model()
        if can_view(user_model):
            aggregates = {"active_users": Count("pk")}
            if request.user.has_perm("monitoring.view_telegramlink"):
                aggregates["linked_users"] = Count("pk", filter=Q(telegramlink__chat_id__isnull=False))
            context.update(user_model.objects.filter(is_active=True).aggregate(**aggregates))
        if can_view(Alert):
            context["active_alerts"] = Alert.objects.filter(is_active=True).count()
        return context
