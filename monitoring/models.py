from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from .filters import format_brl
from .price_display import price_groups


class ChannelProgress(models.Model):
    channel_id = models.BigIntegerField(primary_key=True)
    destination_chat_id = models.PositiveBigIntegerField()
    last_message_id = models.PositiveBigIntegerField(default=0)
    last_synced_at = models.DateTimeField(null=True)
    send_after = models.DateTimeField(null=True)


class Publication(models.Model):
    class Status(models.TextChoices):
        IGNORED = "ignored"
        PENDING = "pending"
        SENDING = "sending"
        SENT = "sent"
        FAILED = "failed"
        UNCERTAIN = "uncertain"
        SUPPRESSED = "suppressed"

    channel = models.ForeignKey(ChannelProgress, on_delete=models.CASCADE)
    message_id = models.PositiveBigIntegerField()
    published_at = models.DateTimeField(db_index=True)
    matched = models.BooleanField(default=False)
    link_allowed = models.BooleanField(default=False)
    price_cents = models.PositiveBigIntegerField(null=True)
    status = models.CharField(max_length=10, choices=Status)
    bot_message_id = models.PositiveBigIntegerField(null=True)
    error_code = models.PositiveSmallIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "message_id"], name="unique_channel_message"
            )
        ]
        indexes = [models.Index(fields=["channel", "status", "message_id"])]


class TelegramSource(models.Model):
    name = models.CharField(_("Nome"), max_length=120)
    identifier = models.CharField(
        _("Identificador do canal"),
        max_length=40,
        unique=True,
        validators=[
            RegexValidator(
                r"\A(?:@[A-Za-z][A-Za-z0-9_]{3,31}|-100[0-9]{1,16})\Z",
                _("Informe um @username ou o ID numérico do canal no formato -100…"),
            )
        ],
        help_text=_("Use o identificador de um canal autorizado. A coleta exige confirmação separada."),
    )
    is_active = models.BooleanField(_("Ativa"), default=True)
    is_authorized = models.BooleanField(_("Coleta autorizada"), default=False)
    allow_public_links = models.BooleanField(_("Permite links públicos"), default=False)
    allow_commercial_links = models.BooleanField(_("Autoriza compartilhar links de ofertas"), null=True, blank=True)
    media_storage = models.BooleanField(_("Permitir aquisição e armazenamento de fotos"), default=False, db_default=False)
    media_history = models.BooleanField(_("Exibir fotos no histórico"), default=False, db_default=False)
    media_telegram = models.BooleanField(_("Enviar fotos pelo bot"), default=False, db_default=False)
    media_revision = models.PositiveIntegerField(default=0, db_default=0, editable=False)
    media_unprotected = models.BooleanField(null=True, editable=False)
    peer_id = models.BigIntegerField(unique=True, null=True, editable=False)
    cursor = models.PositiveBigIntegerField(null=True, editable=False)
    covered_until = models.DateTimeField(null=True, editable=False)
    last_attempt_at = models.DateTimeField(null=True, editable=False)
    last_success_at = models.DateTimeField(null=True, editable=False)
    last_failure_at = models.DateTimeField(null=True, editable=False)
    last_failure = models.CharField(max_length=64, blank=True, editable=False)
    retry_at = models.DateTimeField(null=True, editable=False)
    last_gap_at = models.DateTimeField(null=True, editable=False)
    public_username = models.CharField(max_length=32, blank=True, editable=False)
    public_audience = models.BooleanField(null=True, editable=False)
    allowed_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="+", verbose_name=_("Contas autorizadas"),
        help_text=_("Autoriza contas específicas, inclusive em canais privados ou protegidos."),
    )
    validation_requested_at = models.DateTimeField(null=True, editable=False)
    validated_at = models.DateTimeField(null=True, editable=False)
    validation_result = models.CharField(max_length=24, blank=True, null=True, editable=False)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("fonte do Telegram")
        verbose_name_plural = _("fontes do Telegram")

    @property
    def can_store_media(self):
        return self.is_active and self.is_authorized and self.media_storage

    def clean(self):
        super().clean()
        if not self.media_storage and (self.media_history or self.media_telegram):
            raise ValidationError(_("Autorize o armazenamento antes de permitir a exibição ou o envio de fotos."))
        if self.identifier:
            self.identifier = self.identifier.lower()

    def __str__(self):
        return self.name


