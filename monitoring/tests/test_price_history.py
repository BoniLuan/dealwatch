from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from monitoring.collection import persist_page, prepare_page
from monitoring.models import AlertMatch, Delivery, TelegramLink, TelegramSource
from monitoring.price_history import price_history
from monitoring.price_history_evidence import history_identity
from monitoring.prices import interpret_offers

TITLE = "SSD Kingston NV2 1 TB NVMe"
URL = "https://loja.example.com/produto/kingston-nv2?variant=1tb&affiliate=private"


def post(price, title=TITLE, url=URL, seller="Loja Exemplo"):
    return f"{title}\n{price}\nVendido por: {seller}\nLink: {url}"


class PriceHistoryEvidenceTests(SimpleTestCase):
    def test_same_listing_over_price_changes_but_variants_and_sellers_stay_separate(self):
        identity = history_identity(interpret_offers(post("R$ 400,00"))[0])
        self.assertIsNotNone(identity)
        for content in (
            post("R$ 400,00", title=TITLE.replace("1 TB", "2 TB")),
            post("R$ 400,00", url=URL.replace("1tb", "2tb")),
            post("R$ 400,00", seller="Outra loja"),
        ):
            self.assertNotEqual(history_identity(interpret_offers(content)[0]), identity)
        self.assertEqual(history_identity(interpret_offers(post("R$ 500,00 no Pix"))[0]), identity)

    def test_ambiguous_amount_or_identity_and_unparsed_terms(self):
        for content in (
            post("R$ 200,00", url="https://meli.la/sample"),
            post("a partir de R$ 200,00"),
            post("R$ 0,00"),
            post("R$ 200,00 no app"),
            post("R$ 200,00 no Pix, somente para assinantes"),
            post("R$ 200,00", title=TITLE + " apenas para novos clientes"),
            post("R$ 200,00") + "\nLink: https://loja.example.com/p/another",
        ):
            with self.subTest(content=content):
                self.assertIsNone(history_identity(interpret_offers(content)[0]))


class AlertPriceHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user("prices")
        cls.other = users.create_user("other")
        cls.alert = Alert.objects.create(owner=cls.owner, name="Meu SSD", required_terms="Kingston")
        cls.other_alert = Alert.objects.create(owner=cls.other, name="Alerta privado", required_terms="Kingston")
        cls.now = timezone.now()
        for i, user in enumerate((cls.owner, cls.other), 1):
            TelegramLink.objects.create(user=user, chat_id=i, linked_at=cls.now)
        cls.sources = [TelegramSource.objects.create(
            name=f"Fonte {i}", identifier=f"@prices_{i}", is_authorized=True,
            peer_id=-10023000 - i, cursor=0, media_unprotected=True,
        ) for i in (1, 2)]

    def url(self, alert=None):
        return reverse("alerts:price_history", args=[(alert or self.alert).pk])

    def record(self, message_id, content, *, age=0, source=0, protected=False, status=Delivery.Status.SENT):
        publication_time = self.now - timedelta(hours=age)
        channel = self.sources[source]
        channel.refresh_from_db()
        message = SimpleNamespace(id=message_id, date=publication_time, message=content, noforwards=protected)
        with patch("monitoring.collection.timezone.now", return_value=publication_time):
            persist_page(channel, prepare_page([message]), channel.identifier[1:], message_id, publication_time, False)
        deliveries = Delivery.objects.filter(publication__source=channel, publication__message_id=message_id)
        deliveries.update(status=status, bot_message_id=message_id if status == Delivery.Status.SENT else None)
        return deliveries.get(user=self.owner)

    def test_stats_timeline_and_reposts_in_both_sources(self):
        self.record(1, post("R$ 470,00"), age=20)
        self.record(2, post("R$ 410,00"), age=15)
        self.record(3, post("R$ 410,00"), age=14)
        self.record(1, post("R$ 410,00"), source=1, age=13)
        self.record(4, post("R$ 410,00"), age=5)
        self.record(5, post("R$ 490,00"))
        self.record(5, post("R$ 490,00"))  # replayed Telegram message
        with self.assertNumQueries(1):
            product, = price_history(self.alert, self.now)
        series, = product["series"].values()
        self.assertEqual((series.minimum, series.latest, series.count), (41000, 49000, 4))
        self.assertEqual([cents for _, cents in series.points], [47000, 41000, 41000, 49000])
        self.assertEqual(Delivery.objects.filter(user=self.owner, status=Delivery.Status.SENT).count(), 6)
        self.client.force_login(self.owner)
        response = self.client.get(self.url())
        self.assertContains(response, "R$ 410,00")
        self.assertContains(response, "R$ 490,00")
        self.assertContains(response, "Já houve um preço menor")
        self.assertContains(response, "<polyline")
        self.assertContains(response, "Data, hora e preço")
        self.assertNotContains(response, URL)
        self.assertIn("no-store", response.headers["Cache-Control"])
        index = self.client.get(reverse("alerts:price_index"))
        self.assertContains(index, self.url())
        self.assertContains(index, 'aria-current="page">Histórico de preços')

    def test_history_navigation_is_available_without_observations(self):
        index = reverse("alerts:price_index")
        self.assertEqual(self.client.get(index).status_code, 302)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("alerts:dashboard")), index)
        self.assertContains(self.client.get(index), self.url())
        self.assertNotContains(self.client.get(index), self.url(self.other_alert))
        response = self.client.get(self.url())
        self.assertContains(response, "Ainda não há preços comparáveis")
        self.assertContains(response, "As observações começam na versão 0.6.0.")
        self.assertContains(response, index)

    def test_same_value_at_same_time_can_only_count_once(self):
        self.record(1, post("R$ 430,00"))
        self.record(2, post("R$ 430,00"))
        product, = price_history(self.alert, self.now)
        series, = product["series"].values()
        self.assertEqual(series.count, 1)

    def test_variants_and_terms_are_separate_and_show_the_selected_total(self):
        self.record(1, post("R$ 450,00"))
        self.record(2, post("R$ 420,00 no Pix"))
        self.record(3, post("R$ 390,00 no Pix\nCupom: SSD123"))
        self.record(4, post("R$ 380,00 no Pix\nCupom: SSD456"))
        self.record(5, post("R$ 410,00\nFrete: R$ 35,00\nCashback: R$ 15,00"))
        self.record(6, post("10x de R$ 49,00 sem juros"))
        self.record(7, post("R$ 280,00", title=TITLE.replace("1 TB", "2 TB"), url=URL.replace("1tb", "2tb")))
        products = price_history(self.alert, self.now)
        self.assertEqual(len(products), 2)
        product = next(product for product in products if product["title"] == TITLE)
        self.assertEqual({s.condition: s.minimum for s in product["series"].values()}, {
            "Sem condição identificada": 41000, "Pix": 42000, "Pix · Cupom SSD123": 39000,
            "Pix · Cupom SSD456": 38000, "Parcelado · 10× · Sem juros": 49000,
        })

    def test_ineligible_history_stays_outside_the_series(self):
        self.record(1, post("R$ 300,00"), age=91 * 24)
        self.record(2, post("R$ 310,00"), protected=True)
        self.record(3, post("R$ 330,00"), status=Delivery.Status.UNCERTAIN)
        hidden = self.record(4, post("R$ 340,00"))
        Delivery.objects.filter(pk=hidden.pk).update(hidden_at=self.now)
        old = self.record(5, post("R$ 370,00"))
        AlertMatch.objects.filter(delivery=old).update(history_product=None)
        self.record(6, post("R$ 385,00") + "\nMouse Logitech G203 Black\nR$ 100,00")
        self.record(1, post("R$ 395,00"), source=1)
        self.assertIsNone(AlertMatch.objects.get(alert=self.alert, delivery__publication__message_id=2).history_product)
        self.assertEqual(AlertMatch.objects.get(alert=self.alert, delivery=old).offer_details["title"], TITLE)
        TelegramSource.objects.filter(pk=self.sources[1].pk).update(is_authorized=False)
        self.client.force_login(self.owner)
        response = self.client.get(self.url())
        self.assertContains(response, "Ainda não há preços comparáveis")
        self.assertNotContains(response, TITLE)

    def test_access_is_scoped_to_alert_and_delivery_owner(self):
        self.record(1, post("R$ 500,00"))
        self.assertEqual(self.client.get(self.url()).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url(self.other_alert)).status_code, 404)
        self.assertEqual(self.client.post(self.url()).status_code, 405)
        self.assertContains(self.client.get(reverse("alerts:dashboard")), self.url())
        # Even an inconsistent cross-account match must not be disclosed.
        AlertMatch.objects.filter(alert=self.alert).delete()
        AlertMatch.objects.filter(alert=self.other_alert).update(alert=self.alert)
        self.assertContains(self.client.get(self.url()), "Ainda não há preços comparáveis")

    def test_rename_pause_and_delete_follow_the_alert_id(self):
        delivery = self.record(1, post("R$ 480,00"))
        self.client.force_login(self.owner)
        url = self.url()
        self.alert.name = "Novo nome"
        self.alert.is_active = False
        self.alert.save()
        response = self.client.get(url)
        self.assertContains(response, "Novo nome")
        self.assertContains(response, "R$ 480,00")
        self.alert.delete()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertIsNone(delivery.matches.get().alert_id)
