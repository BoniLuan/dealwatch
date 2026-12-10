import asyncio

from asgiref.sync import sync_to_async
from django.db import OperationalError
from django.utils import timezone

from .collection import collect_forever, worker_failure
from .delivery import maintain, send_forever, start_worker
from .linking import apply_updates, current_offset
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
    while True:
        offset = await db(current_offset, timezone.now())
        updates, pause, error = await asyncio.to_thread(bot.get_updates, offset)
        if error:
            await db(worker_failure, f"Bot getUpdates: {error}")
            await asyncio.sleep(pause)
        elif updates:
            await db(apply_updates, updates, timezone.now())
        else:
            await asyncio.sleep(0.5)


async def heartbeat(db):
    while True:
        await db(maintain, timezone.now())
        await asyncio.sleep(POLL_SECONDS)


async def run_worker(client, bot, bot_id):
    await db_call(start_worker, bot_id, timezone.now())
    try:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(collect_forever(client, db_call))
            tasks.create_task(poll_bot(bot, db_call))
            tasks.create_task(send_forever(bot, db_call))
            tasks.create_task(heartbeat(db_call))
    finally:
        await client.disconnect()
