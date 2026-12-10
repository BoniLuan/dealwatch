import asyncio
import logging
from datetime import timedelta

from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone
from telethon import errors
from telethon.tl.types import Channel

from .filters import extract_price, format_brl
from .models import ChannelProgress, Publication

logger = logging.getLogger(__name__)
RECOVERY_WINDOW = timedelta(hours=6)
RETENTION = timedelta(days=90)
POLL_SECONDS = 15
SCAN_LIMIT = 500
SEND_LIMIT = 5
Status = Publication.Status


class OperatorError(RuntimeError):
    pass


async def fetch_batch(client, channel, last_message_id, cutoff):
    """Read the newest eligible messages, then return them oldest first."""
    messages = []
    async for message in client.iter_messages(channel, min_id=last_message_id, limit=SCAN_LIMIT + 1):
        if message.date < cutoff:
            break
        messages.append(message)
    truncated = len(messages) > SCAN_LIMIT
    if truncated:
        messages.pop()
    return list(reversed(messages)), truncated


@transaction.atomic
def record_batch(channel_id, messages, deal_filter, now):
    progress = ChannelProgress.objects.get(pk=channel_id)
    pending = Publication.objects.filter(channel=progress, status=Status.PENDING).count()
    candidates = []
    last_message_id = progress.last_message_id
    for message in messages:
        if message.id <= last_message_id or message.date < now - RECOVERY_WINDOW:
            continue
        last_message_id = message.id
        text = getattr(message, "message", None) or ""
        price = extract_price(text)
        matched = deal_filter.matches(text, price)
        status = Status.IGNORED
        if matched:
            status = Status.SUPPRESSED
            if pending < SEND_LIMIT:
                pending += 1
                status = Status.PENDING
        candidates.append(
            Publication(
                channel=progress,
                message_id=message.id,
                published_at=message.date,
                price_cents=price,
                matched=matched,
                link_allowed=not bool(getattr(message, 'noforwards', True)),
                status=status,
            )
        )

    Publication.objects.bulk_create(candidates)
    progress.last_message_id = last_message_id
    progress.last_synced_at = now
    progress.save(update_fields=["last_message_id", "last_synced_at"])
    return len(candidates), sum(row.status == Status.SUPPRESSED for row in candidates)


@transaction.atomic
def maintain_history(now):
    uncertain = Publication.objects.filter(status=Status.SENDING).update(status=Status.UNCERTAIN)
    if uncertain:
        logger.warning("Marked %d interrupted deliveries as uncertain", uncertain)
    Publication.objects.filter(published_at__lt=now - RETENTION).delete()


@transaction.atomic
def claim_delivery(channel_id, now):
    pending = Publication.objects.filter(channel_id=channel_id, status=Status.PENDING)
    pending.filter(published_at__lt=now - RECOVERY_WINDOW).update(status=Status.SUPPRESSED)
    progress = ChannelProgress.objects.get(pk=channel_id)
    if progress.send_after and progress.send_after > now:
        return None

    publication = pending.order_by("message_id").first()
    if publication:
        publication.status = Status.SENDING
        publication.save(update_fields=["status"])
    return publication


@transaction.atomic
def finalize_delivery(publication, result, now):
    publication.status = result.status
    publication.bot_message_id = result.message_id
    publication.error_code = result.error_code
    publication.save(update_fields=["status", "bot_message_id", "error_code"])
    if result.retry_after:
        ChannelProgress.objects.filter(pk=publication.channel_id).update(
            send_after=now + timedelta(seconds=result.retry_after)
        )


def format_notification(title, publication, original_url="", *, names=""):
    title = " ".join((title or "Telegram").split())[:150]
    lines = [f"DealWatch · Promoção divulgada por {title}",
             f"Publicação #{publication.message_id}"]
    if names:
        lines.append(f"Alertas: {names}")
    if publication.price_cents is not None:
        lines.append(f"Preço divulgado: R$ {format_brl(publication.price_cents)}")
    lines.append("Preço e disponibilidade não verificados pelo DealWatch.")
    if original_url:
        lines.append(original_url)
    return "\n".join(lines)

def notification_text(channel, publication, include_link):
    original_url = ""
    if include_link and publication.link_allowed and channel.username and not channel.noforwards:
        original_url = f"https://t.me/{channel.username}/{publication.message_id}"
    return format_notification(channel.title, publication, original_url)