class SourcePreference(models.Model):
    source = models.ForeignKey(TelegramSource, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=True)
    disabled_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source", "user"], name="unique_source_preference")]


class SourceProposal(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pendente")
        APPROVED = "approved", _("Aprovada")
        REJECTED = "rejected", _("Rejeitada")

    identifier = models.CharField(_("Canal"), max_length=33)
    status = models.CharField(_("Estado"), max_length=8, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(_("Recebida em"), auto_now_add=True)
    decided_at = models.DateTimeField(_("Avaliada em"), null=True, db_index=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name=_("Responsável"),
    )
    reason = models.CharField(_("Motivo"), max_length=240, blank=True)
    validation_requested_at = models.DateTimeField(null=True)
    validated_at = models.DateTimeField(null=True)
    validated_peer_id = models.BigIntegerField(null=True)
    validation_result = models.CharField(max_length=24, blank=True)
    notice_pending = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("solicitação de fonte")
        verbose_name_plural = _("solicitações de fontes")
        constraints = [models.UniqueConstraint(
            fields=["identifier"], condition=models.Q(status="pending"), name="unique_pending_source_proposal",
        )]

    def __str__(self):
        return self.identifier


class SourceRequest(models.Model):
    proposal = models.ForeignKey(SourceProposal, on_delete=models.CASCADE, related_name="requests")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["proposal", "user"], name="unique_source_requester")]
        indexes = [models.Index(fields=["user", "created_at"])]


class TelegramLink(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    chat_id = models.PositiveBigIntegerField(unique=True, null=True)
    linked_at = models.DateTimeField(null=True)
    code_digest = models.CharField(max_length=64, unique=True, null=True)
    expires_at = models.DateTimeField(null=True)


class UsedLinkCode(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)


class TelegramConnectionCheck(models.Model):
    class State(models.TextChoices):
        PENDING = "pending"
        SENDING = "sending"
        SENT = "sent"
        BLOCKED = "blocked"
        FAILED = "failed"
        UNCERTAIN = "uncertain"
        EXPIRED = "expired"

    # A short-lived request follows the exact link, never the account's next chat.
    # No foreign key is needed for this disposable record or for code-only rollback.
    user_id = models.PositiveBigIntegerField(primary_key=True, serialize=False)
    link_id = models.PositiveBigIntegerField()
    requested_at = models.DateTimeField()
    state = models.CharField(max_length=10, choices=State)

    class Meta:
        indexes = [models.Index(fields=["state", "requested_at"])]


class CollectedPublication(models.Model):
    class MatchOutcome(models.TextChoices):
        NO_MATCH = "no_match", _("Sem correspondência")
        NO_RECIPIENT = "no_recipient", _("Correspondência sem entrega elegível")
        DELIVERY = "delivery", _("Com registro de entrega")

    source = models.ForeignKey(TelegramSource, on_delete=models.PROTECT)
    peer_id = models.BigIntegerField()
    message_id = models.PositiveBigIntegerField()
    published_at = models.DateTimeField(db_index=True)
    price_cents = models.PositiveBigIntegerField(null=True)
    public_username = models.CharField(max_length=32, blank=True)
    match_outcome = models.CharField(max_length=12, choices=MatchOutcome, null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["peer_id", "message_id"], name="unique_collected_message")
        ]

    @property
    def price_display(self):
        return format_brl(self.price_cents)

    @property
    def original_url(self):
        if (
            self.public_username
            and self.source.is_authorized
            and self.source.allow_public_links
            and self.source.public_username == self.public_username
        ):
            return f"https://t.me/{self.public_username}/{self.message_id}"
        return ""


