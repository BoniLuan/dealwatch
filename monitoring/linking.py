import re
import secrets
from datetime import timedelta
from hashlib import sha256

from django.db import transaction
from django.utils import timezone

from .models import TelegramLink, WorkerState

CODE_PATTERN = r"[A-Za-z0-9_-]{43}"
BOT_USERNAME_PATTERN = r"[A-Za-z][A-Za-z0-9_]{4,31}"
LINK_LIFETIME = timedelta(minutes=10)
OFFSET_LIFETIME = timedelta(days=6)


def digest(code):
    return sha256(code.encode("ascii")).hexdigest()


@transaction.atomic
def issue_code(user):
    link, _ = TelegramLink.objects.get_or_create(user=user)
    if link.chat_id is not None:
        return None
    code = secrets.token_urlsafe(32)
    link.code_digest = digest(code)
    link.expires_at = timezone.now() + LINK_LIFETIME
    link.save(update_fields=["code_digest", "expires_at"])
    return code


def unlink(user):
    TelegramLink.objects.filter(user=user).delete()


@transaction.atomic
def redeem_code(code, chat_id, now):
    if not re.fullmatch(CODE_PATTERN, code) or not 0 < chat_id < 2**52:
        return False
    link = TelegramLink.objects.filter(
        code_digest=digest(code), expires_at__gt=now, chat_id__isnull=True, user__is_active=True,
    ).first()
    if link is None or TelegramLink.objects.filter(chat_id=chat_id).exists():
        return False
    link.chat_id = chat_id
    link.linked_at = now
    link.code_digest = None
    link.expires_at = None
    link.save(update_fields=["chat_id", "linked_at", "code_digest", "expires_at"])
    return True


def current_offset(now):
    state = WorkerState.objects.get(pk=1)
    if state.last_bot_update_at and state.last_bot_update_at > now - OFFSET_LIFETIME:
        return state.bot_offset
    return None


@transaction.atomic
def apply_updates(updates, now):
    state = WorkerState.objects.get(pk=1)
    offset = state.bot_offset if current_offset(now) is not None else 0
    for update in sorted(updates, key=lambda item: item["update_id"]):
        update_id = update["update_id"]
        if update_id < offset:
            continue
        message = update.get("message")
        message = message if isinstance(message, dict) else {}
        chat = message.get("chat")
        chat = chat if isinstance(chat, dict) else {}
        sender = message.get("from")
        sender = sender if isinstance(sender, dict) else {}
        text = message.get("text")
        chat_id = chat.get("id")
        if (
            chat.get("type") == "private"
            and type(chat_id) is int
            and 0 < chat_id < 2**52
            and sender.get("id") == chat_id
            and isinstance(text, str)
        ):
            command = re.fullmatch(r"/start (" + CODE_PATTERN + r")", text)
            if command:
                redeem_code(command[1], chat_id, now)
        offset = update_id + 1
        state.bot_offset = offset
        state.last_bot_update_at = now
    state.save(update_fields=["bot_offset", "last_bot_update_at"])
