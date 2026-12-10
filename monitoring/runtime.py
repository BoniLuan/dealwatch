import fcntl
import os
import re
import stat
from contextlib import contextmanager

from django.conf import settings
from django.core.management.base import CommandError
from telethon import TelegramClient

from .bot import TelegramBot


def required(name, pattern):
    value = os.environ.get(name, "").strip()
    if not re.fullmatch(pattern, value):
        raise CommandError(f"Set a valid {name} in the private worker environment.")
    return value


def require_private(path, kind):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise CommandError(f"Create the private {path.name} path before continuing.") from None
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise CommandError(f"{path.name} must be private and owned by the worker user.")


@contextmanager
def exclusive_worker(directory):
    require_private(directory, stat.S_ISDIR)
    descriptor = os.open(directory / "worker.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CommandError("Another DealWatch watcher or login already holds the session.") from None
        yield



def build_bot():
    return TelegramBot(required("DEALWATCH_BOT_TOKEN", r"[0-9]{5,20}:[A-Za-z0-9_-]{25,100}"))


@contextmanager
def private_client(*, interactive=False):
    api_id = int(required("DEALWATCH_TELEGRAM_API_ID", r"[1-9][0-9]{0,9}"))
    api_hash = required("DEALWATCH_TELEGRAM_API_HASH", r"[a-fA-F0-9]{32}")
    directory = settings.TELEGRAM_DIR
    previous_umask = os.umask(0o077)
    try:
        with exclusive_worker(directory):
            session = directory / "dealwatch.session"
            if not interactive or session.exists() or session.is_symlink():
                require_private(session, stat.S_ISREG)
            yield TelegramClient(
                session, api_id, api_hash, receive_updates=False, auto_reconnect=False,
                connection_retries=1, request_retries=1, flood_sleep_threshold=0,
                raise_last_call_error=True,
            )
    finally:
        os.umask(previous_umask)