class PublicationPhoto(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued"
        FETCHING = "fetching"
        READY = "ready"
        FAILED = "failed"
        REVOKED = "revoked"

    publication = models.OneToOneField(CollectedPublication, on_delete=models.CASCADE, related_name="photo")
    source_revision = models.PositiveIntegerField()
    state = models.CharField(max_length=10, choices=State, default=State.QUEUED)
    key = models.CharField(max_length=32, unique=True)
    byte_size = models.PositiveIntegerField(null=True)
    width = models.PositiveSmallIntegerField(null=True)
    height = models.PositiveSmallIntegerField(null=True)
    digest = models.CharField(max_length=64, blank=True)
    reason = models.CharField(max_length=24, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    queued_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["state", "queued_at", "id"])]

    def allowed(self, source, permission):
        return (
            source.can_store_media and source.media_unprotected is True
            and self.source_revision == source.media_revision and getattr(source, permission)
        )


class Delivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pendente")
        SENDING = "sending", _("Em envio")
        SENT = "sent", _("Enviada")
        FAILED = "failed", _("Falha")
        UNCERTAIN = "uncertain", _("Entrega incerta")
        SUPPRESSED = "suppressed", _("Suprimida")

    publication = models.ForeignKey(CollectedPublication, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    link_id_at_match = models.PositiveBigIntegerField()
    linked_at_match = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    hidden_at = models.DateTimeField(null=True, blank=True, editable=False)
    bot_message_id = models.PositiveBigIntegerField(null=True)
    error_code = models.PositiveSmallIntegerField(null=True)
    reason = models.CharField(max_length=32, blank=True)
    offer_signature = models.CharField(max_length=64, null=True, editable=False)
    duplicate_of_id = models.PositiveBigIntegerField(null=True, editable=False)

    TERMINAL = (Status.SENT, Status.FAILED, Status.SUPPRESSED, Status.UNCERTAIN)

    @property
    def price_groups(self):
        return price_groups(self.matches.all(), self.publication.price_cents, publication=self.publication)

    @property
    def has_history_photo(self):
        photo = getattr(self.publication, "photo", None)
        return (
            photo is not None and photo.state == PublicationPhoto.State.READY
            and photo.allowed(self.publication.source, "media_history")
            and self.status != self.Status.SUPPRESSED
        )

    @property
    def can_hide(self):
        return self.status in self.TERMINAL

    @property
    def suppression_reason(self):
        return {
            "expired": _("A publicação saiu da janela de envio."),
            "source_disabled": _("A coleta da fonte foi desativada."),
            "source_muted": _("Você desabilitou esta fonte antes do envio."),
            "source_access": _("Sua conta perdeu o acesso à fonte antes do envio."),
            "recipient_changed": _("A conta ou a vinculação mudou antes do envio."),
            "alerts_changed": _("Os alertas mudaram antes do envio."),
            "cross_source_duplicate": _("Uma oferta equivalente já foi enviada por outra fonte."),
        }.get(self.reason, "")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["publication", "user"], name="unique_publication_recipient")
        ]
        indexes = [models.Index(fields=["status", "created_at", "id"]), models.Index(
            fields=["user", "offer_signature", "status", "updated_at"], name="monitoring_offer_lookup",
        )]


class AlertMatch(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="matches")
    alert = models.ForeignKey("alerts.Alert", null=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=120)
    alert_updated_at = models.DateTimeField()
    price_decision = models.JSONField(null=True, blank=True, editable=False)
    offer_details = models.JSONField(null=True, blank=True, editable=False)
    history_product = models.CharField(max_length=64, null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["delivery", "alert"], name="unique_delivery_alert_match")
        ]


class WorkerState(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    bot_id = models.PositiveBigIntegerField(null=True)
    replayed_publications = models.PositiveBigIntegerField(null=True, editable=False)
    bot_offset = models.PositiveBigIntegerField(default=0)
    last_bot_update_at = models.DateTimeField(null=True)
    heartbeat_at = models.DateTimeField(null=True)
    last_failure_at = models.DateTimeField(null=True)
    last_failure = models.CharField(max_length=64, blank=True)
    collection_after = models.DateTimeField(null=True)
    send_after = models.DateTimeField(null=True)
    source_notice_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        verbose_name = _("estado do worker")
        verbose_name_plural = _("saúde do worker")
