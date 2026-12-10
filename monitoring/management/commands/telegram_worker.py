import asyncio
import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from monitoring.integrated import run_worker
from monitoring.linking import BOT_USERNAME_PATTERN
from monitoring.runtime import build_bot, private_client
from monitoring.worker import OperatorError


class Command(BaseCommand):
    help = "Monitor authorized sources and deliver personalized Telegram notifications."

    def handle(self, *args, **options):
        bot_username = settings.TELEGRAM_BOT_USERNAME
        if not re.fullmatch(BOT_USERNAME_PATTERN, bot_username):
            raise CommandError("Set DEALWATCH_BOT_USERNAME to the bot username without @.")
        try:
            with private_client() as client:
                bot = build_bot()
                identity = bot.identity()
                if identity is None or identity[1].lower() != bot_username.lower():
                    raise CommandError("Could not verify the worker token for the configured Telegram bot.")
                asyncio.run(run_worker(client, bot, identity[0]))
        except KeyboardInterrupt:
            self.stdout.write("DealWatch worker stopped.")
        except CommandError:
            raise
        except OperatorError as error:
            raise CommandError(str(error)) from None
        except ExceptionGroup as group:
            known = group.subgroup(OperatorError)
            if known:
                raise CommandError(str(known.exceptions[0])) from None
            kind = type(group.exceptions[0]).__name__
            raise CommandError(f"Worker stopped ({kind}). Check the database and worker log.") from None
        except Exception as error:
            raise CommandError(f"Worker stopped ({type(error).__name__}).") from None
