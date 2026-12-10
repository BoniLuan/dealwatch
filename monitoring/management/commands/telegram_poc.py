import asyncio
import fcntl
import os
import re
import stat
import sys
from contextlib import contextmanager
from getpass import getpass

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from telethon import TelegramClient, errors

from monitoring.bot import TelegramBot
from monitoring.filters import DealFilter, parse_brl_amount, parse_terms
from monitoring.worker import OperatorError, watch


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


async def login(client):
    await client.connect()
    if await client.is_user_authorized():
        return
    phone = getpass("Telegram phone number with country code: ")
    sent = await client.send_code_request(phone)
    try:
        await client.sign_in(phone, code=getpass("Telegram login code: "), phone_code_hash=sent.phone_code_hash)
    except errors.SessionPasswordNeededError:
        await client.sign_in(password=getpass("Telegram two-step verification password: "))


class Command(BaseCommand):
    help = "Authenticate or run the DealWatch proof of concept for one authorized Telegram channel."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["login", "chat-id", "watch"])

    def handle(self, *args, **options):
        action = options["action"]
        try:
            self.run_action(action)
        except CommandError:
            raise
        except OperatorError as error:
            raise CommandError(str(error)) from None
        except errors.FloodWaitError as error:
            raise CommandError(f"Telegram requested a wait of {error.seconds} seconds.") from None
        except KeyboardInterrupt:
            self.stdout.write("Telegram proof of concept stopped.")
        except Exception as error:
            raise CommandError(f"Proof of concept stopped ({type(error).__name__}).") from None

    def run_action(self, action):
        if action == "chat-id":
            self.chat_id()
            return
        if action == "login" and not sys.stdin.isatty():
            raise CommandError("Run login interactively in your own terminal.")

        api_id = int(required("DEALWATCH_TELEGRAM_API_ID", r"[1-9][0-9]{0,9}"))
        api_hash = required("DEALWATCH_TELEGRAM_API_HASH", r"[a-fA-F0-9]{32}")
        directory = settings.TELEGRAM_DIR
        previous_umask = os.umask(0o077)
        try:
            with exclusive_worker(directory):
                session = directory / "dealwatch.session"
                if action == "watch" or session.exists() or session.is_symlink():
                    require_private(session, stat.S_ISREG)
                client = TelegramClient(
                    session, api_id, api_hash, receive_updates=False, auto_reconnect=False,
                    connection_retries=1, request_retries=1, flood_sleep_threshold=0,
                    raise_last_call_error=True,
                )
                asyncio.run(self.run_client(client, action))
        finally:
            os.umask(previous_umask)

    async def run_client(self, client, action):
        try:
            if action == "login":
                await login(client)
                self.stdout.write("Telegram session saved in the private worker directory.")
                return

            source = required("DEALWATCH_TEST_CHANNEL", r"@[A-Za-z][A-Za-z0-9_]{3,31}")
            bot = self.bot()
            chat_id = int(required("DEALWATCH_TEST_CHAT_ID", r"[1-9][0-9]{0,15}"))
            maximum = os.environ.get("DEALWATCH_MAX_PRICE_BRL", "").strip()
            try:
                cents = parse_brl_amount(maximum) if maximum else None
            except ValueError:
                raise CommandError("Set DEALWATCH_MAX_PRICE_BRL to an amount such as 1.999,90.") from None
            deal_filter = DealFilter(
                required=parse_terms(os.environ.get("DEALWATCH_REQUIRED_TERMS", "")),
                alternatives=parse_terms(os.environ.get("DEALWATCH_ALTERNATIVE_TERMS", "")),
                excluded=parse_terms(os.environ.get("DEALWATCH_EXCLUDED_TERMS", "")),
                max_price_cents=cents,
            )
            if not (deal_filter.required or deal_filter.alternatives):
                raise CommandError("Set a required or alternative test term before starting the watcher.")
            include_link = os.environ.get("DEALWATCH_INCLUDE_SOURCE_LINK") == "1"
            await watch(client, source, deal_filter, bot, chat_id, include_link)
        finally:
            await client.disconnect()

    @staticmethod
    def bot():
        return TelegramBot(required("DEALWATCH_BOT_TOKEN", r"[0-9]{5,20}:[A-Za-z0-9_-]{25,100}"))

    def chat_id(self):
        try:
            chats = self.bot().started_chats()
        except ValueError:
            raise CommandError("Could not read bot updates. Check the token and disable any webhook.") from None
        if len(chats) != 1:
            raise CommandError("Send /start in one private chat with the dedicated test bot and try again.")
        self.stdout.write(str(chats.pop()))
