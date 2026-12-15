"""Synthetic worker for the network-disabled Compose validation service."""

from contextlib import contextmanager
import time
from types import SimpleNamespace
from unittest.mock import patch

import django
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone
from telethon.tl.types import Channel, ChatPhotoEmpty

django.setup()

from monitoring.bot import DeliveryResult
from monitoring.models import Delivery
from monitoring.runtime import exclusive_worker


class TestChannel:
    connected = False

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True

    async def is_user_authorized(self):
        return True

    async def get_entity(self, identifier):
        return Channel(id=1, title="Synthetic", photo=ChatPhotoEmpty(), broadcast=True, noforwards=False,
                       date=timezone.now(), username="synthetic")

    async def iter_messages(self, channel, *, min_id, reverse, limit):
        if min_id < 2:
            yield SimpleNamespace(
                id=2, date=timezone.now(), noforwards=False,
                message="Ar Condicionado Split LG Dual Inverter\nR$ 1.850,00\nhttps://loja.example.com/p/synthetic",
            )

    async def disconnect(self):
        self.connected = False
        print("synthetic client disconnected", flush=True)


class TestBot:
    reported_error = False

    def identity(self):
        return (777, settings.TELEGRAM_BOT_USERNAME)

    def sync_private_commands(self, commands):
        assert tuple(name for name, _ in commands) == ("start", "status", "teste", "ajuda")
        return True

    def get_updates(self, offset):
        time.sleep(0.1)
        if not self.reported_error:
            self.reported_error = True
            print("synthetic polling ready", flush=True)
            return [], 0.2, 503
        if offset != 8:
            return [{"update_id": 7}], 0, None
        return [], 0, None

    def send(self, chat_id, text):
        assert chat_id == 123 and "Publicação #2" in text.text
        print("synthetic attempt in flight", flush=True)
        finish = settings.DATA_DIR / "complete-synthetic-send"
        deadline = time.monotonic() + 18
        while not finish.exists():
            assert time.monotonic() < deadline, "validation did not release the synthetic request"
            time.sleep(0.05)
        return DeliveryResult(Delivery.Status.SENT, message_id=202)


@contextmanager
def test_client():
    with exclusive_worker(settings.TELEGRAM_DIR):
        yield TestChannel()


with (
    patch("monitoring.management.commands.telegram_worker.private_client", test_client),
    patch("monitoring.management.commands.telegram_worker.build_bot", TestBot),
):
    call_command("telegram_worker")
