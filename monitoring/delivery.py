import asyncio
from dataclasses import replace
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from .deduplication import duplicate_mode, earlier_delivery
from .media_jobs import ACQUISITION_TIMEOUT, OUTSTANDING
from .models import CollectedPublication, Delivery, PublicationPhoto, TelegramLink, WorkerState
from .notifications import format_notification
from .private_media import MediaError, read_photo
from .source_access import source_delivery_block
from .worker import RECOVERY_WINDOW, RETENTION, OperatorError

Status = Delivery.Status
SEND_SPACING = 1
MEDIA_WAIT = timedelta(seconds=ACQUISITION_TIMEOUT)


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


def _send_context(delivery, now):
    if delivery.publication.published_at < now - RECOVERY_WINDOW:
        return "expired", None, ()
    source = delivery.publication.source
    if not source.is_active or not source.is_authorized:
        return "source_disabled", None, ()
    if reason := source_delivery_block(delivery, source):
        return reason, None, ()
    link = TelegramLink.objects.filter(
        user_id=delivery.user_id, pk=delivery.link_id_at_match,
        linked_at=delivery.linked_at_match, chat_id__isnull=False,
    ).first()
    if not delivery.user.is_active or link is None:
        return "recipient_changed", None, ()
    matches = [
        match for match in delivery.matches.select_related("alert").order_by("pk")
        if match.alert and match.alert.owner_id == delivery.user_id and match.alert.is_active
        and match.alert.updated_at == match.alert_updated_at
    ]
    return ("", link.chat_id, matches) if matches else ("alerts_changed", None, ())


def _notification(delivery, matches):
    publication = delivery.publication
    return format_notification(
        publication.source.name, publication, publication.original_url, matches=matches,
    )


def _photo_for_delivery(delivery):
    photo = getattr(delivery.publication, "photo", None)
    if (
        photo and photo.state == PublicationPhoto.State.READY
        and photo.updated_at <= photo.queued_at + MEDIA_WAIT
        and photo.allowed(delivery.publication.source, "media_telegram")
    ):
        return photo
    return None


def _pending_for_send(now, wait_for_media):
    pending = Delivery.objects.filter(status=Status.PENDING)
    if wait_for_media:
        pending = pending.exclude(
            Q(publication__photo__state__in=OUTSTANDING, publication__photo__queued_at__gt=now - MEDIA_WAIT,
              publication__photo__source_revision=F("publication__source__media_revision"),
              publication__source__is_active=True, publication__source__is_authorized=True,
              publication__source__media_storage=True, publication__source__media_telegram=True,
              publication__source__media_unprotected=True),
        )
    return pending


def _send_due(now):
    return not WorkerState.objects.filter(pk=1, send_after__gt=now).exists() and _pending_for_send(now, True).exists()


@transaction.atomic
def claim_next(now, *, wait_for_media=False):
    state = WorkerState.objects.get(pk=1)
    if state.send_after and state.send_after > now:
        return None
    pending = _pending_for_send(now, wait_for_media).select_related("publication__source", "user")
    if wait_for_media:
        pending = pending.select_related("publication__photo")
    delivery = pending.order_by("created_at", "pk").first()
    if delivery is None:
        return None
    reason, chat_id, matches = _send_context(delivery, now)
    mode = duplicate_mode()
    if not reason and mode != "off" and delivery.offer_signature:
        if previous := earlier_delivery(delivery, now):
            delivery.duplicate_of_id = previous
            if mode == "suppress":
                reason = "cross_source_duplicate"
    if not reason:
        delivery.status = Status.SENDING
        delivery.save(update_fields=["status", "duplicate_of_id", "updated_at"])
        message = _notification(delivery, matches)
        if wait_for_media and _photo_for_delivery(delivery):
            # A provisional marker. Content and permissions are refreshed before upload.
            message = replace(message, caption="")
        return delivery.pk, chat_id, message
    delivery.status = Status.SUPPRESSED
    delivery.reason = reason
    delivery.save(update_fields=["status", "reason", "duplicate_of_id", "updated_at"])
    return None


def _refresh_send(pk, chat_id, *, expected_photo=None):
    delivery = Delivery.objects.filter(pk=pk, status=Status.SENDING).select_related(
        "publication__source", "publication__photo", "user",
    ).first()
    if delivery is None:
        return None, None
    reason, current_chat, matches = _send_context(delivery, timezone.now())
    if reason or current_chat != chat_id:
        Delivery.objects.filter(pk=pk, status=Status.SENDING).update(
            status=Status.SUPPRESSED, reason=reason or "recipient_changed", updated_at=timezone.now(),
        )
        return None, None
    message = _notification(delivery, matches)
    photo = _photo_for_delivery(delivery)
    if expected_photo and photo and (photo.key, photo.digest) == expected_photo:
        publication = delivery.publication
        caption = format_notification(
            publication.source.name, publication, publication.original_url, matches=matches, caption=True,
        )
        message = replace(message, caption=caption.text)
    return message, photo


async def send_claimed(bot, db, claimed):
    pk, chat_id, message = claimed
    if message.caption is None:
        message, _ = await db(_refresh_send, pk, chat_id)
        if message is None:
            return None
        return await asyncio.to_thread(bot.send, chat_id, message)
    message, photo = await db(_refresh_send, pk, chat_id)
    if message is None:
        return None
    if photo is not None:
        try:
            content = await asyncio.to_thread(read_photo, photo.key, byte_size=photo.byte_size, digest=photo.digest)
        except (OSError, MediaError):
            content = None
        message, _ = await db(_refresh_send, pk, chat_id, expected_photo=(photo.key, photo.digest) if content else None)
        if message is None:
            return None
        if message.caption is not None:
            result = await asyncio.to_thread(bot.send_photo, chat_id, message, content)
            if not result.media_rejected:
                return result
            # Only a verified media-specific rejection permits this one alternate request.
            message, _ = await db(_refresh_send, pk, chat_id)
            if message is None:
                return None
    return await asyncio.to_thread(bot.send, chat_id, message)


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
        now = timezone.now()
        # Avoid an immediate write transaction when no delivery can be claimed.
        claimed = await db(claim_next, now, wait_for_media=True) if await db(_send_due, now) else None
        if claimed:
            result = await send_claimed(bot, db, claimed)
            if result is not None:
                await db(finish_delivery, claimed[0], result, timezone.now())
        try:
            await asyncio.wait_for(stopping.wait(), timeout=SEND_SPACING if claimed else 0.5)
        except TimeoutError:
            pass
