import asyncio
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.utils import timezone
from telethon import errors, utils
from telethon.tl.types import Channel

from alerts.models import Alert

from .filters import extract_price
from .matching import OfferMatches, known_product
from .media_jobs import enqueue, observe_protection
from .price_history_evidence import history_identity
from .source_access import eligible_owners
from .source_review import queued_validation, validate_source
from .prices import Offer, PriceDecision
from .models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState
from .worker import POLL_SECONDS, RECOVERY_WINDOW, OperatorError

logger = logging.getLogger(__name__)
PAGE_SIZE = 100
SOURCE_RETRY = timedelta(seconds=60)


def source_failed(pk, error, now):
    fields = {"public_audience": False} if error == "ChannelPrivateError" else {}
    TelegramSource.objects.filter(pk=pk).update(
        last_failure_at=now, last_failure=error, retry_at=now + SOURCE_RETRY,
        public_username="", media_unprotected=None, **fields,
    )


def due_sources(now):
    return list(TelegramSource.objects.filter(is_active=True, is_authorized=True).filter(
        Q(retry_at__isnull=True) | Q(retry_at__lte=now)
    ).order_by("pk"))


def collection_allowed(source):
    return TelegramSource.objects.filter(
        pk=source.pk, is_active=True, is_authorized=True, identifier=source.identifier,
    ).update(last_attempt_at=timezone.now())


@transaction.atomic
def pin_peer(source, actual_peer):
    current = TelegramSource.objects.filter(
        pk=source.pk, is_active=True, is_authorized=True, identifier=source.identifier,
    ).first()
    if current is None:
        return None
    if current.peer_id is not None and current.peer_id != actual_peer:
        raise OperatorError("channel identity changed")
    if TelegramSource.objects.exclude(pk=source.pk).filter(peer_id=actual_peer).exists():
        raise OperatorError("channel already registered")
    if current.peer_id is None:
        TelegramSource.objects.filter(pk=current.pk).update(peer_id=actual_peer)
        current.peer_id = actual_peer
    return current


@dataclass(frozen=True, slots=True)
class PricedMatch:
    alert: Alert
    price: PriceDecision
    offer: Offer | None
    history_product: str | None = None


def prepare_page(messages, source=None, username=""):
    alerts = Alert.objects.filter(is_active=True, owner__is_active=True).order_by("pk")
    if source is not None:
        owners = eligible_owners(source, set(alerts.values_list("owner_id", flat=True)), username)
        alerts = alerts.filter(owner_id__in=owners)
    compiled = [(alert, alert.to_filter()) for alert in alerts]
    flexible = any(rule.is_flexible for _, rule in compiled)
    prepared = []
    for message in messages:
        text = getattr(message, "message", None) or ""
        offers = OfferMatches.prepare(text, flexible=flexible) if compiled else None
        history_product = None
        if offers and len(offers.offers) == 1 and getattr(message, "noforwards", None) is False:
            history_product = history_identity(offers.offers[0])
        price = extract_price(text) if text else None
        matches = defaultdict(list)
        for alert, rule in compiled:
            matched = offers.match_offer(rule)
            if matched is not None:
                offer, decision = matched
                product = known_product(offer, decision)
                matches[alert.owner_id].append(PricedMatch(alert, decision, product, history_product if product else None))
        prepared.append((message, price, matches))
    return prepared


