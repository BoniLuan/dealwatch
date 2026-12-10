from django.test import SimpleTestCase

from monitoring.filters import DealFilter, extract_price, normalize, parse_brl_amount, parse_terms


class FilterTests(SimpleTestCase):
    def test_required_terms_all_match(self):
        rule = DealFilter(required=parse_terms("split|inverter"))
        self.assertTrue(rule.matches("Split Inverter", None))
        self.assertFalse(rule.matches("Split convencional", None))

    def test_alternative_terms_any_match(self):
        rule = DealFilter(alternatives=parse_terms("g-síde|windfree"))
        self.assertTrue(rule.matches("G-Side Auto", None))
        self.assertTrue(rule.matches("Samsung WindFree", None))
        self.assertFalse(rule.matches("Gree convencional", None))

    def test_excluded_terms_override_required_terms(self):
        rule = DealFilter(required=("split",), excluded=("usado",))
        self.assertFalse(rule.matches("Split Usado", None))
        self.assertTrue(rule.matches("Split Novo", None))

    def test_normalization_and_word_boundaries(self):
        self.assertEqual(normalize("PROMOÇÃO: ciclo Frío!"), "promocao ciclo frio")
        rule = DealFilter(required=parse_terms("Frío"))
        self.assertTrue(rule.matches("CICLO FRIO", None))
        self.assertFalse(rule.matches("resfriou", None))

    def test_brazilian_price_formats(self):
        cases = {
            "R$ 1.999,90 no Pix": 199990,
            "Oferta r$1999": 199900,
            "por R$ 1.950": 195000,
            "R$ 99,90": 9990,
            "R$ 999.00": None,
            "R$ 1,999.90": None,
            "R$ 1,9": None,
            "R$ 9999999999999999999": None,
        }
        for text, cents in cases.items():
            with self.subTest(text=text):
                self.assertEqual(extract_price(text), cents)
        self.assertEqual(parse_brl_amount("1.999,90"), 199990)

    def test_missing_or_ambiguous_price(self):
        for text in (
            "Consulte o preço", "R$ 1.999 Pix ou R$ 2.099 cartão",
            "A partir de R$ 1.700", "Frete: R$ 30,00",
            "Cupom de R$ 70", "R$ 1800 + frete", "R$ 1800 a R$ 2000",
        ):
            with self.subTest(text=text):
                self.assertIsNone(extract_price(text))

    def test_total_and_supported_installments(self):
        for text in (
            "10x de R$ 199,90", "12 vezes de R$ 199,90", "R$ 99/mês",
            "12 parcelas de R$ 199,90",
        ):
            with self.subTest(text=text):
                self.assertIsNone(extract_price(text))
        self.assertEqual(extract_price("R$ 1.999 à vista\nou 12x de R$ 199,90"), 199900)

    def test_inclusive_price_cap(self):
        rule = DealFilter(required=("split",), max_price_cents=190000)
        for cents, matched in [(189999, True), (190000, True), (190001, False), (None, False)]:
            with self.subTest(cents=cents):
                self.assertIs(rule.matches("Split", cents), matched)
