import asyncio
import signal

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import OperationalError
from django.utils import timezone

from .bot_control import CommandLimiter, configure_command_menu, connection_checks, control_message, recover_checks
from .collection import collect_forever, worker_failure
from .delivery import maintain, send_forever, start_worker
from .linking import apply_updates, current_offset
from .media_jobs import media_forever
from .source_notices import source_notices
from .worker import POLL_SECONDS


async def db_call(function, *args, **kwargs):
    for attempt in range(3):
        try:
            return await sync_to_async(function)(*args, **kwargs)
        except OperationalError as error:
            if attempt == 2 or not any(word in str(error).lower() for word in ("locked", "busy")):
                raise
            await asyncio.sleep(0.25 * (attempt + 1))


async def poll_bot(bot, db):
    loop = asyncio.get_running_loop()
    limiter = CommandLimiter()
    reply_after = 0
    while True:
        offset = await db(current_offset, timezone.now())
        updates, pause, error = await asyncio.to_thread(bot.get_updates, offset)
        if error:
            await db(worker_failure, f"Bot getUpdates: {error}")
            await asyncio.sleep(pause)
        elif updates:
            replies = await db(
                apply_updates, updates, timezone.now(),
                bot_username=settings.TELEGRAM_BOT_USERNAME, admit=limiter.batch(loop.time()),
            )
            for chat_id, kind in replies:
                if loop.time() < reply_after:
                    break
                result = await asyncio.to_thread(bot.send, chat_id, control_message(kind))
                if result.retry_after:
                    reply_after = loop.time() + result.retry_after
        else:
            await asyncio.sleep(0.5)


async def heartbeat(db):
    while True:
        await db(maintain, timezone.now())
        await asyncio.sleep(POLL_SECONDS)


async def run_worker(client, bot, bot_id):
    await db_call(start_worker, bot_id, timezone.now())
    await db_call(recover_checks)
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stopping.set)
    try:
        async with asyncio.TaskGroup() as tasks:
            background = [
                tasks.create_task(collect_forever(client, db_call)),
                tasks.create_task(media_forever(client, db_call)),
                tasks.create_task(poll_bot(bot, db_call)),
                tasks.create_task(heartbeat(db_call)),
                tasks.create_task(configure_command_menu(bot)),
                tasks.create_task(source_notices(bot, db_call)),
            ]
            tasks.create_task(send_forever(bot, db_call, stopping))
            tasks.create_task(connection_checks(bot, db_call, stopping))
            await stopping.wait()
            # Let a claimed delivery finish and commit its result on SIGTERM.
            for task in background:
                task.cancel()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await client.disconnect()
