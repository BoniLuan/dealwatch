from django.contrib import admin
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from config.admin_models import DiscoveryListAdmin, OperationalReadOnlyAdmin

from .filters import format_brl
from .models import CollectedPublication, Delivery, TelegramSource, WorkerState

SOURCE_HEALTH = (
    "cursor", "last_attempt_at", "last_success_at", "last_failure_at", "last_failure", "last_gap_at",
)


@admin.register(TelegramSource)
class TelegramSourceAdmin(DiscoveryListAdmin):
    list_display = ("name", "identifier", "is_active", "is_authorized", "last_success_at", "last_failure_at")
    list_filter = ("is_active", "is_authorized")
    search_fields = ("name", "identifier")
    search_help_text = _("Busque pelo nome ou endereço do canal.")
    ordering = ("name", "pk")
    readonly_fields = SOURCE_HEALTH
    fieldsets = (
        (None, {"fields": ("name", "identifier", "is_active", "is_authorized", "allow_public_links")}),
        (_("Fotos da publicação"), {
            "fields": ("media_storage", "media_history", "media_telegram"),
            "description": _("Ative somente os usos de mídia expressamente autorizados para esta fonte."),
        }),
        (_("Diagnóstico da coleta"), {"fields": SOURCE_HEALTH, "classes": ("collapse",)}),
    )

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.peer_id is not None:
            return (*self.readonly_fields, "identifier")
        return self.readonly_fields

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            return

        before = TelegramSource.objects.get(pk=obj.pk)
        fields = ["name", "is_active", "is_authorized", "allow_public_links",
                  "media_storage", "media_history", "media_telegram"]
        if before.can_store_media and not obj.can_store_media:
            obj.media_revision = before.media_revision + 1
            fields.append("media_revision")
        if before.peer_id is None:
            fields.append("identifier")
        was_enabled = before.is_active and before.is_authorized
        if not was_enabled and obj.is_active and obj.is_authorized:
            obj.cursor = None
            obj.covered_until = None
            obj.retry_at = None
            obj.public_username = ""
            fields.extend(["cursor", "covered_until", "retry_at", "public_username"])
        obj.save(update_fields=fields)
        if not obj.is_active or not obj.is_authorized:
            Delivery.objects.filter(
                publication__source=obj, status=Delivery.Status.PENDING,
            ).update(status=Delivery.Status.SUPPRESSED, reason="source_disabled", updated_at=timezone.now())


@admin.register(WorkerState)
class WorkerStateAdmin(OperationalReadOnlyAdmin):
    list_display = ("heartbeat_at", "last_failure_at", "last_failure")
    fields = (*list_display, "collection_after", "send_after")
    readonly_fields = (*fields, "pending_count", "oldest_pending_age")

    def delivery_metrics(self, request):
        if self.admin_site.get_model_admin(Delivery).has_view_or_change_permission(request):
            return ("pending_count", "oldest_pending_age")
        return ()

    def get_list_display(self, request):
        return (*self.list_display, *self.delivery_metrics(request))

    def get_fields(self, request, obj=None):
        return (*self.fields, *self.delivery_metrics(request))

    @admin.display(description=_("Entregas pendentes"))
    def pending_count(self, obj):
        return Delivery.objects.filter(status=Delivery.Status.PENDING).count()

    @admin.display(description=_("Idade da pendência mais antiga"))
    def oldest_pending_age(self, obj):
        first = Delivery.objects.filter(status=Delivery.Status.PENDING).order_by("created_at").first()
        return str(timezone.now() - first.created_at).split(".")[0] if first else "—"


@admin.register(Delivery)
class DeliveryAdmin(OperationalReadOnlyAdmin):
    list_display = ("state", "created_at", "updated_at")
    fields = ("state", "created_at", "updated_at", "reason", "error_code")
    readonly_fields = fields
    list_filter = ("status", "created_at")
    search_fields = ("reason",)
    ordering = ("-created_at", "-pk")

    @admin.display(description=_("Estado"), ordering="status")
    def state(self, obj):
        return format_html('<span class="admin-state admin-state--{}">{}</span>', obj.status, obj.get_status_display())


@admin.register(CollectedPublication)
class CollectedPublicationAdmin(OperationalReadOnlyAdmin):
    list_display = ("message_id", "published_at", "price_display")
    fields = list_display
    readonly_fields = (*fields, "source")
    search_fields = ("=message_id",)
    list_filter = ("published_at",)
    ordering = ("-published_at", "-pk")

    @admin.display(description=_("Preço informado"), ordering="price_cents", empty_value="—")
    def price_display(self, obj):
        return f"R$ {format_brl(obj.price_cents)}" if obj.price_cents is not None else None

    def can_view_source(self, request):
        return self.admin_site.get_model_admin(TelegramSource).has_view_or_change_permission(request)

    def get_list_display(self, request):
        return (*self.list_display, "source") if self.can_view_source(request) else self.list_display

    def get_list_select_related(self, request):
        return ("source",) if self.can_view_source(request) else ()

    def get_fields(self, request, obj=None):
        return (*self.fields, "source") if self.can_view_source(request) else self.fields
