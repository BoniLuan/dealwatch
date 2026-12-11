from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from alerts.models import Alert
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramSource


class HistoryViewTests(TestCase):
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reader = users.create_user("reader")
        cls.other = users.create_user("other")
        cls.source = TelegramSource.objects.create(
            name="Laboratório", identifier="@laboratorio", is_authorized=True, allow_public_links=True,
            public_username="laboratorio",
        )
        cls.foreign_source = TelegramSource.objects.create(name="Fonte privada", identifier="@privada")
        Alert.objects.create(owner=cls.reader, name="Ativo")
        Alert.objects.create(owner=cls.reader, name="Pausado", is_active=False)
        Alert.objects.create(owner=cls.other, name="Privado")
        cls.add_delivery(25, cls.now.replace(hour=2, minute=55), names=("Midea histórica", "Midea inverter"))
        cls.add_delivery(26, cls.now.replace(hour=3, minute=5), price=None, status=Delivery.Status.FAILED)
        cls.add_delivery(27, cls.now, owner=cls.other, source=cls.foreign_source, names=("Alerta privado",))
        cls.add_delivery(28, cls.now - timedelta(days=91), names=("Fora da retenção",))
        older = cls.add_delivery(29, cls.now - timedelta(days=10), names=("Mais antiga",))
        Delivery.objects.filter(pk=older.pk).update(updated_at=cls.now - timedelta(days=10))

    @classmethod
    def add_delivery(cls, number, published, *, owner=None, source=None, price=9990,
                     status=Delivery.Status.SENT, names=("Alerta sintético",)):
        source = source or cls.source
        publication = CollectedPublication.objects.create(
            source=source, peer_id=-100001 if source == cls.source else -100002,
            message_id=number, published_at=published, price_cents=price,
            public_username=source.public_username,
        )
        delivery = Delivery.objects.create(
            publication=publication, user=owner or cls.reader, link_id_at_match=1,
            linked_at_match=cls.now, status=status,
        )
        Delivery.objects.filter(pk=delivery.pk).update(updated_at=cls.now)
        for name in names:
            AlertMatch.objects.create(delivery=delivery, name=name, alert_updated_at=cls.now)
        return delivery

    def setUp(self):
        self.client.force_login(self.reader)
        self.url = reverse("monitoring:history")
        time = patch("monitoring.views.timezone.now", return_value=self.now)
        time.start()
        self.addCleanup(time.stop)

    def test_gathers_local_days_and_handles_unknown_price_and_revoked_links(self):
        response = self.client.get(self.url)
        groups = response.context["groups"]
        self.assertEqual(
            [(day.isoformat(), [item.publication.message_id for item in items]) for day, items in groups],
            [("2026-12-11", [26]), ("2026-12-10", [25]), ("2026-12-01", [29])],
        )
        self.assertContains(response, "Não identificado")
        self.assertContains(response, "Midea histórica")
        self.assertContains(response, "Midea inverter")
        self.assertContains(response, "https://t.me/laboratorio/25")
        TelegramSource.objects.filter(pk=self.source.pk).update(is_authorized=False)
        self.assertNotContains(self.client.get(self.url), "https://t.me/laboratorio/25")

    def test_search_filters_and_metrics_are_owned_and_dont_duplicate_matches(self):
        response = self.client.get(self.url, {"q": "Midea", "source": self.source.pk, "status": "sent", "period": 7})
        self.assertEqual([x.publication.message_id for x in response.context["deliveries"]], [25])
        self.assertEqual(response.context["active_count"], 1)
        self.assertEqual(response.context["sent_count"], 1)
        for value in ("Fonte privada", "Alerta privado", "Fora da retenção"):
            self.assertNotContains(response, value)
        for params in (
            {"q": "#25"}, {"q": "Laboratório", "alert": "Midea histórica"}, {"q": "Midea", "status": "sent"},
        ):
            with self.subTest(params=params):
                result = self.client.get(self.url, params)
                self.assertEqual([x.publication.message_id for x in result.context["deliveries"]], [25])
        for params in ({"q": "privada"}, {"alert": "Alerta privado"}, {"source": self.foreign_source.pk}):
            with self.subTest(params=params):
                self.assertContains(self.client.get(self.url, params), "Nenhuma notificação encontrada.")
        self.client.force_login(get_user_model().objects.create_user("empty"))
        self.assertContains(self.client.get(self.url), "Seu histórico está vazio.")

    def test_filtered_pagination_preserves_parameters_and_has_bounded_queries(self):
        with CaptureQueriesContext(connection) as small:
            self.client.get(self.url, {"period": "7", "status": "sent"})
        for number in range(100, 122):
            self.add_delivery(number, self.now - timedelta(minutes=number))
        args = {"period": "7", "status": "sent", "q": "Laboratório"}
        with CaptureQueriesContext(connection) as paged:
            response = self.client.get(self.url, args)
        self.assertLessEqual(len(paged), len(small) + 1, [entry["sql"] for entry in paged])
        self.assertEqual(len(response.context["deliveries"]), 20)
        self.assertContains(response, "period=7&amp;status=sent&amp;q=Laborat%C3%B3rio&amp;page=2")
        response = self.client.get(self.url, args | {"page": 2})
        self.assertEqual(len(response.context["deliveries"]), 3)

    def test_history_partial_reuses_query_privacy_and_reports_invalid_filters(self):
        headers = {"X-DealWatch-Fragment": "history"}
        response = self.client.get(self.url, {"q": "#25"}, headers=headers)
        self.assertContains(response, "data-history-fragment")
        self.assertContains(response, "Midea histórica")
        self.assertNotContains(response, "<!doctype html>")
        self.assertNotContains(response, "Alerta privado")
        self.assertIn("no-store", response.headers["Cache-Control"])
        invalid = self.client.get(self.url, {"source": self.foreign_source.pk}, headers=headers)
        self.assertContains(invalid, 'role="alert"')
        self.assertNotContains(invalid, "Fonte privada")
        self.client.logout()
        self.assertEqual(self.client.get(self.url, headers=headers).status_code, 302)

    def test_history_has_one_accessible_clear_control_and_a_local_placeholder(self):
        filtered = self.client.get(self.url, {"q": "sem-correspondência"})
        self.assertContains(filtered, "data-history-clear", count=1)
        self.assertContains(filtered, 'aria-label="Limpar filtros"')
        self.assertNotContains(filtered, 'title="Limpar filtros" hidden')
        page = self.client.get(self.url)
        self.assertContains(page, 'title="Limpar filtros" hidden')
        self.assertContains(page, "/static/discovery/history-placeholder.svg")
        partial = self.client.get(self.url, {"q": "sem-correspondência"}, headers={"X-DealWatch-Fragment": "history"})
        self.assertNotContains(partial, "data-history-clear")
