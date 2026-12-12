from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from alerts.models import Alert
from monitoring.matching import OfferMatches, evaluate_offer
from monitoring.notifications import format_notification
from monitoring.price_display import present_price
from monitoring.prices import interpret_offers


class ContextualPriceTests(SimpleTestCase):
    def test_requested_examples(self):
        for text, expected, state in (
            ("De R$ 1.500 por R$ 999", 99900, "identified"),
            ("R$ 1.000 à vista ou R$ 1.200 parcelado", 100000, "identified"),
            ("R$ 439,99 no Pix ou 10x de R$ 45", 43999, "identified"),
            ("10x de R$ 45", 45000, "identified"),
            ("12x de R$ 99,90", 119880, "identified"),
            ("R$ 899 já com cupom aplicado", 89900, "identified"),
            ("R$ 999 com cupom de R$ 50", 99900, "identified"),
            ("R$ 1.299 com R$ 100 de cashback", 129900, "identified"),
            ("R$ 999 + R$ 30 de frete", 99900, "identified"),
            ("Cupom de R$ 50 em compras acima de R$ 300", None, "unknown"),
            ("Até 70% OFF", None, "unknown"),
            ("Por 439,99 no PIX", 43999, "identified"),
            ("R$ 1.899", 189900, "identified"),
            ("Notebook ASUS TUF\n💴 R$ 4599 no PIX com cupom: ASUS500 no app", 459900, "identified"),
            ("10x R$ 189,90 s/ juros", 189900, "identified"),
            ("De: 2.499,00 | Por: 1.999,00", 199900, "identified"),
            ("De R$ 2.499\nPor R$ 1.999", 199900, "identified"),
            ("R$ 799,90 usando o cupom PROMO10", 79990, "identified"),
            ("A partir de R$ 99,90", None, "ambiguous"),
            ("R$ 199,90 cada", None, "ambiguous"),
            ("Leve 2 por R$ 150", None, "ambiguous"),
            ("R$ 100 de entrada + 10x de R$ 50", 60000, "identified"),
            ("R$ 0,00", 0, "identified"),
            ("Promoção é por 10 dias", None, "unknown"),
            ("Desconto de R$ 100", None, "unknown"),
            ("R$ 100 OFF", None, "unknown"),
            ("R$ 999,0", None, "ambiguous"),
            ("R$ 999.00", None, "ambiguous"),
            ("R$ -999", None, "ambiguous"),
            ("R$ 92.233.720.368.547.758,08", None, "ambiguous"),
            ("10x de R$ 92.233.720.368.547.758,07", None, "ambiguous"),
            ("121x de R$ 45", None, "ambiguous"),
            ("Notebook R$ 999 no Pix ou celular R$ 499 cartão", None, "ambiguous"),
            ("Notebook R$ 999 e celular 10x de R$ 45", None, "ambiguous"),
            ("R$ 1.000 parcelado ou 10x de R$ 100", 100000, "identified"),
            ("R$ 1.000 parcelado ou 10x de R$ 110", None, "ambiguous"),
            ("R$ 100 de entrada", None, "ambiguous"),
            ("R$ 100 de entrada e 10x de R$ 50", None, "ambiguous"),
        ):
            with self.subTest(text=text):
                decision = interpret_offers(text)[0].price
                self.assertEqual((decision.cents, decision.state), (expected, state))

    def test_preserves_payment_conditions_and_complements(self):
        price = interpret_offers("R$ 439,99 no Pix ou 10x de R$ 45 s/ juros")[0].price
        self.assertEqual((price.selected.method, price.selected.origin), ("pix", "explicit"))
        plan = price.alternatives[0]
        self.assertEqual((plan.cents, plan.quantity, plan.installment_cents, plan.origin, plan.interest),
                         (45000, 10, 4500, "calculated", "free"))
        entry = interpret_offers("R$ 100 de entrada + 10x de R$ 50")[0].price.selected
        self.assertEqual((entry.down_payment, entry.interest), (10000, ""))
        self.assertEqual(interpret_offers("Boleto: 999,90")[0].price.selected.method, "boleto")
        self.assertEqual(interpret_offers("Cartão: R$ 999")[0].price.selected.method, "card")
        self.assertEqual(interpret_offers("R$ 999 parcelado sem juros")[0].price.selected.interest, "free")
        price = interpret_offers("R$ 799,90 usando o cupom PROMO10")[0].price
        self.assertEqual((price.selected.coupon, price.coupon_code), (True, "PROMO10"))
        pix_coupon = interpret_offers("R$ 799,90 no Pix, usando o cupom PROMO10")[0].price
        self.assertEqual((pix_coupon.selected.method, pix_coupon.selected.coupon), ("pix", True))
        price = interpret_offers("R$ 999 com cupom de R$ 50 + R$ 30 de frete")[0].price
        self.assertEqual((price.cents, price.coupon_value, price.freight), (99900, 5000, 3000))
        self.assertEqual(interpret_offers("Cupom de R$ 50 em compras acima de R$ 300")[0].price.minimum, 30000)
        self.assertEqual(interpret_offers("R$ 1.299 com R$ 100 de cashback")[0].price.cashback, 10000)
        self.assertEqual(interpret_offers("De: 2.499,00 | Por: 1.999,00")[0].price.previous, 249900)

    def test_association_and_price_cap_parity(self):
        text = "Notebook SSD 1TB R$ 999 no Pix\nCelular OLED R$ 499 no cartão"
        prepared = OfferMatches.prepare(text, flexible=True)
        for label, cap, accepts, expected, matches in (
            ("Notebook|SSD 1 TB", 99900, False, 99900, True),
            ("Notebook|SSD 1 TB", 99899, True, 99900, False),
            ("Celular|OLED", 49900, False, 49900, True),
            ("Notebook|OLED", 200000, True, None, False),
        ):
            with self.subTest(label=label, cap=cap):
                rule = Alert(required_terms=label, max_price_cents=cap, allow_unconfirmed_price=accepts).to_filter()
                result, decision = evaluate_offer(rule, text)
                self.assertEqual(decision.cents, expected)
                self.assertEqual(result.matched, matches)
                self.assertEqual(prepared.match(rule) is not None, matches)

    def test_price_detaches_from_a_previous_unpriced_product_heading(self):
        text = "Notebook SSD 1TB\n32 Polegadas TV\nR$ 499 no cartão"
        rule = Alert(required_terms="Notebook", max_price_cents=50000).to_filter()
        evaluation, decision = evaluate_offer(rule, text)
        self.assertFalse(evaluation.matched)
        self.assertEqual(decision.state, "unknown")

    def test_unknown_and_ambiguous_do_not_pass_the_cap_without_opt_in(self):
        for sample in ("Celular consulte", "Celular R$ 450 cada", "Celular R$ 499 e R$ 999"):
            for opt_in in (False, True):
                rule = Alert(required_terms="Celular", max_price_cents=0, allow_unconfirmed_price=opt_in).to_filter()
                prepared = OfferMatches.prepare(sample, flexible=True)
                matched = prepared.match(rule)
                self.assertEqual(matched is not None, opt_in)
                self.assertEqual(evaluate_offer(rule, sample)[0].matched, opt_in)
                if matched:
                    self.assertTrue(matched.cap_unverified)
                    self.assertIsNone(matched.cents)

    def test_unsafe_commercial_context_does_not_promote_supplement(self):
        for text in ("Notebook preço inicial R$ 500", "Notebook por R$ 999 a R$ 1.200", "Notebook R$ 900 + frete"):
            with self.subTest(text=text):
                if "frete" in text:
                    self.assertEqual(interpret_offers(text)[0].price.cents, 90000)
                else:
                    self.assertIsNone(interpret_offers(text)[0].price.cents)

    def test_layout_characters_and_parcel_variants(self):
        for line in (
            "R$ 2.050 (ou 12x de R$195)",
            "R$2.050 (ou 12X de R$ 195)",
            "R$\u00a02.050 (ou 12× de R$\u202f195)",
            "🔥 R$ 2.050 (ou 12x de R$195)",
            "R$ 2.050 🔥 (ou 12x de R$195) ✅",
            "R$\u200b2.050 (ou 12x de R$\u2066195\u2069)",
            "R$ 2.050 | (ou 12x de R$195)",
        ):
            with self.subTest(line=line):
                offer = interpret_offers(f"Samsung Windfree\n\u200b\n{line}")[0]
                self.assertEqual(offer.price.cents, 205000)
                self.assertEqual(offer.price.alternatives[0].cents, 234000)

    def test_decorated_metadata_preserves_distinct_products(self):
        sample = (
            "Notebook SSD\n🔥 R$ 2.500\n🏷 Cupom: NOTE10\n"
            "#promo #notebook\n🛒 Compre aqui: https://example.test/R$12\n"
            "🔥 Celular OLED\n💰 R$ 499\n🎟 Cupom: OLED20"
        )
        prepared = OfferMatches.prepare(sample, flexible=True)
        notebook = Alert(required_terms="Notebook", max_price_cents=230000).to_filter()
        phone = Alert(required_terms="Celular|OLED", max_price_cents=50000).to_filter()
        mixed = Alert(required_terms="Notebook|OLED", max_price_cents=50000).to_filter()
        self.assertIsNone(prepared.match(notebook))
        self.assertEqual(evaluate_offer(notebook, sample)[1].cents, 250000)
        self.assertEqual(prepared.match(phone).coupon_code, "OLED20")
        self.assertEqual(prepared.match(phone).cents, 49900)
        self.assertIsNone(prepared.match(mixed))

    def test_decorations_do_not_hide_invalid_or_conditional_amounts(self):
        for price in ("R$ 1\u200b999", "R$ 1.\u200b999", "R$ 1🔥999", "R$ ➖999",
                      "R$ 999 🔥 cada", "R$ 999, 🔥50", "R$ 1\u00a0999"):
            with self.subTest(price=price):
                self.assertIsNone(interpret_offers(price)[0].price.cents)

    def test_total_price_and_installment_quantity_are_distinct(self):
        for text, cents, quantity, installment, maximum, interest, origin in (
            ("R$ 844,00 em 9x sem juros", 84400, 9, None, False, "free", "explicit"),
            ("R$ 844,00 em até 9x", 84400, 9, None, True, "", "explicit"),
            ("R$ 844,00 parcelado", 84400, None, None, False, "", "explicit"),
            ("R$ 844,00 em 9 parcelas", 84400, 9, None, False, "", "explicit"),
            ("R$ 844,00 — 9x sem juros", 84400, 9, None, False, "free", "explicit"),
            ("9x de R$ 844,00", 759600, 9, 84400, False, "", "calculated"),
            ("R$ 844,00 ou 9x de R$ 100,00", 84400, None, None, False, "", "explicit"),
        ):
            with self.subTest(text=text):
                decision = interpret_offers(text)[0].price
                self.assertEqual(decision.state, "identified")
                option = decision.selected
                self.assertEqual((option.cents, option.quantity, option.installment_cents,
                                  option.quantity_is_max, option.interest, option.origin),
                                 (cents, quantity, installment, maximum, interest, origin))
                if " ou " in text:
                    self.assertEqual(decision.alternatives[0].cents, 90000)
        for text in ("Apenas 9x sem juros", "Cupom de R$ 100 + 1729 moedas"):
            with self.subTest(text=text):
                decision = interpret_offers(text)[0].price
                self.assertEqual(decision.state, "unknown")
                self.assertIsNone(decision.cents)
                self.assertFalse(decision.coupon_code)
        self.assertEqual(decision.coupon_value, 10000)

    def test_reported_installment_without_amount_displays_without_guessing(self):
        for text, expected in (
            ("R$ 844,00 em até 9x", "Até 9×"),
            ("R$ 844,00 — 9x sem juros", "9× sem juros"),
        ):
            with self.subTest(text=text):
                snapshot = interpret_offers(text)[0].price.snapshot()
                for telegram in (False, True):
                    price = present_price(snapshot, telegram=telegram)
                    self.assertEqual(price["headline"], "R$ 844,00")
                    self.assertEqual(price["details"], ["Parcelado", expected])
        crossed = interpret_offers("R$ 844,00 no Pix ou R$ 900,00 em 9x")[0].price.snapshot()
        self.assertIn("Total divulgado: R$ 900,00", present_price(crossed, telegram=True)["details"])

    def test_installment_words_do_not_erase_ambiguity(self):
        for text in ("R$ 844,00 — 900", "Desde R$ 844,00 em 9x", "R$ 844,00 em 0x",
                     "R$ 844,00 em 121x", "R$ 900 em 10x ou 9x de R$ 100"):
            with self.subTest(text=text):
                self.assertEqual(interpret_offers(text)[0].price.state, "ambiguous")

    def test_installment_offer_and_block_selection(self):
        path = Path(__file__).parent / "fixtures/installment-offer.txt"
        text = path.read_text()
        self.assertIn("🇧🇷\xa0Do Brasil", text)
        offer, = interpret_offers(text)
        self.assertEqual(offer.price.cents, 84400)
        self.assertEqual(offer.price.coupon_code, "EXEMPLO1 ou EXEMPLO2 + EXTRA5")
        self.assertIsNone(offer.price.selected.installment_cents)
        self.assertNotIn("Grupo de Ofertas", offer.text)
        for caption in (False, True):
            message = format_notification(
                "Canal de Exemplo", SimpleNamespace(message_id=101, price_cents=None),
                matches=[SimpleNamespace(name="SSD", price_decision=offer.price.snapshot())], caption=caption,
            )
            self.assertIn("<b>R$ 844,00</b>", message.text)
            self.assertIn("9× sem juros", message.text)
            self.assertIn("<code>EXEMPLO1 ou EXEMPLO2 + EXTRA5</code>", message.text)
            self.assertNotIn("1729", message.text)
            self.assertNotIn("9× de", message.text)
        promo_rule = Alert(required_terms="Grupo de Ofertas").to_filter()
        self.assertIsNone(OfferMatches.prepare(text, flexible=True).match(promo_rule))
        self.assertFalse(evaluate_offer(promo_rule, text)[0].matched)
        only_footer = "⚡️ Grupo de Ofertas - informática!\nhttps://t.me/example"
        self.assertIsNone(OfferMatches.prepare(only_footer, flexible=True).match(promo_rule))

    def test_instructions_and_metadata_keep_product_price_boundaries(self):
        text = ("Notebook SSD\nEspecificações: 16 GB RAM\n"
                "- Após abrir o link, selecione a entrega nacional\n"
                "Celular OLED\n✅ Link APP: https://example.test/R$20\n"
                "💵 R$ 844,00 em 9x sem juros\n"
                "🎟 Cupom: CEL10 + 1729 Moedas\n"
                "⚡️ Grupo de Ofertas - Informática!\nhttps://t.me/example")
        offers = interpret_offers(text)
        self.assertEqual([offer.price.cents for offer in offers], [None, 84400])
        self.assertFalse(offers[0].price.coupon_code)
        self.assertEqual(offers[1].price.coupon_code, "CEL10")
        for term, expected in (("Notebook", None), ("Celular", 84400), ("Notebook|OLED", None)):
            with self.subTest(term=term):
                rule = Alert(required_terms=term, max_price_cents=84400).to_filter()
                self.assertEqual(evaluate_offer(rule, text)[1].cents, expected)
                self.assertEqual(OfferMatches.prepare(text, flexible=True).match(rule) is not None, expected is not None)

    def test_link_does_not_bind_a_later_price_without_a_product(self):
        text = ("Notebook SSD\nR$ 2.500 no Pix\nhttps://example.test/notebook\n"
                "🎟 Cupom: NOTE10\nR$ 499 no cartão\nhttps://example.test/other")
        rule = Alert(required_terms="Notebook", max_price_cents=50000).to_filter()
        prepared = OfferMatches.prepare(text, flexible=True)
        self.assertEqual(prepared.select(rule)[1].cents, 250000)
        self.assertEqual(prepared.select(rule)[1].coupon_code, "NOTE10")
        self.assertIsNone(prepared.match(rule))
