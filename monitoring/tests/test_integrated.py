from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from telethon.errors import FloodWaitError
from telethon.tl.types import Channel, ChatPhotoEmpty

from alerts.models import Alert

from monitoring.bot import DeliveryResult
from monitoring.collection import PAGE_SIZE, collect_cycle, persist_page, prepare_page
from monitoring.delivery import claim_next, finish_delivery, maintain, start_worker
from monitoring.linking import unlink
from monitoring.models import (
    AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState,
)
from monitoring.worker import RECOVERY_WINDOW, RETENTION


def post(id, date, text="split R$ 1.900", protected=False):
    return SimpleNamespace(id=id, date=date, message=text, noforwards=protected)


def channel(id, now, username):
    return Channel(id=id, date=now, title=username, photo=ChatPhotoEmpty(), broadcast=True, username=username)


class IntegratedTests(TransactionTestCase):
    def setUp(self):
        self.now = timezone.now()
        start_worker(777, self.now)
        self.alice = get_user_model().objects.create_user("alice")
        self.bob = get_user_model().objects.create_user("bob")
        self.source = TelegramSource.objects.create(
            name="Source", identifier="@test_source", is_authorized=True, allow_public_links=True,
            peer_id=-1000000000001, cursor=10, covered_until=self.now, public_username="test_source",
        )
        for index, user in enumerate((self.alice, self.bob), start=1):
            TelegramLink.objects.create(user=user, chat_id=index, linked_at=self.now)

    def alert(self, user, name="Split", **kwargs):
        return Alert.objects.create(owner=user, name=name, required_terms="split", **kwargs)

    def record(self, *messages):
        self.source.refresh_from_db()
        persist_page(self.source, prepare_page(messages), "test_source", self.source.cursor, self.now, False)

    def test_active_dynamic_alerts_inactive_user_and_unlinked_owner(self):
        self.alert(self.alice, "Paused", is_active=False)
        changed = self.alert(self.alice, "Changed later")
        changed.required_terms = "geladeira"
        changed.save()
        self.bob.is_active = False
        self.bob.save()
        self.alert(self.bob)
        unlinked = get_user_model().objects.create_user("unlinked")
        self.alert(unlinked)
        self.record(post(11, self.now))
        self.assertFalse(Delivery.objects.exists())

        changed.required_terms = "split"
        changed.save()
        self.record(post(12, self.now))
        self.assertEqual(list(Delivery.objects.values_list("user_id", flat=True)), [self.alice.pk])
        self.assertEqual(CollectedPublication.objects.count(), 2)

    def test_multiple_matches_are_one_delivery_per_user_and_reprocessing_is_idempotent(self):
        self.alert(self.alice, "First")
        self.alert(self.alice, "Second")
        self.alert(self.bob, "Third")
        publication = post(11, self.now)
        self.record(publication)
        self.record(publication)
        self.assertEqual(CollectedPublication.objects.count(), 1)
        self.assertEqual(Delivery.objects.count(), 2)
        self.assertEqual(AlertMatch.objects.count(), 3)
        first = claim_next(self.now)
        self.assertEqual(first[1], 1)
        self.assertIn("First, Second", first[2].text)
        self.assertIn(("Ver publicação", "https://t.me/test_source/11"), first[2].buttons)
        finish_delivery(first[0], DeliveryResult(Delivery.Status.SENT, 42), self.now)
        second = claim_next(self.now)
        self.assertEqual(second[1], 2)
        self.assertIn("Third", second[2].text)
        self.assertNotIn("First", second[2].text)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Delivery.objects.create(
                publication=CollectedPublication.objects.get(), user=self.alice,
                link_id_at_match=99, linked_at_match=self.now,
            )

    def test_price_cap_and_protected_links(self):
        self.alert(self.alice, max_price_cents=190000)
        self.record(
            post(11, self.now, "split 12x de R$ 160"),
            post(12, self.now, "split R$ 1.900,01"),
            post(13, self.now, "split R$ 1.900,00", protected=True),
        )
        self.assertEqual(Delivery.objects.get().publication.message_id, 13)
        self.assertNotIn("Ver publicação", dict(claim_next(self.now)[2].buttons))

    def test_multiple_prices_remain_attached_to_alerts_in_one_delivery(self):
        Alert.objects.create(owner=self.alice, name="Meu notebook", required_terms="Notebook|SSD 1 TB")
        Alert.objects.create(owner=self.alice, name="Meu celular", required_terms="Celular")
        Alert.objects.create(owner=self.bob, name="Somente celular", required_terms="Celular")
        item = post(11, self.now, "Notebook SSD 1TB R$ 999 no Pix\nCelular OLED R$ 499 no cartão")
        self.record(item)
        self.record(item)
        self.assertEqual(Delivery.objects.count(), 2)
        by_alert = {match.name: match.price_decision["selected"]["cents"] for match in AlertMatch.objects.all()}
        self.assertEqual(by_alert, {"Meu notebook": 99900, "Meu celular": 49900, "Somente celular": 49900})
        self.assertIsNone(CollectedPublication.objects.get().price_cents)
        first = claim_next(self.now)
        self.assertIn("<b>R$ 999,00</b> · Meu notebook", first[2].text)
        self.assertIn("<b>R$ 499,00</b> · Meu celular", first[2].text)
        self.client.force_login(self.alice)
        response = self.client.get(reverse("monitoring:history"))
        self.assertContains(response, "R$ 999,00")
        self.assertContains(response, "R$ 499,00")
        self.assertNotContains(response, "Somente celular")

    def test_paused_edited_or_deleted_alerts_are_revalidated(self):
        alert = self.alert(self.alice)
        self.record(post(11, self.now))
        alert.is_active = False
        alert.save()
        self.assertIsNone(claim_next(self.now))
        self.assertEqual(Delivery.objects.get().reason, "alerts_changed")
        alert.is_active = True
        alert.save()
        prepared = prepare_page([post(12, self.now)])
        alert.delete()
        self.source.refresh_from_db()
        persist_page(self.source, prepared, "test_source", 12, self.now, False)
        self.assertEqual(Delivery.objects.count(), 1)

    def test_revocation_and_unlink_prevent_pending_delivery(self):
        self.alert(self.alice)
        self.alert(self.bob)
        self.record(post(11, self.now))
        unlink(self.alice)
        TelegramLink.objects.create(user=self.alice, chat_id=3, linked_at=self.now)
        self.assertIsNone(claim_next(self.now))
        self.assertEqual(Delivery.objects.get(user=self.alice).reason, "recipient_changed")
        TelegramSource.objects.filter(pk=self.source.pk).update(is_authorized=False)
        self.assertIsNone(claim_next(self.now))
        self.assertEqual(Delivery.objects.get(user=self.bob).reason, "source_disabled")

    def test_definite_failure_and_rate_limit_have_different_outcomes(self):
        self.alert(self.alice)
        self.record(post(11, self.now))
        pk = claim_next(self.now)[0]
        finish_delivery(pk, DeliveryResult(Delivery.Status.FAILED, error_code=429, retry_after=30), self.now)
        self.assertEqual(Delivery.objects.get(pk=pk).status, Delivery.Status.PENDING)
        self.assertIsNone(claim_next(self.now + timedelta(seconds=29)))
        self.assertEqual(claim_next(self.now + timedelta(seconds=30))[0], pk)
        finish_delivery(pk, DeliveryResult(Delivery.Status.FAILED, error_code=403), self.now)
        self.assertEqual(Delivery.objects.get(pk=pk).reason, "rejected")

    def test_definite_pre_send_failure_is_retryable(self):
        self.alert(self.alice)
        self.record(post(11, self.now))
        pk = claim_next(self.now)[0]
        finish_delivery(pk, DeliveryResult(Delivery.Status.FAILED, not_sent=True), self.now)
        self.assertEqual(Delivery.objects.get(pk=pk).reason, "before_send")
        self.assertIsNone(claim_next(self.now + timedelta(seconds=14)))
        self.assertEqual(claim_next(self.now + timedelta(seconds=15))[0], pk)

    def test_uncertain_delivery_and_interrupted_send_are_never_retried(self):
        self.alert(self.alice)
        self.record(post(11, self.now), post(12, self.now))
        first = claim_next(self.now)[0]
        finish_delivery(first, DeliveryResult(Delivery.Status.UNCERTAIN), self.now)
        claim_next(self.now)
        start_worker(777, self.now)
        self.assertEqual(Delivery.objects.filter(status=Delivery.Status.UNCERTAIN).count(), 2)
        self.assertIsNone(claim_next(self.now))

    def test_pending_expiration_and_history_retention(self):
        self.alert(self.alice)
        self.record(post(11, self.now))
        self.assertIsNone(claim_next(self.now + RECOVERY_WINDOW + timedelta(seconds=1)))
        self.assertEqual(Delivery.objects.get().reason, "expired")
        maintain(self.now + RETENTION + timedelta(seconds=1))
        self.assertFalse(Delivery.objects.exists())
        self.assertFalse(AlertMatch.objects.exists())
        self.source.refresh_from_db()
        self.assertEqual(self.source.cursor, 11)

    def test_independent_sources_silence_authorization_and_isolated_failure(self):
        silent = TelegramSource.objects.create(name="Silent", identifier="@silent", is_authorized=True)
        failure = TelegramSource.objects.create(name="Failure", identifier="@failure", is_authorized=True)
        TelegramSource.objects.create(name="Denied", identifier="@denied")
        client = Mock()
        client.is_connected.return_value = True
        client.get_entity = AsyncMock(side_effect=[
            channel(1, self.now, "test_source"), channel(2, self.now, "silent"), ValueError("test"),
        ])
        client.get_messages = AsyncMock(return_value=[])

        async def history(*args, **kwargs):
            yield post(11, self.now)

        client.iter_messages.side_effect = history
        async_to_sync(collect_cycle)(client, sync_to_async_call)
        self.source.refresh_from_db()
        silent.refresh_from_db()
        failure.refresh_from_db()
        self.assertEqual(client.get_entity.await_count, 3)
        self.assertEqual(self.source.cursor, 11)
        self.assertEqual(silent.cursor, 0)
        self.assertIsNotNone(silent.last_success_at)
        self.assertEqual(failure.last_failure, "ValueError")
        self.assertIsNone(failure.cursor)

    def test_checkpoints_resume_independently_after_restart_without_duplicate_delivery(self):
        second = TelegramSource.objects.create(
            name="Second", identifier="@second", is_authorized=True,
            peer_id=-1000000000002, cursor=20, covered_until=self.now,
        )
        self.alert(self.alice)
        entities = {
            self.source.peer_id: channel(1, self.now, "test_source"),
            second.peer_id: channel(2, self.now, "second"),
        }
        calls = []

        def mock_client(messages):
            client = Mock()
            client.is_connected.return_value = True
            client.get_entity = AsyncMock(side_effect=entities.__getitem__)

            async def history(entity, *, min_id, reverse, limit):
                calls.append((entity.id, min_id))
                for message_id in messages[entity.id]:
                    if message_id > min_id:
                        yield post(message_id, self.now)

            client.iter_messages.side_effect = history
            return client

        async_to_sync(collect_cycle)(mock_client({1: [11, 21], 2: [21, 22]}), sync_to_async_call)
        while claimed := claim_next(self.now):
            finish_delivery(claimed[0], DeliveryResult(Delivery.Status.SENT, claimed[0]), self.now)

        start_worker(777, self.now)
        async_to_sync(collect_cycle)(mock_client({1: [21, 23], 2: [21, 22]}), sync_to_async_call)
        self.assertEqual(calls, [(1, 10), (2, 20), (1, 21), (2, 22)])
        self.assertEqual(CollectedPublication.objects.filter(message_id=21).count(), 2)
        self.assertEqual(Delivery.objects.filter(status=Delivery.Status.SENT).count(), 4)
        self.assertEqual(Delivery.objects.get(status=Delivery.Status.PENDING).publication.message_id, 23)

    def test_failed_peer_verification_withholds_previous_public_link(self):
        self.alert(self.alice)
        self.record(post(11, self.now))
        self.assertTrue(Delivery.objects.get().publication.original_url)
        client = Mock()
        client.is_connected.return_value = True
        client.get_entity = AsyncMock(return_value=channel(9, self.now, "test_source"))

        async_to_sync(collect_cycle)(client, sync_to_async_call)

        client.iter_messages.assert_not_called()
        self.source.refresh_from_db()
        self.assertEqual(self.source.cursor, 11)
        self.assertEqual(self.source.last_failure, "channel identity changed")
        self.assertEqual(Delivery.objects.get().publication.original_url, "")
        self.assertNotIn("Ver publicação", dict(claim_next(self.now)[2].buttons))

    def test_flood_wait_blocks_further_collection_on_the_account(self):
        TelegramSource.objects.create(name="Second", identifier="@second", is_authorized=True)
        client = Mock()
        client.is_connected.return_value = True
        client.get_entity = AsyncMock(side_effect=FloodWaitError(request=None, capture=30))
        async_to_sync(collect_cycle)(client, sync_to_async_call)
        async_to_sync(collect_cycle)(client, sync_to_async_call)
        self.assertEqual(client.get_entity.await_count, 1)
        self.assertGreaterEqual(WorkerState.objects.get().collection_after,
                                self.now + timedelta(seconds=30))

    def test_recovery_uses_oldest_pages_and_records_six_hour_gap(self):
        self.source.covered_until = self.now - RECOVERY_WINDOW - timedelta(minutes=10)
        self.source.save()
        client = Mock()
        client.is_connected.return_value = True
        entity = channel(1, self.now, "test_source")
        client.get_entity = AsyncMock(return_value=entity)
        client.get_messages = AsyncMock(return_value=[post(1000, self.now - RECOVERY_WINDOW - timedelta(seconds=1))])

        async def history(channel, *, min_id, reverse, limit):
            self.assertTrue(reverse)
            self.assertEqual(limit, PAGE_SIZE + 1)
            for number in range(min_id + 1, min(1103, min_id + limit + 1)):
                yield post(number, self.now)

        client.iter_messages.side_effect = history
        async_to_sync(collect_cycle)(client, sync_to_async_call)
        self.source.refresh_from_db()
        self.assertEqual(self.source.cursor, 1100)
        self.assertEqual(CollectedPublication.objects.count(), PAGE_SIZE)
        self.assertIsNotNone(self.source.last_gap_at)
        self.assertLess(self.source.covered_until, self.now - RECOVERY_WINDOW)
        async_to_sync(collect_cycle)(client, sync_to_async_call)
        self.source.refresh_from_db()
        self.assertEqual(self.source.cursor, 1102)
        self.assertEqual(CollectedPublication.objects.count(), 102)
        self.assertGreaterEqual(self.source.covered_until, self.now)


async def sync_to_async_call(function, *args, **kwargs):
    return await sync_to_async(function)(*args, **kwargs)
