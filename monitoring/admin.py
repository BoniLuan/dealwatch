from django.contrib import admin
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import Delivery, TelegramSource, WorkerState

SOURCE_HEALTH = (
    "peer_id", "cursor", "last_attempt_at", "last_success_at", "last_failure_at", "last_failure", "last_gap_at",
)


@admin.register(TelegramSource)
class TelegramSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "identifier", "is_active", "is_authorized", "last_success_at", "last_failure_at")
    list_filter = ("is_active", "is_authorized")
    search_fields = ("name", "identifier")
    readonly_fields = SOURCE_HEALTH
    fieldsets = (
        (None, {"fields": ("name", "identifier", "is_active", "is_authorized", "allow_public_links")}),
        (_("Coleta"), {"fields": SOURCE_HEALTH}),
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
        fields = ["name", "is_active", "is_authorized", "allow_public_links"]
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
class WorkerStateAdmin(admin.ModelAdmin):
    list_display = ("heartbeat_at", "last_failure_at", "last_failure", "pending_count", "oldest_pending_age")
    fields = (*list_display, "collection_after", "send_after")
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description=_("Entregas pendentes"))
    def pending_count(self, obj):
        return Delivery.objects.filter(status=Delivery.Status.PENDING).count()

    @admin.display(description=_("Idade da pendência mais antiga"))
    def oldest_pending_age(self, obj):
        first = Delivery.objects.filter(status=Delivery.Status.PENDING).order_by("created_at").first()
        return str(timezone.now() - first.created_at).split(".")[0] if first else "—"
