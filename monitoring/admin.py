from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from config.admin_models import DiscoveryListAdmin, OperationalReadOnlyAdmin

from .filters import format_brl
from .models import CollectedPublication, Delivery, SourceProposal, TelegramSource, WorkerState
from .source_requests import approval_error, decide_source, queue_validation, validation_fresh

SOURCE_HEALTH = (
    "cursor", "last_attempt_at", "last_success_at", "last_failure_at", "last_failure", "last_gap_at",
)
VALIDATION_LABELS = {
    "ok": _("Canal verificado"),
    "inaccessible": _("Canal inacessível pela sessão de coleta"),
    "not_channel": _("O endereço precisa apontar para um canal de transmissão"),
    "canonical_mismatch": _("O endereço informado difere do endereço canônico"),
    "identity_changed": _("A identidade do canal mudou"),
    "duplicate": _("A identidade já pertence a outra fonte"),
}


def validation_display(obj):
    if obj.validation_requested_at:
        return _("Aguardando verificação pelo coletor")
    return VALIDATION_LABELS.get(obj.validation_result, _("Aguardando solicitação de verificação"))


class TelegramSourceForm(forms.ModelForm):
    allow_commercial_links = forms.BooleanField(
        label=_("Autoriza compartilhar links de ofertas"), required=False,
        help_text=_("Marque somente se a fonte autorizou expressamente a redistribuição de links comerciais."),
    )

    class Meta:
        model = TelegramSource
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        current = self._initial_source()
        about_to_activate = cleaned.get("is_active") and cleaned.get("is_authorized") and not (
            current and current.is_active and current.is_authorized
        )
        if about_to_activate and not (current and current.peer_id and validation_fresh(current, timezone.now())):
            raise forms.ValidationError(_("Salve a fonte e use Validar acesso pelo coletor antes de ativá-la."))
        return cleaned

    def _initial_source(self):
        return TelegramSource.objects.filter(pk=self.instance.pk).first() if self.instance.pk else None


