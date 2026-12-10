import asyncio
import os
import sys
from getpass import getpass

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from telethon import errors

from monitoring.filters import DealFilter, parse_brl_amount, parse_terms
from monitoring.runtime import build_bot, exclusive_worker, private_client, required
from monitoring.worker import OperatorError, watch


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
            with exclusive_worker(settings.TELEGRAM_DIR):
                self.chat_id()
            return
        if action == "login" and not sys.stdin.isatty():
            raise CommandError("Run login interactively in your own terminal.")

        with private_client(interactive=action == "login") as client:
            asyncio.run(self.run_client(client, action))

    async def run_client(self, client, action):
        try:
            if action == "login":
                await login(client)
                self.stdout.write("Telegram session saved in the private worker directory.")
                return

            source = required("DEALWATCH_TEST_CHANNEL", r"@[A-Za-z][A-Za-z0-9_]{3,31}")
            bot = build_bot()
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

    def chat_id(self):
        try:
            chats = build_bot().started_chats()
        except ValueError:
            raise CommandError("Could not read bot updates. Check the token and disable any webhook.") from None
        if len(chats) != 1:
            raise CommandError("Send /start in one private chat with the dedicated test bot and try again.")
        self.stdout.write(str(chats.pop()))
