"""Handle self-service Telegram replies and portal checks outside the offer queue."""

import asyncio
import logging
from collections import deque
from datetime import timedelta
from urllib.parse import urljoin

from django.conf import settings
from django.db import transaction
from django.db.models import Exists
from django.urls import reverse
from django.utils import timezone

from .models import Delivery, TelegramConnectionCheck, TelegramLink, UsedLinkCode
from .notifications import TelegramMessage, _application_url

logger = logging.getLogger(__name__)
COMMANDS = (
    ("start", "Começar ou conferir a vinculação"),
    ("status", "Consultar o estado do vínculo"),
    ("teste", "Testar a comunicação com o bot"),
    ("ajuda", "Ver instruções e o guia de uso"),
)
REPLIES = {
    "linked": ("Vinculação concluída", "Seu chat foi vinculado. Você já pode consultar o estado no portal."),
    "already_linked": ("Chat vinculado", "Este chat já está vinculado. Para trocar de conta, desvincule-o no portal primeiro."),
    "unlinked": ("Chat ainda não vinculado", "No portal, abra Telegram e gere um link de vinculação."),
    "invalid": ("Link inválido", "Gere um novo link na página Telegram do portal e abra-o neste chat."),
    "expired": ("Link expirado", "O link passou da validade. Gere um novo no portal."),
    "used": ("Link já utilizado", "Cada link funciona uma única vez. Confira o vínculo no portal ou gere outro link."),
    "test": ("Comunicação com o bot confirmada", "Seu chat está vinculado. Esta é uma mensagem de teste, sem dados de ofertas."),
    "test_unlinked": ("Comunicação com o bot confirmada", "Este chat ainda não está vinculado. Gere um link na página Telegram do portal."),
    "help": ("Como usar o bot", "Use /start para começar, /status para consultar o vínculo e /teste para conferir a comunicação. O guia explica os primeiros passos."),
    "portal_check": ("Teste de conexão", "Esta mensagem foi solicitada no portal DealWatch. Ela confirma o envio do teste para este chat."),
}
CHECK_COOLDOWN = timedelta(minutes=1)
CHECK_LIFETIME = timedelta(minutes=2)
CHECK_RETENTION = timedelta(days=1)
CHECK_POLL_SECONDS = 2
State = TelegramConnectionCheck.State


def control_message(kind):
    title, message = REPLIES[kind]
    links = (
        ("Abrir configurações do Telegram", reverse("monitoring:telegram")),
        ("Guia de uso", reverse("guide")),
    )
    base = _application_url(settings.DEALWATCH_PUBLIC_URL)
    buttons = tuple((label, urljoin(base, path)) for label, path in links) if base else ()
    return TelegramMessage(f"<b>🏷️ DealWatch | {title}</b>\n\n{message}", buttons)


class CommandLimiter:
    """Bound work for untrusted chats with a short per-chat and global window."""

    def __init__(self):
        self.recent = deque()
        self.chat_after = {}

    def batch(self, now):
        while self.recent and self.recent[0] <= now - 10:
            self.recent.popleft()
        self.chat_after = {key: expiry for key, expiry in self.chat_after.items() if expiry > now}
        decisions = {}

        def admit(update_id, chat_id, name, has_argument):
            if update_id in decisions:
                return decisions[update_id]
            group = "link" if name == "start" and has_argument else "test" if name == "teste" else "info"
            key = (chat_id, group)
            accepted = key not in self.chat_after and len(self.recent) < 8
            if accepted:
                self.recent.append(now)
                self.chat_after[key] = now + (60 if group == "test" else 3)
            decisions[update_id] = accepted
            return accepted

        return admit


@transaction.atomic
def request_check(user, now):
    link_id = TelegramLink.objects.filter(
        user=user, user__is_active=True, chat_id__isnull=False,
    ).values_list("pk", flat=True).first()
    if link_id is None:
        return "unlinked"
    current = TelegramConnectionCheck.objects.filter(pk=user.pk).first()
    if current and (
        current.requested_at > now - CHECK_COOLDOWN
        or (current.link_id == link_id and current.state == State.SENDING)
        or (current.link_id == link_id and current.state == State.PENDING
            and current.requested_at > now - CHECK_LIFETIME)
    ):
        return "limited"
    TelegramConnectionCheck.objects.update_or_create(
        pk=user.pk, defaults={"link_id": link_id, "requested_at": now, "state": State.PENDING},
    )
    return "queued"


def check_state(user, link_id, now):
    check = TelegramConnectionCheck.objects.filter(pk=user.pk, link_id=link_id).first() if link_id else None
    if check is None:
        return None
    if check.requested_at <= now - CHECK_LIFETIME:
        if check.state == State.PENDING:
            return State.EXPIRED
        if check.state == State.SENDING:
            return State.UNCERTAIN
    return check.state


def _claim_check(now):
    check = TelegramConnectionCheck.objects.filter(
        state=State.PENDING, requested_at__gt=now - CHECK_LIFETIME,
    ).order_by("requested_at", "pk").first()
    if check and TelegramConnectionCheck.objects.filter(
        pk=check.pk, state=State.PENDING, requested_at=check.requested_at,
    ).update(state=State.SENDING):
        return check


def _check_destination(check):
    claim = TelegramConnectionCheck.objects.filter(pk=check.pk, state=State.SENDING, requested_at=check.requested_at)
    return TelegramLink.objects.filter(
        Exists(claim),
        pk=check.link_id, user_id=check.pk, user__is_active=True, chat_id__isnull=False,
    ).values_list("chat_id", flat=True).first()


def _finish_check(check, result):
    state = State.FAILED
    if result is not None:
        if result.status == Delivery.Status.SENT:
            state = State.SENT
        elif result.status == Delivery.Status.UNCERTAIN:
            state = State.UNCERTAIN
        elif result.error_code == 403:
            state = State.BLOCKED
    TelegramConnectionCheck.objects.filter(
        pk=check.pk, state=State.SENDING, requested_at=check.requested_at,
    ).update(state=state)


async def send_check(bot, db):
    check = await db(_claim_check, timezone.now())
    if check is None:
        return 0
    chat_id = await db(_check_destination, check)
    result = await asyncio.to_thread(bot.send, chat_id, control_message("portal_check")) if chat_id else None
    await db(_finish_check, check, result)
    return result.retry_after if result else 0


def recover_checks():
    TelegramConnectionCheck.objects.filter(state=State.SENDING).update(state=State.UNCERTAIN)


def _prune(now):
    for queryset in (
        TelegramConnectionCheck.objects.filter(requested_at__lt=now - CHECK_RETENTION),
        UsedLinkCode.objects.filter(expires_at__lte=now),
    ):
        expired = list(queryset.values_list("pk", flat=True)[:100])
        if expired:
            queryset.filter(pk__in=expired).delete()


async def connection_checks(bot, db, stopping):
    loop = asyncio.get_running_loop()
    last_prune = loop.time() - 60
    while not stopping.is_set():
        if loop.time() - last_prune >= 60:
            await db(_prune, timezone.now())
            last_prune = loop.time()
        delay = await send_check(bot, db)
        try:
            await asyncio.wait_for(stopping.wait(), max(delay, CHECK_POLL_SECONDS))
        except TimeoutError:
            pass


async def configure_command_menu(bot):
    if await asyncio.to_thread(bot.sync_private_commands, COMMANDS) is True:
        logger.info("Bot private command menu verified")
    else:
        logger.warning("Could not verify the bot private command menu")