@admin.register(TelegramSource)
class TelegramSourceAdmin(DiscoveryListAdmin):
    form = TelegramSourceForm
    list_display = ("name", "identifier", "is_active", "is_authorized", "last_success_at", "last_failure_at")
    list_filter = ("is_active", "is_authorized")
    search_fields = ("name", "identifier")
    search_help_text = _("Busque pelo nome ou endereço do canal.")
    ordering = ("name", "pk")
    readonly_fields = (*SOURCE_HEALTH, "validation_status", "validated_at")
    raw_id_fields = ("allowed_users",)
    actions = ("validate_access",)
    fieldsets = (
        (None, {"fields": ("name", "identifier", "is_active", "is_authorized", "allow_public_links")}),
        (_("Acesso"), {"fields": ("allowed_users", "validation_status", "validated_at")}),
        (_("Links de ofertas"), {"fields": ("allow_commercial_links",)}),
        (_("Fotos da publicação"), {
            "fields": ("media_storage", "media_history", "media_telegram"),
            "description": _("Ative somente os usos de mídia expressamente autorizados para esta fonte."),
        }),
        (_("Diagnóstico da coleta"), {"fields": SOURCE_HEALTH, "classes": ("collapse",)}),
    )

    @admin.display(description=_("Validação pelo coletor"))
    def validation_status(self, obj):
        return validation_display(obj)

    @admin.action(description=_("Validar acesso pelo coletor"), permissions=["change"])
    @transaction.atomic
    def validate_access(self, request, queryset):
        selected = list(queryset[:2])
        if len(selected) != 1:
            self.message_user(request, _("Selecione uma fonte por vez."), level="error")
            return
        queue_validation(selected[0], timezone.now())
        self.message_user(request, _("Verificação enfileirada."))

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
        fields = ["name", "is_active", "is_authorized", "allow_public_links", "allow_commercial_links",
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
            obj.public_audience = False
            fields.extend(["cursor", "covered_until", "retry_at", "public_username", "public_audience"])
        obj.save(update_fields=fields)
        if not obj.is_active or not obj.is_authorized:
            Delivery.objects.filter(
                publication__source=obj, status=Delivery.Status.PENDING,
            ).update(status=Delivery.Status.SUPPRESSED, reason="source_disabled", updated_at=timezone.now())


class SourceProposalForm(forms.ModelForm):
    decision = forms.ChoiceField(label=_("Ação"), required=False, choices=(
        ("", _("Selecione uma ação")), ("validate", _("Validar pelo coletor")),
        ("approve", _("Aprovar e preparar o cadastro")), ("reject", _("Rejeitar")),
    ))
    decision_note = forms.CharField(
        label=_("Motivo interno da decisão"), max_length=240, required=False, widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta:
        model = SourceProposal
        fields = ()

    def clean(self):
        cleaned = super().clean()
        decision = cleaned.get("decision")
        if decision and self.instance.status != SourceProposal.Status.PENDING:
            raise forms.ValidationError(_("A solicitação já foi avaliada."))
        if decision in {"approve", "reject"} and not cleaned.get("decision_note"):
            self.add_error("decision_note", _("Registre o motivo da decisão."))
        if decision == "approve" and (error := approval_error(self.instance, timezone.now())):
            self.add_error("decision", error)
        return cleaned


@admin.register(SourceProposal)
class SourceProposalAdmin(DiscoveryListAdmin):
    form = SourceProposalForm
    actions = None
    list_display = ("identifier", "status", "created_at", "requester_count", "validation_status")
    list_filter = ("status",)
    ordering = ("-created_at",)
    readonly_fields = ("identifier", "status", "created_at", "validation_status", "validated_at",
                       "decided_by", "decided_at", "reason", "requester_count")
    fields = (*readonly_fields, "decision", "decision_note")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(request_count=Count("requests"))

    @admin.display(description=_("Solicitações"))
    def requester_count(self, obj):
        return obj.request_count

    @admin.display(description=_("Validação pelo coletor"))
    def validation_status(self, obj):
        return validation_display(obj)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST" and request.POST.get("decision") == "approve":
            if not request.user.has_perms(("monitoring.add_telegramsource", "monitoring.change_telegramsource")):
                raise PermissionDenied
        return super().changeform_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        if decision := form.cleaned_data["decision"]:
            decide_source(obj, request.user, decision, form.cleaned_data["decision_note"], timezone.now())
            obj.refresh_from_db()


@admin.register(WorkerState)
class WorkerStateAdmin(OperationalReadOnlyAdmin):
    list_display = ("heartbeat_at", "last_failure_at", "last_failure")
    fields = (*list_display, "collection_after", "send_after", "collection_replays")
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

    @admin.display(description=_("Publicações já registradas ignoradas"))
    def collection_replays(self, obj):
        return obj.replayed_publications or 0


class CrossSourceFilter(admin.SimpleListFilter):
    title = _("Equivalência entre fontes")
    parameter_name = "equivalence"

    def lookups(self, request, model_admin):
        return (("observed", _("Registrada sem supressão")), ("suppressed", _("Suprimida")))

    def queryset(self, request, queryset):
        if self.value() == "observed":
            return queryset.filter(duplicate_of_id__isnull=False).exclude(reason="cross_source_duplicate")
        if self.value() == "suppressed":
            return queryset.filter(reason="cross_source_duplicate")
        return queryset


@admin.register(Delivery)
class DeliveryAdmin(OperationalReadOnlyAdmin):
    list_display = ("state", "equivalence", "created_at", "updated_at")
    fields = (*list_display, "duplicate_reference", "reason", "error_code")
    readonly_fields = fields
    list_filter = ("status", "created_at", CrossSourceFilter)
    search_fields = ("reason",)
    ordering = ("-created_at", "-pk")

    @admin.display(description=_("Estado"), ordering="status")
    def state(self, obj):
        return format_html('<span class="admin-state admin-state--{}">{}</span>', obj.status, obj.get_status_display())

    @admin.display(description=_("Equivalência entre fontes"), empty_value="—")
    def equivalence(self, obj):
        if obj.reason == "cross_source_duplicate":
            return _("Suprimida após envio equivalente")
        if obj.duplicate_of_id:
            return _("Observada, sem supressão por equivalência")
        return None

    @admin.display(description=_("Referência à entrega confirmada na mesma conta"), empty_value="—")
    def duplicate_reference(self, obj):
        return obj.duplicate_of_id


@admin.register(CollectedPublication)
class CollectedPublicationAdmin(OperationalReadOnlyAdmin):
    list_display = ("message_id", "published_at", "price_display", "match_outcome")
    fields = list_display
    readonly_fields = (*fields, "source")
    search_fields = ("=message_id",)
    list_filter = ("published_at", "match_outcome")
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
