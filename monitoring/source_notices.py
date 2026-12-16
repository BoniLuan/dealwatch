"""Coalesce request notices off the offer delivery path."""

import asyncio
import logging
from datetime import timedelta
from urllib.parse import urljoin

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import SourceProposal, TelegramLink, WorkerState
from .notifications import TelegramMessage, _application_url
from .source_requests import PENDING, prune_requests

logger = logging.getLogger(__name__)
NOTICE_INTERVAL = timedelta(minutes=15)
MAX_RECIPIENTS = 5


@transaction.atomic
def claim_notice(now):
    if WorkerState.objects.filter(pk=1, source_notice_at__gt=now - NOTICE_INTERVAL).exists():
        return []
    queue = SourceProposal.objects.filter(status=PENDING, notice_pending=True)
    if not queue.exists():
        return []
    recipients = list(TelegramLink.objects.filter(
        user__is_active=True, user__is_staff=True, user__is_superuser=True,
        chat_id__isnull=False, linked_at__isnull=False,
    ).order_by("pk").values_list("pk", "linked_at")[:MAX_RECIPIENTS])
    if recipients:
        queue.update(notice_pending=False)
        WorkerState.objects.filter(pk=1).update(source_notice_at=now)
    return recipients


def notice_destination(pk, linked_at):
    return TelegramLink.objects.filter(
        pk=pk, linked_at=linked_at, user__is_active=True, user__is_staff=True, user__is_superuser=True,
    ).values_list("chat_id", flat=True).first()


async def send_source_notice(bot, db):
    recipients = await db(claim_notice, timezone.now())
    if not recipients:
        return
    base = _application_url(settings.DEALWATCH_PUBLIC_URL)
    path = reverse("admin:monitoring_sourceproposal_changelist")
    message = TelegramMessage(
        "Há novas solicitações de fontes no DealWatch.",
        (("Abrir solicitações", urljoin(base, path)),) if base else (),
    )
    for pk, linked_at in recipients:
        chat_id = await db(notice_destination, pk, linked_at)
        if chat_id is None:
            continue
        try:
            result = await asyncio.to_thread(bot.send, chat_id, message)
            if result.retry_after:
                break
            await asyncio.sleep(1)
        except Exception:
            logger.warning("Could not send source request notice")


async def source_notices(bot, db):
    while True:
        await db(prune_requests, timezone.now())
        await send_source_notice(bot, db)
        await asyncio.sleep(60)