@transaction.atomic
def persist_page(source, prepared, username, cursor, started, more, gap=False):
    current = TelegramSource.objects.filter(
        pk=source.pk, is_active=True, is_authorized=True, identifier=source.identifier,
        peer_id=source.peer_id, cursor=source.cursor,
    ).first()
    if current is None:
        return
    now = timezone.now()
    cutoff = now - RECOVERY_WINDOW
    existing = set(CollectedPublication.objects.filter(
        peer_id=source.peer_id, message_id__in=[message.id for message, _, _ in prepared],
    ).values_list("message_id", flat=True))
    records = []
    replayed = 0
    for message, price, matches in prepared:
        cursor = max(cursor, message.id)
        if message.date < cutoff:
            gap = True
        elif message.id in existing:
            replayed += 1
        else:
            existing.add(message.id)
            records.append((CollectedPublication(
                source=current, peer_id=source.peer_id, message_id=message.id,
                published_at=message.date, price_cents=price,
                public_username=username if not getattr(message, "noforwards", True) else "",
                match_outcome=(CollectedPublication.MatchOutcome.NO_RECIPIENT if matches
                               else CollectedPublication.MatchOutcome.NO_MATCH),
            ), matches, current.media_unprotected is True and getattr(message, "noforwards", None) is False))
    CollectedPublication.objects.bulk_create([item for item, _, _ in records])
    owners = {owner for _, matches, _ in records for owner in matches}
    owners = eligible_owners(current, owners, username)
    links = {
        link.user_id: link for link in TelegramLink.objects.filter(
            user_id__in=owners, user__is_active=True, chat_id__isnull=False, linked_at__isnull=False,
        )
    }
    alert_ids = {match.alert.pk for _, matches, _ in records for group in matches.values() for match in group}
    current_alerts = dict(Alert.objects.filter(pk__in=alert_ids, is_active=True)
                          .values_list("pk", "updated_at"))
    deliveries = []
    for publication, matches, can_derive in records:
        for owner, matched_alerts in matches.items():
            link = links.get(owner)
            matched_alerts = [
                match for match in matched_alerts if current_alerts.get(match.alert.pk) == match.alert.updated_at
            ]
            if link and matched_alerts:
                signatures = {match.offer.signature if match.offer else None for match in matched_alerts}
                signature = signatures.pop() if can_derive and len(signatures) == 1 else None
                deliveries.append((Delivery(
                    publication=publication, user_id=owner, link_id_at_match=link.pk,
                    linked_at_match=link.linked_at, offer_signature=signature,
                ), matched_alerts, can_derive))
    Delivery.objects.bulk_create([delivery for delivery, _, _ in deliveries])
    if deliveries:
        CollectedPublication.objects.filter(pk__in={delivery.publication_id for delivery, _, _ in deliveries}).update(
            match_outcome=CollectedPublication.MatchOutcome.DELIVERY,
        )
    AlertMatch.objects.bulk_create([
        AlertMatch(delivery=delivery, alert=match.alert, name=match.alert.name,
                   alert_updated_at=match.alert.updated_at, price_decision=match.price.snapshot(),
                   history_product=match.history_product if can_derive else None,
                   offer_details=match.offer.quality.snapshot(current.allow_commercial_links is True)
                   if can_derive and match.offer else None)
        for delivery, matched_alerts, can_derive in deliveries for match in matched_alerts
    ])
    if deliveries and current.can_store_media and current.media_unprotected is True:
        messages = {message.id: message for message, _, _ in prepared}
        enqueue(current, {delivery.publication_id: messages[delivery.publication.message_id]
                          for delivery, _, _ in deliveries}, now)
    if replayed:
        WorkerState.objects.filter(pk=1).update(
            replayed_publications=Coalesce(F("replayed_publications"), 0) + replayed,
        )
    fields = {
        "cursor": cursor, "last_success_at": now, "retry_at": None, "public_username": username,
        "public_audience": bool(username),
    }
    if not more:
        fields["covered_until"] = started
    if gap and (current.last_gap_at is None or
                (current.covered_until and current.last_gap_at <= current.covered_until)):
        fields["last_gap_at"] = now
        logger.warning("Source %s has a collection gap outside the six-hour window", source.pk)
    TelegramSource.objects.filter(pk=current.pk).update(**fields)


async def read_page(client, channel, cursor):
    messages = [
        message async for message in client.iter_messages(
            channel, min_id=cursor, reverse=True, limit=PAGE_SIZE + 1
        )
    ]
    return messages[:PAGE_SIZE], len(messages) > PAGE_SIZE


