"""Read-only Telegram validation in the collection worker."""

import asyncio

from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone
from telethon import errors, utils
from telethon.tl.types import Channel

from .models import SourceProposal, TelegramSource
from .source_requests import PENDING, normalize_channel


def queued_validation():
    proposal = SourceProposal.objects.filter(status=PENDING, validation_requested_at__isnull=False).order_by(
        "validation_requested_at", "pk",
    ).first()
    source = TelegramSource.objects.filter(validation_requested_at__isnull=False).order_by(
        "validation_requested_at", "pk",
    ).first()
    if proposal and (not source or proposal.validation_requested_at <= source.validation_requested_at):
        return proposal
    return source


@transaction.atomic
def save_validation(obj, peer, result):
    model = type(obj)
    pending = model.objects.filter(
        pk=obj.pk, identifier=obj.identifier, validation_requested_at=obj.validation_requested_at,
    )
    fields = {"validation_requested_at": None, "validation_result": result, "validated_at": timezone.now()}
    if isinstance(obj, TelegramSource):
        pending = pending.filter(peer_id=obj.peer_id)
        if peer is not None and TelegramSource.objects.filter(peer_id=peer).exclude(pk=obj.pk).exists():
            fields["validation_result"] = "duplicate"
        elif peer is not None:
            fields["peer_id"] = peer
    else:
        pending = pending.filter(status=PENDING)
        fields["validated_peer_id"] = peer
    pending.update(**fields)


async def validate_source(client, db, obj):
    identifier = obj.identifier
    proposal = isinstance(obj, SourceProposal)
    peer = None
    result = "inaccessible"
    try:
        lookup = normalize_channel(identifier) if proposal else (
            int(identifier) if identifier.startswith("-100") else normalize_channel(identifier)
        )
        entity = await asyncio.wait_for(client.get_entity(lookup), timeout=8)
        if not isinstance(entity, Channel) or not entity.broadcast:
            result = "not_channel"
        elif isinstance(lookup, str) and (entity.username or "").lower() != lookup[1:]:
            result = "canonical_mismatch"
        else:
            identity = utils.get_peer_id(entity)
            expected = None if proposal else obj.peer_id or (lookup if isinstance(lookup, int) else None)
            if expected is not None and expected != identity:
                result = "identity_changed"
            else:
                await asyncio.wait_for(client.get_messages(entity, limit=1), timeout=8)
                peer, result = identity, "ok"
    except (errors.FloodWaitError, errors.UnauthorizedError):
        raise
    except (ValidationError, ValueError, errors.RPCError, OSError, TimeoutError):
        pass
    await db(save_validation, obj, peer, result)
