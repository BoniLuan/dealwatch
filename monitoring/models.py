from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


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
        help_text=_("Cadastre somente canais autorizados. O cadastro não inicia a coleta."),
    )
    is_active = models.BooleanField(_("Ativa"), default=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = _("fonte do Telegram")
        verbose_name_plural = _("fontes do Telegram")

    def clean(self):
        if self.identifier:
            self.identifier = self.identifier.lower()

    def __str__(self):
        return self.name