async def collect_source(client, source, db):
    if not await db(collection_allowed, source):
        return
    identifier = int(source.identifier) if source.identifier.startswith("-100") else source.identifier
    try:
        entity = await client.get_entity(source.peer_id or identifier)
    except ValueError:
        if source.peer_id is None or isinstance(identifier, int):
            raise
        entity = await client.get_entity(identifier)
    if not isinstance(entity, Channel) or not entity.broadcast:
        raise OperatorError("requires a Telegram broadcast channel")
    source = await db(pin_peer, source, utils.get_peer_id(entity))
    if source is None:
        return
    username = entity.username or ""
    if entity.noforwards or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", username):
        username = ""
    await db(observe_protection, source, entity.noforwards, username)
    started = timezone.now()
    if source.cursor is None:
        latest = await client.get_messages(entity, limit=1)
        await db(persist_page, source, [], username, latest[0].id if latest else 0, started, False)
        logger.info("Established baseline for source %s", source.pk)
        return
    cutoff = started - RECOVERY_WINDOW
    cursor = source.cursor
    gap = source.covered_until is not None and source.covered_until < cutoff
    if gap:
        # Telethon prioritizes an ID offset over a date offset. Find the old boundary first.
        older = await client.get_messages(entity, limit=1, offset_date=cutoff)
        if older:
            cursor = max(cursor, older[0].id)
    messages, more = await read_page(client, entity, cursor)
    eligible = [message for message in messages if message.date >= cutoff]
    if messages:
        cursor = max(cursor, messages[-1].id)
    prepared = await db(prepare_page, eligible, source, username) if eligible else []
    await db(persist_page, source, prepared, username, cursor, started, more, gap or len(eligible) < len(messages))


def worker_failure(error, **fields):
    WorkerState.objects.filter(pk=1).update(
        last_failure=error, last_failure_at=timezone.now(), **fields,
    )


async def collect_cycle(client, db):
    now = timezone.now()
    state = await db(WorkerState.objects.get, pk=1)
    if state.collection_after and state.collection_after > now:
        return
    sources = await db(due_sources, now)
    validation = await db(queued_validation)
    if not sources and validation is None:
        return
    if not client.is_connected():
        await asyncio.wait_for(client.connect(), timeout=30)
        if not await asyncio.wait_for(client.is_user_authorized(), timeout=15):
            raise OperatorError("Telegram session is not authorized. Run telegram_poc login.")
    for source in sources:
        try:
            await asyncio.wait_for(collect_source(client, source, db), timeout=45)
        except errors.FloodWaitError as error:
            await db(source_failed, source.pk, "FloodWait", timezone.now())
            await db(worker_failure, "FloodWait", collection_after=timezone.now() + timedelta(seconds=error.seconds))
            return
        except errors.UnauthorizedError:
            raise OperatorError("Telegram authorization was lost.") from None
        except (ValueError, OperatorError, errors.RPCError, OSError) as error:
            reason = str(error) if isinstance(error, OperatorError) else type(error).__name__
            await db(source_failed, source.pk, reason, timezone.now())
            if not client.is_connected():
                raise ConnectionError("Telegram connection lost") from None
    if validation is not None:
        try:
            await validate_source(client, db, validation)
        except errors.FloodWaitError as error:
            await db(worker_failure, "Source validation: FloodWait", collection_after=timezone.now() + timedelta(seconds=error.seconds))
        except errors.UnauthorizedError:
            raise OperatorError("Telegram authorization was lost.") from None


async def collect_forever(client, db):
    delay = POLL_SECONDS
    while True:
        try:
            await collect_cycle(client, db)
        except errors.FloodWaitError as error:
            await db(worker_failure, "FloodWait", collection_after=timezone.now() + timedelta(seconds=error.seconds))
        except (OSError, errors.ServerError) as error:
            await db(worker_failure, type(error).__name__)
            await client.disconnect()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)
            continue
        else:
            delay = POLL_SECONDS
        await asyncio.sleep(POLL_SECONDS)
