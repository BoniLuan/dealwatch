"""A small durable queue scoped to already-persisted, eligible publications."""
import asyncio
from datetime import timedelta
import logging
from secrets import token_hex

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from telethon import errors, utils
from telethon.tl.types import Channel, MessageMediaPhoto, Photo, PhotoCachedSize, PhotoSize, PhotoSizeProgressive

from .models import AlertMatch, Delivery, PublicationPhoto, TelegramLink, TelegramSource
from .policy import RECOVERY_WINDOW, RETENTION
from .private_media import (
    BoundedBuffer, MAX_EDGE, MAX_INPUT, MAX_PIXELS, MediaError, delete_photo,
    optimize_photo, recover_photo, storage_available, sweep_files, write_photo,
)

logger = logging.getLogger(__name__)
ACQUISITION_TIMEOUT = 5
MAX_QUEUE = 16
State = PublicationPhoto.State
OUTSTANDING = (State.QUEUED, State.FETCHING)


def _thumbnail(message):
    if (
        getattr(message, "noforwards", None) is not False
        or not hasattr(message, "grouped_id") or message.grouped_id is not None
        or not isinstance(getattr(message, "media", None), MessageMediaPhoto)
        or not isinstance(message.media.photo, Photo)
        or message.media.photo.video_sizes
        or message.media.ttl_seconds is not None
        or message.media.spoiler is True
    ):
        return None

    candidates = []
    for size in message.media.photo.sizes:
        if isinstance(size, PhotoSize):
            size_bytes = size.size
        elif isinstance(size, PhotoSizeProgressive):
            size_bytes = max(size.sizes, default=0)
        elif isinstance(size, PhotoCachedSize):
            size_bytes = len(size.bytes)
        else:
            continue
        if 0 < size_bytes <= MAX_INPUT and size.w > 0 and size.h > 0 and size.w * size.h <= MAX_PIXELS:
            edge = max(size.w, size.h)
            candidates.append((edge < MAX_EDGE, abs(edge - MAX_EDGE), size_bytes, size))
    return min(candidates, key=lambda entry: entry[:3])[-1] if candidates else None


@transaction.atomic
@transaction.atomic
def observe_protection(source, flag, username=None):
    current = TelegramSource.objects.filter(pk=source.pk, peer_id=source.peer_id)
    fields = {"public_audience": bool(username), "public_username": username} if username is not None else {}
    if flag is True:
        current.exclude(media_unprotected=False).update(media_revision=F("media_revision") + 1, media_unprotected=False)
    else:
        fields["media_unprotected"] = True if flag is False else None
    if fields:
        current.update(**fields)


def enqueue(source, messages_by_publication, now):
    if not source.can_store_media or source.media_unprotected is not True:
        return
    available = MAX_QUEUE - PublicationPhoto.objects.filter(state__in=OUTSTANDING).count()
    jobs = []
    for publication_id, message in messages_by_publication.items():
        if len(jobs) >= available:
            break
        if _thumbnail(message) is not None:
            jobs.append(PublicationPhoto(
                publication_id=publication_id, source_revision=source.media_revision,
                queued_at=now, key=token_hex(16),
            ))
    PublicationPhoto.objects.bulk_create(jobs, ignore_conflicts=True)


def _eligible(now):
    active_match = AlertMatch.objects.filter(
        delivery_id=OuterRef("pk"), alert__is_active=True, alert__owner_id=OuterRef("user_id"),
        alert__updated_at=F("alert_updated_at"),
    )
    current_link = TelegramLink.objects.filter(
        pk=OuterRef("link_id_at_match"), user_id=OuterRef("user_id"),
        linked_at=OuterRef("linked_at_match"), chat_id__isnull=False,
    )
    recipients = Delivery.objects.filter(
        publication_id=OuterRef("publication_id"), hidden_at__isnull=True, user__is_active=True,
    ).filter(
        Q(status__in=(Delivery.Status.SENT, Delivery.Status.FAILED, Delivery.Status.UNCERTAIN))
        | (Q(status__in=(Delivery.Status.PENDING, Delivery.Status.SENDING)) & Exists(active_match) & Exists(current_link))
    )
    return PublicationPhoto.objects.filter(
        source_revision=F("publication__source__media_revision"),
        publication__source__is_active=True, publication__source__is_authorized=True,
        publication__source__media_storage=True, publication__source__media_unprotected=True,
        publication__published_at__gte=now - RECOVERY_WINDOW,
    ).filter(Exists(recipients))


def reserve(now):
    if not PublicationPhoto.objects.filter(state=State.QUEUED).exists():
        return None
    with transaction.atomic():
        if PublicationPhoto.objects.filter(state=State.FETCHING).exists():
            return None
        job = _eligible(now).filter(state=State.QUEUED).select_related(
            "publication__source",
        ).order_by("queued_at", "pk").first()
        if job is not None:
            PublicationPhoto.objects.filter(pk=job.pk, state=State.QUEUED).update(
                state=State.FETCHING, updated_at=now, attempts=F("attempts") + 1,
            )
        return job


