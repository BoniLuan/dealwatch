from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from monitoring.bot import DeliveryResult, TelegramBot
from monitoring.collection import persist_page, prepare_page
from monitoring.deduplication import WINDOW, earlier_delivery
from monitoring.delivery import claim_next, finish_delivery, maintain, send_claimed, start_worker
from monitoring.integrated import db_call
from monitoring.matching import assess_offer
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState
from monitoring.notifications import CAPTION_LIMIT, _length, format_notification
from monitoring.offer_quality import link_kind
from monitoring.prices import interpret_offers
from monitoring.worker import RETENTION

SHOP = "https://shop.example.com/loja-a/produto/ssd-family?affiliate=PARTNER-25&utm_campaign=Beta;fixture"
ITEM = f"🔥 SSD Kingston NV2 1 TB NVMe\nR$ 439,99 no Pix\nVendido por: Loja A\nLink do produto: {SHOP}"
ASUS = "Notebook ASUS TUF\n💴 R$ 4599 no PIX com cupom: ASUS500 no app"


class ProductIdentificationTests(SimpleTestCase):
    def test_titles_and_prices_of_existing_real_regressions(self):
        samsung = (
            "Ar Condicionado Samsung Windfree Ai Pro 12.000 Btus Inverter Frio\n\u200b\n"
            "🔥 R$ 2.050 (ou 12x de R$195)\n🏷 Cupom: EXEMPLO20\n\u200b\n"
            "🛒 Compre aqui: https://meli.la/synthetic-short-link"
        )
        installment_offer = (Path(settings.BASE_DIR) / "monitoring/tests/fixtures/installment-offer.txt").read_text()
        for text, title, cents, url in (
            (samsung, samsung.splitlines()[0], 205000, "https://meli.la/synthetic-short-link"),
            (ASUS, "Notebook ASUS TUF", 459900, ""),
            (installment_offer, "SSD Fanxiang S790E 1TB NVMe Leitura 7100 MB/s PCIe 4.0", 84400, ""),
        ):
            with self.subTest(title=title):
                offer = interpret_offers(text)[0]
                self.assertEqual((offer.quality.title, offer.price.cents, offer.quality.commercial_url), (title, cents, url))
                self.assertIsNone(offer.signature)
        self.assertEqual({kind for kind, _ in interpret_offers(installment_offer)[0].quality.links}, {"app", "short"})

    def test_only_allowed_url_shapes_and_exact_affiliate_parameters(self):
        offer = interpret_offers(ITEM)[0]
        self.assertEqual(offer.quality.commercial_url, SHOP)
        self.assertTrue(offer.signature)
        self.assertEqual(offer.quality.links, (("product", SHOP),))
        for bad in (
            "javascript:alert(1)", "http://shop.example.com/produto/ssd",
            "https://shop.example.com@evil.example.com/produto/ssd", "https://127.0.0.1/produto/ssd",
            "https://shop.internal/produto/ssd", "https://t.me/produTo/deal",
            "https://instagram.com/p/ssd", "https://shop.example.com/", "https://shop.example.com/loja/a",
            "https://shop.example.com/p/ssd?access_token=secret-a", "https://shop.example.com/p/ssd?redirect=x",
            "https://shop.example.com:8443/p/ssd", "https://shop.example.com/p/ss%00d",
            "https://shop.example.com/p/ss%zzd", "https://bit.ly/fixture"
        ):
            with self.subTest(url=bad):
                self.assertFalse(link_kind(bad, "compre aqui"))
        self.assertEqual(link_kind("https://amzn.to/example", "link app"), "app")
        self.assertFalse(link_kind("https://amzn.to/example", ""))
        self.assertFalse(link_kind(SHOP, "loja"))
        self.assertFalse(interpret_offers(ITEM.replace("Link do produto:", "Loja:"))[0].quality.commercial_url)

    def test_reliable_detail_continues_title_but_other_products_form_separate_blocks(self):
        second = "Notebook ASUS TUF F15\n16 GB RAM\nR$ 4.599 no Pix\nhttps://store.example.com/p/asus-123"
        text = ITEM + "\n\n" + second + "\nGrupo de Ofertas\nhttps://t.me/somewhere"
        left, right = interpret_offers(text)
        self.assertEqual(left.quality.title, "SSD Kingston NV2 1 TB NVMe")
        self.assertEqual(right.quality.title, "Notebook ASUS TUF F15 16 GB RAM")
        self.assertEqual(right.quality.commercial_url, "https://store.example.com/p/asus-123")
        for term, title in (("Kingston", left.quality.title), ("ASUS", right.quality.title)):
            rule = Alert(required_terms=term).to_filter()
            self.assertEqual(assess_offer(rule, text)[2].quality.title, title)
        self.assertIsNone(assess_offer(Alert(alternative_terms="Kingston|ASUS").to_filter(), text)[2])

    def test_omits_generic_or_sensitive_titles_and_promotional_links(self):
        self.assertFalse(interpret_offers("Promoção imperdível hoje\nR$ 299 no Pix")[0].quality.title)
        self.assertFalse(interpret_offers("Notebook Asus senha: segredofalso\nR$ 299")[0].quality.title)
        item = "SSD Kingston NV2 1 TB\nR$ 439,99\nGrupo de Ofertas - Computadores\nhttps://meli.la/promo"
        self.assertFalse(interpret_offers(item)[0].quality.commercial_url)

    def test_signature_changes_with_variant_cash_seller_store_and_commercial_terms(self):
        original = interpret_offers(ITEM)[0].signature
        for edit in (
            ITEM.replace("1 TB", "2 TB"), ITEM.replace("439,99", "409,99"),
            ITEM.replace("no Pix", "no cartão"), ITEM.replace("Loja A", "Loja B"),
            ITEM.replace("shop.example.com", "store.example.com"),
            ITEM.replace("Link do produto:", "Cupom: SSD10\nLink do produto:"),
            ITEM.replace("Beta;fixture", "Other;fixture"), ITEM.replace("Pix", "Pix\nFrete R$ 20"),
        ):
            with self.subTest(text=edit):
                self.assertNotEqual(interpret_offers(edit)[0].signature, original)
        self.assertIsNone(interpret_offers(ITEM.replace(SHOP, "https://amzn.to/ShortExample"))[0].signature)

    @override_settings(DEALWATCH_PUBLIC_URL="https://dealwatch.example.test/")
    def test_telegram_title_is_escaped_and_price_details_keep_priority(self):
        offer = interpret_offers(ITEM)[0]
        snapshot = offer.quality.snapshot(True)
        snapshot["title"] += " & <b>v2</b>"
        publication = SimpleNamespace(message_id=33, price_cents=None, source=SimpleNamespace(
            is_active=True, is_authorized=True, media_unprotected=True, allow_commercial_links=True,
        ))
        match = SimpleNamespace(name="Um alerta", price_decision=offer.price.snapshot(), offer_details=snapshot)
        message = format_notification("Example", publication, "https://t.me/source/33", matches=[match], caption=True)
        self.assertIn("📦 <b>Produto:</b> SSD Kingston", message.text)
        self.assertIn("&amp; &lt;b&gt;v2&lt;/b&gt;", message.text)
        self.assertIn("<b>R$ 439,99</b>", message.text)
        self.assertLessEqual(_length(message.text), CAPTION_LIMIT)
        rows = TelegramBot._html(44, message)["reply_markup"]["inline_keyboard"]
        self.assertEqual(rows[0], [{"text": "Ver oferta", "url": SHOP}])
        self.assertEqual([button["text"] for button in rows[1]], ["Ver publicação", "Abrir DealWatch"])
        other = SimpleNamespace(**vars(match))
        other.offer_details = {**snapshot, "url": "https://store.example.com/p/other"}
        both = format_notification("Example", publication, matches=[match, other])
        self.assertNotIn("Ver oferta", [label for label, _ in both.buttons])


class CrossSourceDeliveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = get_user_model().objects.create_user("quality-alice")
        cls.bob = get_user_model().objects.create_user("quality-bob")
        cls.now = timezone.now()
        start_worker(99, cls.now)
        for index, user in enumerate((cls.alice, cls.bob), 1):
            TelegramLink.objects.create(user=user, chat_id=index, linked_at=cls.now)
        cls.source_a, cls.source_b = [
            TelegramSource.objects.create(
                name=f"Source {index}", identifier=f"@quality_{index}", is_authorized=True,
                peer_id=-1001234000 - index, cursor=0, allow_public_links=True, media_unprotected=True,
            )
            for index in (1, 2)
        ]
        Alert.objects.create(owner=cls.alice, name="NVMe esperado", required_terms="Kingston")

    def record(self, source, number, text=ITEM, *, when=None, protected=False):
        source.refresh_from_db()
        message = SimpleNamespace(id=number, date=when or timezone.now(), message=text, noforwards=protected)
        persist_page(source, prepare_page([message]), source.identifier[1:], number, timezone.now(), False)
        return CollectedPublication.objects.get(source=source, message_id=number)

    def send_next(self):
        claim = claim_next(timezone.now())
        self.assertIsNotNone(claim)
        finish_delivery(claim[0], DeliveryResult(Delivery.Status.SENT, 123), timezone.now())
        return claim

    def test_observation_records_hidden_prior_confirmation_but_sends(self):
        first = self.record(self.source_a, 1)
        self.send_next()
        Delivery.objects.filter(publication=first).update(hidden_at=timezone.now())
        second = self.record(self.source_b, 2)
        self.send_next()
        duplicate = Delivery.objects.get(publication=second)
        self.assertEqual(duplicate.duplicate_of_id, Delivery.objects.get(publication=first).pk)
        self.assertEqual(duplicate.status, Delivery.Status.SENT)

    @override_settings(DEALWATCH_CROSS_SOURCE_DEDUPE="suppress")
    def test_suppression_is_independent_for_recipient_without_prior_send(self):
        first = self.record(self.source_a, 1)
        self.send_next()
        Alert.objects.create(owner=self.bob, name="Meu Kingston", required_terms="Kingston")
        second = self.record(self.source_b, 2)
        self.assertIsNone(claim_next(timezone.now()))
        self.send_next()
        alice = Delivery.objects.get(publication=second, user=self.alice)
        bob = Delivery.objects.get(publication=second, user=self.bob)
        self.assertEqual((alice.status, alice.reason), (Delivery.Status.SUPPRESSED, "cross_source_duplicate"))
        self.assertEqual(alice.duplicate_of_id, Delivery.objects.get(publication=first).pk)
        self.assertEqual(bob.status, Delivery.Status.SENT)
        self.assertIsNone(bob.duplicate_of_id)

    @override_settings(DEALWATCH_CROSS_SOURCE_DEDUPE="off")
    def test_off_skips_cross_source_comparison(self):
        self.record(self.source_a, 1)
        self.send_next()
        second = self.record(self.source_b, 2)
        self.send_next()
        self.assertIsNone(Delivery.objects.get(publication=second).duplicate_of_id)

    @override_settings(DEALWATCH_CROSS_SOURCE_DEDUPE="suppress")
    def test_only_confirmed_other_source_delivery_within_window_qualifies(self):
        first = self.record(self.source_a, 1)
        second = self.record(self.source_b, 2)
        a, b = [Delivery.objects.select_related("publication").get(publication=post) for post in (first, second)]
        now = timezone.now()
        for status in (Delivery.Status.PENDING, Delivery.Status.SENDING, Delivery.Status.FAILED,
                       Delivery.Status.UNCERTAIN, Delivery.Status.SUPPRESSED):
            Delivery.objects.filter(pk=a.pk).update(status=status, updated_at=now)
            self.assertIsNone(earlier_delivery(b, now))
        Delivery.objects.filter(pk=a.pk).update(status=Delivery.Status.SENT, updated_at=now)
        self.assertIsNone(earlier_delivery(b, now))
        Delivery.objects.filter(pk=a.pk).update(bot_message_id=590, updated_at=now - WINDOW - timedelta(seconds=1))
        self.assertIsNone(earlier_delivery(b, now))
        Delivery.objects.filter(pk=a.pk).update(updated_at=now - WINDOW)
        self.assertEqual(earlier_delivery(b, now), a.pk)
        CollectedPublication.objects.filter(pk=first.pk).update(published_at=second.published_at - WINDOW - timedelta(seconds=1))
        self.assertIsNone(earlier_delivery(b, now))
        CollectedPublication.objects.filter(pk=first.pk).update(source=self.source_b, published_at=second.published_at)
        self.assertIsNone(earlier_delivery(b, now))

    @override_settings(DEALWATCH_CROSS_SOURCE_DEDUPE="suppress")
    def test_price_seller_and_installment_differences_still_send(self):
        self.record(self.source_a, 1)
        self.send_next()
        for index, text in enumerate((
            ITEM.replace("439,99", "409,99"),
            ITEM.replace("Loja A", "Loja B"),
            ITEM.replace("no Pix", "em 9x sem juros"),
        ), 2):
            post = self.record(self.source_b, index, text)
            self.send_next()
            self.assertIsNone(Delivery.objects.get(publication=post).duplicate_of_id)

    def test_permission_and_protection_gate_persistence_and_live_rendering(self):
        first = self.record(self.source_a, 1)
        match = AlertMatch.objects.get(delivery__publication=first)
        self.assertEqual(match.offer_details, {"version": 1, "title": "SSD Kingston NV2 1 TB NVMe"})
        self.assertIsNotNone(match.delivery.offer_signature)
        self.client.force_login(self.alice)
        history = reverse("monitoring:history")
        self.assertContains(self.client.get(history), match.offer_details["title"])
        self.assertNotContains(self.client.get(history), "Ver oferta")
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get(history), match.offer_details["title"])
        self.client.force_login(self.alice)
        TelegramSource.objects.filter(pk=self.source_a.pk).update(allow_commercial_links=True)
        second = self.record(self.source_a, 2)
        second_match = AlertMatch.objects.get(delivery__publication=second)
        self.assertEqual(second_match.offer_details["url"], SHOP)
        self.assertContains(self.client.get(history), "Ver oferta")
        self.assertContains(self.client.get(history), "affiliate=PARTNER-25&amp;utm_campaign=Beta;fixture")
        protected = self.record(self.source_a, 3, protected=True)
        self.assertIsNone(AlertMatch.objects.get(delivery__publication=protected).offer_details)
        TelegramSource.objects.filter(pk=self.source_a.pk).update(allow_commercial_links=False)
        self.assertNotContains(self.client.get(history), "Ver oferta")

    def test_removal_of_authorization_before_dispatch_rebuilds_the_buttons(self):
        TelegramSource.objects.filter(pk=self.source_a.pk).update(allow_commercial_links=True)
        self.record(self.source_a, 1)
        claim = claim_next(timezone.now())
        self.assertEqual(claim[2].offer_button_count, 1)
        TelegramSource.objects.filter(pk=self.source_a.pk).update(allow_commercial_links=False)
        bot = Mock()
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, 42)
        async_to_sync(send_claimed)(bot, db_call, claim)
        self.assertEqual(bot.send.call_args.args[1].offer_button_count, 0)

    def test_replay_nomatch_recipient_diagnostics_and_expiration(self):
        unmatched = self.record(self.source_a, 1, ASUS)
        self.record(self.source_a, 1, ASUS)
        self.assertEqual(WorkerState.objects.get().replayed_publications, 1)
        self.assertEqual(unmatched.match_outcome, CollectedPublication.MatchOutcome.NO_MATCH)
        TelegramLink.objects.filter(user=self.alice).delete()
        no_recipient = self.record(self.source_a, 2)
        self.assertEqual(no_recipient.match_outcome, CollectedPublication.MatchOutcome.NO_RECIPIENT)
        self.assertFalse(Delivery.objects.exists())
        TelegramLink.objects.create(user=self.alice, chat_id=11, linked_at=timezone.now())
        matched = self.record(self.source_a, 3)
        self.send_next()
        self.assertEqual(matched.match_outcome, CollectedPublication.MatchOutcome.DELIVERY)
        CollectedPublication.objects.update(published_at=timezone.now() - RETENTION - timedelta(days=1))
        maintain(timezone.now())
        self.assertFalse(CollectedPublication.objects.exists())
        self.assertFalse(AlertMatch.objects.exists())
        self.assertFalse(Delivery.objects.exists())

    def test_signature_lookup_uses_recipient_index(self):
        first = self.record(self.source_a, 1)
        self.send_next()
        second = self.record(self.source_b, 2)
        found = Delivery.objects.select_related("publication").get(publication=second)
        expected = Delivery.objects.values_list("pk", flat=True).get(publication=first)
        with connection.execute_wrapper(lambda execute, sql, params, many, context: self._explain(execute, sql, params, many, context)):
            self.assertEqual(earlier_delivery(found, timezone.now()), expected)

    def _explain(self, execute, sql, params, many, context):
        if "offer_signature" in sql:
            cursor = context["cursor"]
            execute("EXPLAIN QUERY PLAN " + sql, params, False, context)
            self.assertIn("monitoring_offer_lookup", str(cursor.fetchall()))
        return execute(sql, params, many, context)
