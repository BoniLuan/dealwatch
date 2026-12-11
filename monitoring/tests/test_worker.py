from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from telethon import errors
from telethon.tl.types import Channel, ChatPhotoEmpty

from monitoring.bot import DeliveryResult
from monitoring.filters import DealFilter
from monitoring.models import ChannelProgress, Publication
from monitoring.worker import (
    RECOVERY_WINDOW,
    RETENTION,
    OperatorError,
    claim_delivery,
    deliver_pending,
    fetch_batch,
    finalize_delivery,
    initialize_source,
    maintain_history,
    notification_text,
    record_batch,
    watch,
)

Status = Publication.Status


def post(message_id, published_at, text="", protected=False):
    return SimpleNamespace(id=message_id, date=published_at, message=text, noforwards=protected)


class CollectionTests(SimpleTestCase):
    async def test_recovery_stops_at_six_hours_in_newest_first_history(self):
        now = timezone.now()
        source = object()
        cutoff = now - RECOVERY_WINDOW
        client = Mock()

        async def history(*args, **kwargs):
            yield post(10, now, "Texto")
            yield post(9, cutoff, "Legenda")
            yield post(8, cutoff - timedelta(seconds=1))
            self.fail("The worker kept scanning after encountering the cutoff.")

        client.iter_messages.side_effect = history
        result, truncated = await fetch_batch(client, source, 7, cutoff)
        self.assertEqual([message.id for message in result], [9, 10])
        self.assertFalse(truncated)
        client.iter_messages.assert_called_once_with(source, min_id=7, limit=501)

    @patch("monitoring.worker.SCAN_LIMIT", 2)
    async def test_recovery_keeps_the_newest_bounded_batch(self):
        now = timezone.now()
        client = Mock()

        async def history(*args, **kwargs):
            for number in (3, 2, 1):
                yield post(number, now)

        client.iter_messages.side_effect = history
        result, truncated = await fetch_batch(client, object(), 0, now - RECOVERY_WINDOW)
        self.assertEqual([message.id for message in result], [2, 3])
        self.assertTrue(truncated)


