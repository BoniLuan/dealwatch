from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from monitoring.collection import prepare_page
from monitoring.matching import OfferMatches
from monitoring.models import CollectedPublication, Delivery

from .forms import MAX_SAMPLE_LENGTH, AlertForm
from .models import Alert

FORM_TYPE = "application/x-www-form-urlencoded"


class AlertTesterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user("owner")
        other = users.create_user("other")
        cls.alert = Alert.objects.create(owner=cls.owner, name="Original", required_terms="notebook")
        cls.foreign = Alert.objects.create(owner=other, name="Privado", required_terms="segredo")

    def setUp(self):
        self.client.force_login(self.owner)
        self.url = reverse("alerts:test_rules")

    def send(self, url=None, client=None, **overrides):
        data = {
            "sample": "SPLÍT inverter para CICLO FRÍO. Novo por R$ 1.900,00.",
            "required_terms": "ciclo frio",
            "alternative_terms": "inverter|midea",
            "excluded_terms": "usado",
            "max_price": "1.900,00",
        }
        return (client or self.client).post(url or self.url, urlencode(data | overrides), content_type=FORM_TYPE)

    def test_explains_boundary_matches_and_price_equal_to_limit(self):
        response = self.send()
        result = response.context["evaluation"]
        self.assertTrue(result.matched)
        self.assertTrue(result.required)
        self.assertTrue(result.alternatives)
        self.assertTrue(result.excluded)
        self.assertTrue(result.price)
        self.assertEqual(result.found_terms, {"ciclo frio", "inverter"})
        self.assertContains(response, "Encontrados")
        self.assertContains(response, "Não encontrados")
        self.assertContains(response, "Preço identificado")
        self.assertContains(response, "1.900,00")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_groups_explain_missing_required_alternatives_and_negative_occurrence(self):
        cases = (
            ("split inverter frio R$ 1.899,00", "required", "ciclo frio", False),
            ("ciclo frio convencional R$ 1.899,00", "alternatives", "inverter", False),
            ("ciclo frio midea usado R$ 1.899,00", "excluded", "usado", True),
        )
        for text, field, term, found in cases:
            with self.subTest(field=field):
                evaluation = self.send(sample=text).context["evaluation"]
                self.assertFalse(evaluation.matched)
                self.assertIs(getattr(evaluation, field), False)
                self.assertEqual(term in evaluation.found_terms, found)

    def test_price_semantics_and_unconfigured_conditions(self):
        for sample, ceiling, passed, matched, display in (
            ("ciclo frio R$ 1.900,01", "1.900,00", False, False, "1.900,01"),
            ("ciclo frio 12x de R$ 199,00", "1.900,00", False, False, "2.388,00"),
            ("ciclo frio R$ 0,00", "0,00", True, True, "0,00"),
            ("ciclo frio R$ 0,01", "0,00", False, False, "0,01"),
            ("ciclo frio sem preço", "", None, True, ""),
        ):
            with self.subTest(sample=sample, ceiling=ceiling):
                response = self.send(sample=sample, max_price=ceiling, alternative_terms="", excluded_terms="")
                result = response.context["evaluation"]
                self.assertIs(result.price, passed)
                self.assertIs(result.alternatives, None)
                self.assertIs(result.excluded, None)
                self.assertEqual(result.matched, matched)
                self.assertEqual(response.context["price"], display)
                self.assertContains(response, "Não configurada")

    def test_parity_with_the_saved_alert_filter(self):
        for sample, amount, required, alternatives, negatives in (
            ("INVERTER, ciclo FRÍO R$ 50,00", "50,00", "ciclo frio", "", ""),
            ("split ciclo muito frio R$ 30,00", "50,00", "ciclo frio", "", ""),
            ("SPLÍT R$ 0,00", "0", "", "g-síde|split", "usado"),
            ("SPLÍT, usado R$ 0,00", "", "", "split", "usado"),
            ("...", "", "split", "", ""),
            ("mídéa R$ 33,00 e R$ 34,00", "35,00", "", "midea", ""),
        ):
            with self.subTest(sample=sample):
                config = {"required_terms": required, "alternative_terms": alternatives,
                          "excluded_terms": negatives, "max_price": amount}
                editor = AlertForm(config | {"name": "Meu alerta"})
                self.assertTrue(editor.is_valid(), editor.errors)
                rule = editor.save(commit=False).to_filter()
                detailed = self.send(sample=sample, **config).context["evaluation"]
                self.assertEqual(detailed.matched, OfferMatches.prepare(sample, flexible=rule.is_flexible).match(rule) is not None)

    def test_original_windfree_publication_in_tester_and_worker(self):
        sample = """Ar Condicionado Samsung Windfree Ai Pro 12.000 Btus Inverter Frio
​
🔥 R$ 2.050 (ou 12x de R$195)
🏷 Cupom: EXEMPLO20
​
🛒 Compre aqui: https://meli.la/synthetic-short-link"""
        self.assertEqual(sample.count("\u200b"), 2)
        for term in ("arcondicionado", "ar-condicionado", "ar condicionado"):
            with self.subTest(term=term):
                required = term + "|Samsung Windfree AI Pro"
                alert = Alert.objects.create(
                    owner=self.owner, name="Windfree", required_terms=required,
                    max_price_cents=230000, allow_unconfirmed_price=False,
                )
                response = self.send(
                    sample=sample, required_terms=required, alternative_terms="", excluded_terms="",
                    max_price="2.300,00", match_mode="flexible",
                )
                self.assertTrue(response.context["evaluation"].matched)
                self.assertEqual(response.context["price"], "2.050,00")
                self.assertContains(response, "2.340,00")
                self.assertContains(response, "EXEMPLO20")
                self.assertContains(response, "Ar Condicionado Samsung Windfree Ai Pro 12.000 Btus Inverter Frio")
                self.assertContains(response, "Link comercial identificado")
                self.assertNotContains(response, "https://meli.la/synthetic-short-link")
                matches = prepare_page([SimpleNamespace(message=sample)])[0][2][self.owner.pk]
                matched = next(match for match in matches if match.alert == alert)
                self.assertEqual(matched.offer.quality.title, response.context["product_title"])
                decision = matched.price
                self.assertEqual(decision.cents, 205000)
                self.assertEqual(decision.coupon_code, "EXEMPLO20")
                self.assertEqual(decision.alternatives[0].cents, 234000)
                self.assertEqual(decision.alternatives[0].quantity, 12)
                self.assertEqual(decision.alternatives[0].installment_cents, 19500)
                self.assertFalse(decision.cap_unverified)

    def test_tjg_real_ad_price_cap_parity(self):
        sample = (Path(settings.BASE_DIR) / "monitoring/tests/fixtures/installment-offer.txt").read_text()
        alert = Alert.objects.create(
            owner=self.owner, name="SSD", required_terms="SSD Fanxiang|1 TB",
            max_price_cents=84400, allow_unconfirmed_price=False,
        )
        for cap, matched in ((84399, False), (84400, True), (84401, True)):
            with self.subTest(cap=cap):
                alert.max_price_cents = cap
                alert.save(update_fields=["max_price_cents"])
                response = self.send(
                    sample=sample, required_terms=alert.required_terms, alternative_terms="", excluded_terms="",
                    max_price=f"{cap // 100},{cap % 100:02d}", match_mode="flexible",
                )
                self.assertEqual(response.context["evaluation"].matched, matched)
                self.assertEqual(response.context["price"], "844,00")
                self.assertContains(response, "9× sem juros")
                self.assertContains(response, "EXEMPLO1 ou EXEMPLO2 + EXTRA5")
                decisions = prepare_page([SimpleNamespace(message=sample)])[0][2].get(self.owner.pk, [])
                self.assertEqual(bool(decisions), matched)
                if matched:
                    decision = decisions[0].price
                    self.assertEqual((decision.cents, decision.selected.quantity), (84400, 9))
                    self.assertFalse(decision.cap_unverified)
                    self.assertIsNone(decision.selected.installment_cents)

    def test_rejects_empty_sample_invalid_rules_and_input_limits(self):
        for changes in (
            {"sample": " \n "}, {"max_price": "999.99"},
            {"sample": " " * MAX_SAMPLE_LENGTH + "a"},
            {"required_terms": "a" * 2001},
            {"required_terms": " ", "alternative_terms": "—"},
        ):
            with self.subTest(changes=list(changes)):
                response = self.send(**changes)
                self.assertEqual(response.status_code, 422)
                self.assertContains(response, "Revise os dados do teste", status_code=422)
        self.assertEqual(self.send(sample="a" * (128 * 1024)).status_code, 413)
        self.assertEqual(self.client.post(self.url, {"sample": "texto"}).status_code, 415)

    def test_unsaved_preference_and_invalid_toggle(self):
        values = dict(sample="inverter ciclo frio, preço a consultar", max_price="999", alternative_terms="")
        without = self.send(**values)
        self.assertFalse(without.context["evaluation"].matched)
        accepted = self.send(**values, allow_unconfirmed_price="true")
        self.assertTrue(accepted.context["evaluation"].matched)
        self.assertContains(accepted, "Limite não verificado")
        rejected = self.send(**(values | {"sample": "inverter ciclo frio R$ 1.000"}), allow_unconfirmed_price="true")
        self.assertFalse(rejected.context["evaluation"].matched)
        self.assertEqual(self.send(**values, allow_unconfirmed_price="invalid").status_code, 422)

    def test_requires_authentication_post_csrf_and_ownership(self):
        anonymous = Client()
        self.assertEqual(self.send(client=anonymous).status_code, 302)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        foreign = reverse("alerts:test_saved_rules", args=[self.foreign.pk])
        self.assertEqual(self.send(foreign).status_code, 404)
        own = reverse("alerts:test_saved_rules", args=[self.alert.pk])
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(self.send(own, client=csrf).status_code, 403)
        editor = csrf.get(reverse("alerts:edit", args=[self.alert.pk]))
        self.assertContains(editor, '<textarea id="alert-test-sample" rows="3" maxlength="4000" aria-describedby="alert-test-help"></textarea>')
        self.assertEqual(self.send(own, client=csrf, csrfmiddlewaretoken=csrf.cookies["csrftoken"].value).status_code, 200)

    def test_does_not_echo_sample_or_write_data_and_escapes_terms(self):
        private_sample = "NOT-FOR-STORAGE <script>alert(1337)</script>"
        before = Alert.objects.count(), CollectedPublication.objects.count(), Delivery.objects.count()
        with CaptureQueriesContext(connection) as capture:
            response = self.send(sample=private_sample, required_terms="<script>alert(1337)</script>",
                                 alternative_terms="", excluded_terms="", max_price="")
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>")
        self.assertNotContains(response, "NOT-FOR-STORAGE")
        self.assertTrue(response.context["evaluation"].matched)
        self.assertEqual(before, (Alert.objects.count(), CollectedPublication.objects.count(), Delivery.objects.count()))
        self.assertFalse(any(q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for q in capture))
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.required_terms, "notebook")
