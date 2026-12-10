import asyncio
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import CollectedPublication, Delivery, TelegramLink, WorkerState
from .worker import RECOVERY_WINDOW, RETENTION, OperatorError, format_notification

Status = Delivery.Status
SEND_SPACING = 1


@transaction.atomic
def start_worker(bot_id, now):
    state, _ = WorkerState.objects.get_or_create(pk=1, defaults={"bot_id": bot_id})
    if state.bot_id != bot_id:
        raise OperatorError("This database is bound to a different Telegram bot.")
    Delivery.objects.filter(status=Status.SENDING).update(
        status=Status.UNCERTAIN, reason="interrupted", updated_at=now,
    )


def maintain(now):
    ids = list(CollectedPublication.objects.filter(published_at__lt=now - RETENTION)
               .order_by("published_at").values_list("pk", flat=True)[:250])
    if ids:
        CollectedPublication.objects.filter(pk__in=ids).delete()
    TelegramLink.objects.filter(chat_id__isnull=True, expires_at__lte=now).update(
        code_digest=None, expires_at=None,
    )
    expired = list(Delivery.objects.filter(
        status=Status.PENDING, publication__published_at__lt=now - RECOVERY_WINDOW,
    ).values_list("pk", flat=True)[:250])
    Delivery.objects.filter(pk__in=expired, status=Status.PENDING).update(
        status=Status.SUPPRESSED, reason="expired", updated_at=now,
    )
    WorkerState.objects.filter(pk=1).update(heartbeat_at=now)


@transaction.atomic
def claim_next(now):
    state = WorkerState.objects.get(pk=1)
    if state.send_after and state.send_after > now:
        return None
    delivery = Delivery.objects.filter(status=Status.PENDING).select_related(
        "publication__source", "user",
    ).order_by("created_at", "pk").first()
    if delivery is None:
        return None
    publication = delivery.publication
    source = publication.source
    link = TelegramLink.objects.filter(
        user_id=delivery.user_id, pk=delivery.link_id_at_match,
        linked_at=delivery.linked_at_match, chat_id__isnull=False,
    ).first()
    matches = list(delivery.matches.select_related("alert").order_by("pk"))
    valid_names = [
        match.name for match in matches
        if match.alert and match.alert.owner_id == delivery.user_id and match.alert.is_active
        and match.alert.updated_at == match.alert_updated_at
    ]
    if publication.published_at < now - RECOVERY_WINDOW:
        reason = "expired"
    elif not source.is_active or not source.is_authorized:
        reason = "source_disabled"
    elif not delivery.user.is_active or link is None:
        reason = "recipient_changed"
    elif not valid_names:
        reason = "alerts_changed"
    else:
        delivery.status = Status.SENDING
        delivery.save(update_fields=["status", "updated_at"])
        names = ", ".join(" ".join(name.split()) for name in valid_names)
        if len(names) > 600:
            names = names[:597] + "…"
        return delivery.pk, link.chat_id, format_notification(
            source.name, publication, publication.original_url, names=names
        )
    delivery.status = Status.SUPPRESSED
    delivery.reason = reason
    delivery.save(update_fields=["status", "reason", "updated_at"])
    return None


@transaction.atomic
def finish_delivery(pk, result, now):
    status, reason = result.status, ""
    delay = 0
    if result.not_sent:
        status, reason, delay = Status.PENDING, "before_send", 15
    elif result.retry_after:
        status, reason, delay = Status.PENDING, "rate_limit", result.retry_after
    elif status == Status.FAILED:
        reason = "rejected"
    elif status == Status.UNCERTAIN:
        reason = "unknown"
    Delivery.objects.filter(pk=pk, status=Status.SENDING).update(
        status=status, reason=reason, bot_message_id=result.message_id,
        error_code=result.error_code, updated_at=now,
    )
    if status != Status.SENT:
        fields = {"last_failure": f"Bot send: {reason}", "last_failure_at": now}
        if delay:
            fields["send_after"] = now + timedelta(seconds=delay)
        WorkerState.objects.filter(pk=1).update(**fields)


async def send_forever(bot, db, stopping):
    while not stopping.is_set():
        claimed = await db(claim_next, timezone.now())
        if claimed:
            pk, chat_id, message = claimed
            result = await asyncio.to_thread(bot.send, chat_id, message)
            await db(finish_delivery, pk, result, timezone.now())
        try:
            await asyncio.wait_for(stopping.wait(), timeout=SEND_SPACING if claimed else 2)
        except TimeoutError:
            pass
