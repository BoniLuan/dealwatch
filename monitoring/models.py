from django.db import models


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