def ready(job, photo, now):
    return _eligible(now).filter(pk=job.pk, state=State.FETCHING).update(
        state=State.READY, byte_size=len(photo.content), width=photo.width, height=photo.height,
        digest=photo.digest, updated_at=now, reason="",
    )


def fail(job, reason):
    PublicationPhoto.objects.filter(pk=job.pk, state=State.FETCHING).update(
        state=State.FAILED, reason=reason, updated_at=timezone.now(),
    )


def resume_interrupted(now):
    fetching = PublicationPhoto.objects.filter(state=State.FETCHING)
    fetching.filter(attempts__lt=2).update(state=State.QUEUED, updated_at=now)
    fetching.update(state=State.FAILED, reason="interrupted", updated_at=now)


def prune_media(now):
    stale = PublicationPhoto.objects.exclude(state=State.REVOKED).filter(
        Q(publication__source__is_active=False) | Q(publication__source__is_authorized=False)
        | Q(publication__source__media_storage=False)
        | ~Q(source_revision=F("publication__source__media_revision"))
        | Q(publication__published_at__lt=now - RETENTION)
    )
    PublicationPhoto.objects.filter(pk__in=list(stale.order_by("pk").values_list("pk", flat=True)[:250])).update(
        state=State.REVOKED, reason="revoked", updated_at=now,
    )
    PublicationPhoto.objects.filter(state__in=OUTSTANDING, publication__published_at__lt=now - RECOVERY_WINDOW).update(
        state=State.FAILED, reason="expired", updated_at=now,
    )
    referenced = PublicationPhoto.objects.filter(state__in=(*OUTSTANDING, State.READY))
    return set(referenced.values_list("key", flat=True))


async def _fetch(client, job, db, *, download):
    publication = job.publication
    source = publication.source
    entity = await client.get_entity(publication.peer_id)
    if (
        not isinstance(entity, Channel) or not entity.broadcast
        or utils.get_peer_id(entity) != publication.peer_id
    ):
        await db(observe_protection, source, None)
        raise MediaError("unverified")
    await db(observe_protection, source, entity.noforwards)
    if entity.noforwards is not False:
        raise MediaError("protected")
    message = await client.get_messages(entity, ids=publication.message_id)
    thumb = _thumbnail(message)
    if getattr(message, "id", None) != publication.message_id or thumb is None:
        raise MediaError("ineligible_photo")
    if not await db(_still_eligible, job.pk):
        raise MediaError("revoked")
    if download:
        if isinstance(thumb, PhotoCachedSize):
            # Telethon closes caller-provided files for embedded thumbnails.
            return thumb.bytes
        with BoundedBuffer() as file:
            # Telethon 1.46 accepts progressive sizes by type string, not as objects.
            await client.download_media(message, file=file, thumb=thumb.type)
            return file.getvalue()
    return None


def _still_eligible(pk):
    return _eligible(timezone.now()).filter(pk=pk, state=State.FETCHING).exists()


async def acquire_one(client, db):
    job = await db(reserve, timezone.now())
    if job is None:
        return False
    try:
        if not await asyncio.to_thread(storage_available):
            raise MediaError("storage")
        try:
            photo = await asyncio.to_thread(recover_photo, job.key)
        except FileNotFoundError:
            photo = None
        async with asyncio.timeout(ACQUISITION_TIMEOUT):
            raw = await _fetch(client, job, db, download=photo is None)
        if raw is not None:
            # Await the single decoder separately. Cancelling to_thread cannot stop native decoding.
            photo = await asyncio.to_thread(optimize_photo, raw)
        if not await db(_still_eligible, job.pk):
            raise MediaError("revoked")
        if raw is not None:
            await asyncio.to_thread(write_photo, job.key, photo)
        if not await db(ready, job, photo, timezone.now()):
            raise MediaError("revoked")
    except errors.FloodWaitError:
        await db(fail, job, "rate_limit")
        raise
    except (TimeoutError, errors.RPCError, OSError, MediaError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, MediaError) else (
            "timeout" if isinstance(exc, TimeoutError) else "storage" if isinstance(exc, OSError) else "unavailable"
        )
        await db(fail, job, reason)
        try:
            await asyncio.to_thread(delete_photo, job.key)
        except (MediaError, OSError):
            logger.warning("Private media cleanup deferred")
    return True


async def media_forever(client, db):
    await db(resume_interrupted, timezone.now())
    next_sweep = timezone.now()
    while True:
        now = timezone.now()
        if now >= next_sweep:
            references = await db(prune_media, now)
            try:
                if await asyncio.to_thread(storage_available):
                    await asyncio.to_thread(sweep_files, references)
            except (MediaError, OSError):
                logger.warning("Private media cleanup deferred")
            next_sweep = now + timedelta(minutes=1)
        if not client.is_connected():
            await asyncio.sleep(1)
            continue
        try:
            if not await acquire_one(client, db):
                await asyncio.sleep(0.5)
        except errors.FloodWaitError as error:
            await asyncio.sleep(error.seconds)
