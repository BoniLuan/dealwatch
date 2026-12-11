from itertools import product
from types import SimpleNamespace
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from monitoring.collection import prepare_page

from .models import Alert


class MatchModeTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("reader")
        self.client.force_login(self.owner)

    def rule(self, term, **options):
        return Alert(required_terms=term, **options).to_filter()

    def test_equivalences_are_bidirectional_with_worker_tester_parity(self):
        groups = (
            ("Ecomaster", "Eco Master", "Eco-Master"),
            ("Ar-condicionado", "ar condicionado", "arcondicionado"),
            ("Wi-Fi", "WiFi"),
            ("RTX 4060", "RTX-4060", "RTX—4060"),
            ("SSD 1TB", "SSD 1 TB"),
            ("220 V", "220V"),
            ("12000 BTUs", "12.000 BTU", "12 mil BTUs"),
            ("Promoção", "PROMOCAO", "promoc\u0327a\u0303o"),
        )
        for group in groups:
            for term, sentence in product(group, repeat=2):
                with self.subTest(term=term, sentence=sentence):
                    rule = self.rule(term)
                    text = f"Oferta: {sentence} por R$ 999"
                    self.assertTrue(rule.matches(text, 99900))
                    self.assertTrue(rule.evaluate(text, 99900).matched)

    def test_boundaries_compound_and_model_suffixes(self):
        cases = [
            ("LG", "ALGO"), ("220V", "127 V"), ("12000 BTU", "120000 BTU"),
            ("4060", "40600"), ("1 TB", "10 TB"), ("RTX 4060 Ti", "RTX 4060"),
            ("Eco Master", "Eco Masterpiece"), ("ar condicionado inverter", "ar condicionado split inverter"),
            ("RTX 4060", "RTX4060"), ("1 TB", "1 GB"), ("220V", "A220V"),
        ]
        for term, text in cases:
            with self.subTest(term=term, text=text):
                rule = self.rule(term)
                self.assertFalse(rule.matches(text, None))
                self.assertFalse(rule.evaluate(text, None).matched)
        self.assertTrue(self.rule("SSD 1 TB").matches("SSD\t1TB", None))
        self.assertTrue(self.rule("Eco Master").matches("Eco_Master", None))

    def test_alternatives_expand_but_negatives_stay_precise(self):
        rule = self.rule("RTX 4060", alternative_terms="Ar-condicionado|Wi-Fi", excluded_terms="Ti|Eco Master")
        self.assertTrue(rule.matches("RTX-4060 com WiFi Ecomaster", None))
        self.assertFalse(rule.matches("RTX-4060 Ti com WiFi", None))
        self.assertFalse(rule.matches("RTX-4060 com WiFi Eco-Master", None))
        self.assertFalse(rule.matches("RTX-4060 sem alternativa", None))
        self.assertFalse(self.rule("Wi-Fi", match_mode=Alert.MatchMode.PRECISE).matches("WiFi", None))

    def test_default_mode_edit_and_template_copy(self):
        create = reverse("alerts:create")
        payload = {"name": "Novo", "required_terms": "Wi-Fi", "is_active": "on"}
        self.assertEqual(self.client.post(create, payload).status_code, 302)
        alert = Alert.objects.get()
        self.assertFalse(alert.allow_unconfirmed_price)
        self.assertEqual(alert.match_mode, Alert.MatchMode.FLEXIBLE)
        edit = reverse("alerts:edit", args=[alert.pk])
        self.assertEqual(self.client.post(edit, payload | {"match_mode": "precise", "allow_unconfirmed_price": "on"}).status_code, 302)
        alert.refresh_from_db()
        self.assertEqual(alert.match_mode, Alert.MatchMode.PRECISE)
        self.assertEqual(alert.required_terms, "Wi-Fi")
        model = self.client.get(create, {"modelo": alert.pk}).context["form"]
        self.assertEqual(model["match_mode"].value(), "precise")
        self.assertTrue(model["allow_unconfirmed_price"].value())
        self.assertEqual(self.client.get(reverse("alerts:duplicate", args=[alert.pk])).context["form"]["match_mode"].value(), "precise")
        invalid = self.client.post(edit, payload | {"match_mode": "unknown"})
        self.assertEqual(invalid.context["form"].errors.as_data()["match_mode"][0].code, "invalid_choice")

    def test_testador_previews_unsaved_mode_and_agrees_with_collecting(self):
        alert = Alert.objects.create(owner=self.owner, name="Lab", required_terms="Wi-Fi", match_mode="precise")
        test = reverse("alerts:test_saved_rules", args=[alert.pk])
        sample = SimpleNamespace(message="Roteador WiFi")
        payload = {"required_terms": "Wi-Fi", "sample": sample.message}
        before = self.client.post(test, urlencode(payload), content_type="application/x-www-form-urlencoded")
        self.assertFalse(before.context["evaluation"].matched)
        self.assertFalse(prepare_page([sample])[0][2])
        preview = self.client.post(test, urlencode(payload | {"match_mode": "flexible"}),
                                   content_type="application/x-www-form-urlencoded")
        self.assertContains(preview, "Wi-Fi ↔ wifi")
        self.assertTrue(preview.context["evaluation"].matched)
        alert.refresh_from_db()
        self.assertEqual(alert.match_mode, Alert.MatchMode.PRECISE)
        Alert.objects.filter(pk=alert.pk).update(match_mode="flexible")
        self.assertEqual([item.alert for item in prepare_page([sample])[0][2][self.owner.pk]], [alert])
