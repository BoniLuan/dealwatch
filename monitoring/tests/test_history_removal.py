from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from monitoring.collection import persist_page
from monitoring.delivery import maintain
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramSource, WorkerState


class HistoryRemovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("reader")
        cls.other = get_user_model().objects.create_user("other")
        cls.source = TelegramSource.objects.create(
            name="Laboratório", identifier="@lab_synthetic", peer_id=-100001, is_authorized=True, cursor=25,
        )
        cls.other_source = TelegramSource.objects.create(
            name="Vitrine", identifier="@shop_synthetic", peer_id=-100002, is_authorized=True, cursor=30,
        )

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("monitoring:remove_history")
        self.history = reverse("monitoring:history")

    def delivery(self, number, *, status=Delivery.Status.SENT, owner=None, source=None, publication=None, name="SSD"):
        source = source or self.source
        if publication is None:
            publication = CollectedPublication.objects.create(
                source=source, peer_id=source.peer_id, message_id=number, published_at=timezone.now(),
            )
        delivery = Delivery.objects.create(
            user=owner or self.user, publication=publication, status=status,
            link_id_at_match=1, linked_at_match=timezone.now(),
        )
        AlertMatch.objects.create(delivery=delivery, name=name, alert_updated_at=timezone.now())
        return delivery

    def confirm(self, scope, **params):
        response = self.client.get(self.url, {"scope": scope, **params})
        self.assertEqual(response.status_code, 200)
        return response.context

    def submit(self, confirmation, **extra):
        return self.client.post(self.url, {"confirmation": confirmation, **extra})

    def test_individual_removal_preserves_ledger_shared_history_and_metrics(self):
        own = self.delivery(25, source=self.other_source, name="Nome histórico")
        other = self.delivery(25, owner=self.other, publication=own.publication, name="Outro destinatário")
        context = self.confirm("selected", delivery=own.pk)
        self.assertEqual(context["count"], 1)
        self.assertRedirects(self.submit(context["confirmation"]), self.history)
        timestamp = own.updated_at
        own.refresh_from_db()
        self.assertIsNotNone(own.hidden_at)
        self.assertEqual(own.updated_at, timestamp)
        self.assertEqual(own.status, Delivery.Status.SENT)
        self.assertTrue(own.matches.filter(name="Nome histórico").exists())
        page = self.client.get(self.history, {"q": "Nome histórico"})
        self.assertEqual(page.context["sent_count"], 1)
        self.assertFalse(page.context["deliveries"])
        self.assertNotIn(("Nome histórico", "Nome histórico"), page.context["filters"].fields["alert"].choices)
        self.assertNotIn((self.other_source.pk, self.other_source.name), page.context["filters"].fields["source"].choices)
        self.client.force_login(self.other)
        self.assertContains(self.client.get(self.history), "Outro destinatário")
        other.refresh_from_db()
        self.assertIsNone(other.hidden_at)

    def test_multi_selection_keeps_pending_and_sending_and_is_idempotent(self):
        eligible = [self.delivery(i, status=status) for i, status in enumerate(Delivery.TERMINAL, 30)]
        busy = [self.delivery(40, status="pending"), self.delivery(41, status="sending")]
        context = self.confirm("selected", delivery=[item.pk for item in eligible + busy])
        self.assertEqual((context["count"], context["excluded"]), (4, 2))
        self.assertRedirects(self.submit(context["confirmation"], count="99"), self.history)
        self.assertEqual(Delivery.objects.filter(hidden_at__isnull=False).count(), 4)
        self.assertEqual(set(Delivery.objects.filter(hidden_at__isnull=True).values_list("status", flat=True)), {"pending", "sending"})
        response = self.client.post(self.url, {"confirmation": context["confirmation"]}, follow=True)
        self.assertContains(response, "Nenhuma notificação foi removida.")

    def test_filtered_removal_covers_all_pages_and_excludes_new_and_newly_terminal_rows(self):
        filtered = [self.delivery(i, name="Notebook") for i in range(50, 72)]
        pending = self.delivery(72, status="pending", name="Notebook")
        outside = self.delivery(73, name="Controle")
        context = self.confirm("filtered", q="Notebook", page=2)
        self.assertEqual((context["count"], context["excluded"]), (22, 1))
        new = self.delivery(74, name="Notebook")
        Delivery.objects.filter(pk=pending.pk).update(status="sent", updated_at=timezone.now())
        self.assertRedirects(self.submit(context["confirmation"]), self.history)
        self.assertEqual(Delivery.objects.filter(pk__in=[row.pk for row in filtered], hidden_at__isnull=False).count(), 22)
        self.assertFalse(Delivery.objects.filter(pk__in=[pending.pk, new.pk, outside.pk], hidden_at__isnull=False).exists())

    def test_clear_keeps_foreign_and_expired_deliveries(self):
        self.delivery(80)
        old = self.delivery(81)
        CollectedPublication.objects.filter(pk=old.publication_id).update(published_at=timezone.now() - timedelta(days=91))
        self.delivery(82, owner=self.other)
        context = self.confirm("all")
        self.assertEqual(context["count"], 1)
        self.assertRedirects(self.submit(context["confirmation"]), self.history)
        self.assertEqual(Delivery.objects.filter(hidden_at__isnull=False).count(), 1)

    def test_expired_changed_tampered_and_foreign_confirmations_are_rejected(self):
        owned = self.delivery(90)
        foreign = self.delivery(91, owner=self.other)
        self.assertEqual(self.client.get(self.url, {"scope": "selected", "delivery": foreign.pk}).status_code, 404)
        confirmation = self.confirm("filtered", q="Laboratório")["confirmation"]
        self.assertEqual(self.submit(confirmation + "x").status_code, 422)
        self.client.force_login(self.other)
        self.assertEqual(self.submit(confirmation).status_code, 422)
        self.client.force_login(self.user)
        with patch("django.core.signing.time.time", return_value=timezone.now().timestamp() + 601):
            self.assertEqual(self.submit(confirmation).status_code, 422)
        TelegramSource.objects.filter(pk=self.source.pk).update(name="Renomeada")
        self.assertEqual(self.submit(confirmation).status_code, 422)
        self.assertFalse(Delivery.objects.filter(pk__in=(owned.pk, foreign.pk), hidden_at__isnull=False).exists())

    def test_get_is_read_only_and_post_requires_csrf(self):
        entry = self.delivery(95)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        response = browser.get(self.url, {"scope": "selected", "delivery": entry.pk})
        self.assertContains(response, "mensagens já recebidas continuam no Telegram")
        token = response.context["confirmation"]
        self.assertEqual(browser.post(self.url, {"confirmation": token}).status_code, 403)
        entry.refresh_from_db()
        self.assertIsNone(entry.hidden_at)
        self.assertEqual(browser.post(self.url, {"confirmation": token}, HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value).status_code, 302)

    def test_hidden_record_still_deduplicates_replay_and_expires(self):
        entry = self.delivery(25)
        self.assertRedirects(self.submit(self.confirm("all")["confirmation"]), self.history)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.delivery(25, publication=entry.publication)
        persist_page(self.source, [(SimpleNamespace(id=25, date=timezone.now()), None, {})],
                     "", self.source.cursor, timezone.now(), False)
        self.assertEqual(CollectedPublication.objects.count(), 1)
        self.assertEqual(Delivery.objects.count(), 1)
        WorkerState.objects.create()
        maintain(timezone.now() + timedelta(days=91))
        self.assertFalse(Delivery.objects.exists())
        self.assertFalse(CollectedPublication.objects.exists())
        self.assertFalse(AlertMatch.objects.exists())
