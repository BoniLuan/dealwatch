import re
import secrets
from datetime import timedelta
from hashlib import sha256

from django.db import transaction
from django.utils import timezone

from .models import TelegramLink, UsedLinkCode, WorkerState

CODE_PATTERN = r"[A-Za-z0-9_-]{43}"
BOT_USERNAME_PATTERN = r"[A-Za-z][A-Za-z0-9_]{4,31}"
LINK_LIFETIME = timedelta(minutes=10)
OFFSET_LIFETIME = timedelta(days=6)
USED_CODE_LIFETIME = timedelta(days=1)
BOT_COMMAND = re.compile(r"/(start|status|teste|ajuda)(?:@([A-Za-z][A-Za-z0-9_]{4,31}))?(?:[ ]+(.*))?")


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
    return _redeem_code(code, chat_id, now) == "linked"


def _redeem_code(code, chat_id, now):
    if not re.fullmatch(CODE_PATTERN, code) or type(chat_id) is not int or not 0 < chat_id < 2**52:
        return "invalid"
    code_digest = digest(code)
    if UsedLinkCode.objects.filter(pk=code_digest, expires_at__gt=now).exists():
        return "used"
    if TelegramLink.objects.filter(chat_id=chat_id).exists():
        return "already_linked"
    link = TelegramLink.objects.filter(code_digest=code_digest, chat_id__isnull=True, user__is_active=True).first()
    if link is None or link.expires_at is None:
        return "invalid"
    if link.expires_at <= now:
        return "expired"
    link.chat_id = chat_id
    link.linked_at = now
    link.code_digest = None
    link.expires_at = None
    link.save(update_fields=["chat_id", "linked_at", "code_digest", "expires_at"])
    UsedLinkCode.objects.update_or_create(pk=code_digest, defaults={"expires_at": now + USED_CODE_LIFETIME})
    return "linked"


def _command_response(command, argument, chat_id, now):
    if command == "start" and argument:
        return _redeem_code(argument, chat_id, now)
    if command == "ajuda":
        return "help"
    linked = TelegramLink.objects.filter(chat_id=chat_id, user__is_active=True).exists()
    if command == "teste":
        return "test" if linked else "test_unlinked"
    return "already_linked" if linked else "unlinked"


def current_offset(now):
    state = WorkerState.objects.get(pk=1)
    if state.last_bot_update_at and state.last_bot_update_at > now - OFFSET_LIFETIME:
        return state.bot_offset
    return None


@transaction.atomic
def apply_updates(updates, now, *, bot_username="", admit=None):
    state = WorkerState.objects.get(pk=1)
    offset = state.bot_offset if current_offset(now) is not None else 0
    replies = []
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
            and type(sender.get("id")) is int
            and sender["id"] == chat_id
            and not sender.get("is_bot")
            and isinstance(text, str) and len(text) <= 256
        ):
            match = BOT_COMMAND.fullmatch(text.strip())
            if match and (not match[2] or match[2].casefold() == bot_username.casefold()):
                name, _, argument = match.groups()
                if (name == "start" or not argument) and (admit is None or admit(update_id, chat_id, name, bool(argument))):
                    replies.append((chat_id, _command_response(name, argument, chat_id, now)))
        offset = update_id + 1
        state.bot_offset = offset
        state.last_bot_update_at = now
    state.save(update_fields=["bot_offset", "last_bot_update_at"])
    return replies