class PersistenceTests(TransactionTestCase):
    def setUp(self):
        self.now = timezone.now()
        self.channel = ChannelProgress.objects.create(channel_id=42, destination_chat_id=77)
        self.rule = DealFilter(required=("split",), max_price_cents=200000)

    def add_match(self):
        record_batch(42, [post(1, self.now, "Split por R$ 1.900")], self.rule, self.now)

    def test_cursor_and_conflict_prevent_reprocessing(self):
        messages = [post(1, self.now, "Split R$ 1900"), post(2, self.now, "Outro item")]
        self.assertEqual(record_batch(42, messages, self.rule, self.now), (2, 0))
        self.assertEqual(record_batch(42, messages, self.rule, self.now), (0, 0))
        self.assertEqual(Publication.objects.count(), 2)
        self.assertEqual(Publication.objects.get(message_id=2).status, Status.IGNORED)
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.last_message_id, 2)

    def test_initial_baseline_and_destination(self):
        progress, created = initialize_source(99, 50, 77)
        self.assertTrue(created)
        self.assertEqual(progress.last_message_id, 50)
        progress, created = initialize_source(99, 51, 77)
        self.assertFalse(created)
        self.assertEqual(progress.last_message_id, 50)
        with self.assertRaises(OperatorError):
            initialize_source(99, 52, 88)

    def test_recovery_budget_and_expiration(self):
        messages = [post(i, self.now, "Split R$ 1900") for i in range(1, 9)]
        self.assertEqual(record_batch(42, messages, self.rule, self.now), (8, 3))
        self.assertEqual(Publication.objects.filter(status=Status.PENDING).count(), 5)
        self.assertIsNone(claim_delivery(42, self.now + RECOVERY_WINDOW + timedelta(seconds=1)))
        self.assertEqual(Publication.objects.filter(status=Status.SUPPRESSED).count(), 8)

    def test_stale_items_are_filtered_at_persistence(self):
        old_post = post(1, self.now - RECOVERY_WINDOW - timedelta(seconds=1), "Split R$ 1900")
        self.assertEqual(record_batch(42, [old_post], self.rule, self.now), (0, 0))
        self.assertFalse(Publication.objects.exists())

    def test_interrupted_attempt_becomes_uncertain_and_is_never_claimed_again(self):
        self.add_match()
        self.assertEqual(claim_delivery(42, self.now).status, Status.SENDING)
        with self.assertLogs("monitoring.worker", level="WARNING"):
            maintain_history(self.now)
        self.assertEqual(Publication.objects.get().status, Status.UNCERTAIN)
        self.assertIsNone(claim_delivery(42, self.now))

    def test_definite_failure_records_result_and_blocks_sends_during_cooldown(self):
        messages = [post(i, self.now, "Split R$ 1900") for i in (1, 2)]
        record_batch(42, messages, self.rule, self.now)
        publication = claim_delivery(42, self.now)
        finalize_delivery(publication, DeliveryResult(Status.FAILED, error_code=429, retry_after=29), self.now)
        self.assertEqual(Publication.objects.get(message_id=1).error_code, 429)
        self.assertIsNone(claim_delivery(42, self.now + timedelta(seconds=28)))
        self.assertEqual(claim_delivery(42, self.now + timedelta(seconds=29)).message_id, 2)

    def test_retention_preserves_cursor(self):
        self.add_match()
        maintain_history(self.now + RETENTION)
        self.assertEqual(Publication.objects.count(), 1)
        maintain_history(self.now + RETENTION + timedelta(seconds=1))
        self.assertFalse(Publication.objects.exists())
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.last_message_id, 1)

    def test_link_requires_permission_and_unprotected_post(self):
        self.add_match()
        publication = Publication.objects.get()
        channel = SimpleNamespace(title="Canal de teste", username="teste", noforwards=False)
        self.assertIn(("Ver publicação", "https://t.me/teste/1"), notification_text(channel, publication, True).buttons)
        self.assertNotIn("Ver publicação", dict(notification_text(channel, publication, False).buttons))
        publication.link_allowed = False
        self.assertNotIn("Ver publicação", dict(notification_text(channel, publication, True).buttons))

    @patch("monitoring.worker.asyncio.sleep", new_callable=AsyncMock)
    def test_mocked_delivery_records_success_and_does_not_send_twice(self, sleep):
        self.add_match()
        channel = SimpleNamespace(id=42, title="Canal de teste", username="teste", noforwards=False)
        bot = Mock()
        bot.send.return_value = DeliveryResult(Status.SENT, message_id=301)
        with self.assertLogs("monitoring.worker", level="INFO"):
            async_to_sync(deliver_pending)(channel, bot, 77, True)
        async_to_sync(deliver_pending)(channel, bot, 77, True)
        bot.send.assert_called_once()
        self.assertEqual(bot.send.call_args.args[0], 77)
        self.assertIn("não verificados", bot.send.call_args.args[1].text)
        self.assertEqual(Publication.objects.get().bot_message_id, 301)
        self.assertEqual(Publication.objects.get().status, Status.SENT)

    def test_watch_reconnects_after_flood_wait_and_consumes_a_new_caption(self):
        channel = Channel(
            id=42, title="Canal sintético", photo=ChatPhotoEmpty(),
            date=self.now, broadcast=True, username="teste",
        )
        client = Mock()
        client.is_connected.side_effect = [False, True, False]
        client.connect = AsyncMock()
        client.is_user_authorized = AsyncMock(return_value=True)
        client.get_entity = AsyncMock(return_value=channel)
        client.disconnect = AsyncMock()
        client.get_messages = AsyncMock()
        bot = Mock()
        bot.send.return_value = DeliveryResult(Status.SENT, message_id=822)
        scans = 0

        async def history(*args, **kwargs):
            nonlocal scans
            scans += 1
            if scans == 1:
                raise errors.FloodWaitError(None, capture=23)
            if scans == 2:
                raise ConnectionError("synthetic disconnect")
            yield post(10, self.now, "Split R$ 1.850")

        client.iter_messages.side_effect = history
        sleeper = AsyncMock(side_effect=[None, None, None, KeyboardInterrupt])
        with (
            patch("monitoring.worker.asyncio.sleep", sleeper),
            self.assertLogs("monitoring.worker", level="INFO"),
            self.assertRaises(KeyboardInterrupt),
        ):
            async_to_sync(watch)(client, "@teste", self.rule, bot, 77, False)

        self.assertEqual([call.args[0] for call in sleeper.await_args_list], [23, 15, 1, 15])
        self.assertEqual(client.connect.await_count, 2)
        client.disconnect.assert_awaited_once()
        client.get_messages.assert_not_awaited()
        bot.send.assert_called_once()
        self.assertEqual(Publication.objects.get(message_id=10).status, Status.SENT)