async def deliver_pending(channel, bot, chat_id, include_link):
    for _ in range(SEND_LIMIT):
        publication = await sync_to_async(claim_delivery)(channel.id, timezone.now())
        if publication is None:
            return
        message = notification_text(channel, publication, include_link)
        result = await asyncio.to_thread(bot.send, chat_id, message)
        await sync_to_async(finalize_delivery)(publication, result, timezone.now())
        logger.info("Publication %d: delivery %s", publication.message_id, result.status)
        if result.retry_after:
            logger.warning("Bot rate limited; next attempt in %d seconds", result.retry_after)
            return
        await asyncio.sleep(1)


def initialize_source(channel_id, baseline_message_id, chat_id):
    progress, created = ChannelProgress.objects.get_or_create(
        channel_id=channel_id,
        defaults={
            "last_message_id": baseline_message_id,
            "destination_chat_id": chat_id,
            "last_synced_at": timezone.now(),
        },
    )
    if progress.destination_chat_id != chat_id:
        raise OperatorError("The configured test chat differs from this channel's recorded destination.")
    return progress, created


async def watch(client, source, deal_filter, bot, chat_id, include_link):
    await sync_to_async(maintain_history)(timezone.now())
    last_maintenance = timezone.now()
    backoff = POLL_SECONDS
    channel = None
    expected_channel_id = None
    while True:
        delay = POLL_SECONDS
        try:
            if not client.is_connected():
                await asyncio.wait_for(client.connect(), timeout=30)
            if channel is None:
                if not await asyncio.wait_for(client.is_user_authorized(), timeout=15):
                    raise OperatorError("Telegram session is not authorized. Run telegram_poc login.")
                entity = await asyncio.wait_for(client.get_entity(source), timeout=30)
                if not isinstance(entity, Channel) or not entity.broadcast:
                    raise OperatorError("Use an authorized broadcast channel for this proof of concept.")
                if expected_channel_id is not None and expected_channel_id != entity.id:
                    raise OperatorError("The configured Telegram username now resolves to a different channel.")
                channel = entity
                expected_channel_id = entity.id

            progress = await sync_to_async(ChannelProgress.objects.filter(pk=channel.id).first)()
            if progress is None:
                latest = await asyncio.wait_for(client.get_messages(channel, limit=1), timeout=30)
                progress, created = await sync_to_async(initialize_source)(
                    channel.id, latest[0].id if latest else 0, chat_id
                )
                if created:
                    logger.info("Baseline established. Publish a new test message now.")
            elif progress.destination_chat_id != chat_id:
                raise OperatorError("The configured test chat differs from this channel's recorded destination.")

            now = timezone.now()
            if progress.last_synced_at and progress.last_synced_at < now - RECOVERY_WINDOW:
                logger.warning("Channel was offline beyond the recovery window")
            messages, truncated = await asyncio.wait_for(
                fetch_batch(client, channel, progress.last_message_id, now - RECOVERY_WINDOW),
                timeout=60,
            )
            scanned, suppressed = await sync_to_async(record_batch)(
                channel.id, messages, deal_filter, timezone.now()
            )
            if truncated:
                logger.warning("History exceeded the %d-message limit; older messages skipped", SCAN_LIMIT)
            if scanned:
                logger.info("Recorded %d publications; %d matches suppressed by the send cap", scanned, suppressed)
            await deliver_pending(channel, bot, chat_id, include_link)
            if now - last_maintenance >= timedelta(days=1):
                await sync_to_async(maintain_history)(now)
                last_maintenance = now
            backoff = POLL_SECONDS
        except errors.FloodWaitError as error:
            delay = max(POLL_SECONDS, error.seconds)
            logger.warning("Telegram collection rate limited; waiting %d seconds", delay)
        except (errors.UnauthorizedError, errors.ForbiddenError, errors.ChannelPrivateError):
            raise OperatorError("Telegram denied access. Check the session and the authorized channel.") from None
        except (OSError, TimeoutError, errors.ServerError) as error:
            delay = backoff
            backoff = min(backoff * 2, 120)
            logger.warning("Telegram connection interrupted (%s); waiting %d seconds", type(error).__name__, delay)
            channel = None
            await client.disconnect()
        await asyncio.sleep(delay)
