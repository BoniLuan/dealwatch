from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import Alert

User = get_user_model()


class AlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user("owner")
        cls.other = User.objects.create_user("other")
        cls.owned_alert = Alert.objects.create(owner=cls.owner, name="Meu filtro", required_terms="split")
        cls.foreign_alert = Alert.objects.create(
            owner=cls.other, name="Alerta privado", required_terms="split", is_active=False
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def form_data(self, **overrides):
        data = {
            "name": "Oferta nova",
            "required_terms": "  INVERTER\r\nSplit | ",
            "alternative_terms": "Ciclo Frío|220 V",
            "excluded_terms": "USADO",
            "max_price": "1.999,90",
            "is_active": "on",
        }
        return data | overrides

    def test_dashboard_counts_and_lists_only_owned_alerts(self):
        response = self.client.get(reverse("alerts:dashboard"))
        self.assertEqual(response.context["active_count"], 1)
        self.assertEqual(response.context["paused_count"], 0)
        self.assertContains(response, "Meu filtro")
        self.assertNotContains(response, "Alerta privado")
        self.client.force_login(User.objects.create_user("empty"))
        self.assertContains(self.client.get(reverse("alerts:dashboard")), "Você ainda não tem alertas.")

    def test_create_stores_owner_and_reuses_worker_filter(self):
        response = self.client.post(reverse("alerts:create"), self.form_data(owner=self.other.pk))
        self.assertRedirects(response, reverse("alerts:dashboard"))
        alert = Alert.objects.get(name="Oferta nova")
        self.assertEqual(alert.owner, self.owner)
        self.assertEqual(alert.max_price_cents, 199990)
        self.assertEqual(alert.max_price_display, "1.999,90")
        self.assertTrue(alert.to_filter().matches("SPLIT inverter, ciclo frio", 199990))
        self.assertFalse(alert.to_filter().matches("SPLIT inverter, ciclo frio", 199991))
        self.assertFalse(alert.to_filter().matches("split inverter, 220 V, usado", 199990))

    def test_edit_can_clear_maximum_and_cannot_change_owner(self):
        url = reverse("alerts:edit", args=[self.owned_alert.pk])
        self.assertContains(self.client.get(url), "Meu filtro")
        response = self.client.post(url, self.form_data(name="Noronha", max_price="", owner=self.other.pk))
        self.assertRedirects(response, reverse("alerts:dashboard"))
        self.owned_alert.refresh_from_db()
        self.assertEqual(self.owned_alert.name, "Noronha")
        self.assertEqual(self.owned_alert.owner, self.owner)
        self.assertIsNone(self.owned_alert.max_price_cents)

    def test_requires_a_meaningful_positive_group_and_accepts_alternatives_alone(self):
        url = reverse("alerts:create")
        rejected = self.client.post(url, self.form_data(required_terms=" | .. ", alternative_terms=""))
        self.assertContains(rejected, "Informe pelo menos um termo obrigatório ou alternativo.")
        accepted = self.client.post(url, self.form_data(required_terms="", max_price=""))
        self.assertRedirects(accepted, reverse("alerts:dashboard"))

    def test_price_validation(self):
        url = reverse("alerts:create")
        for price in ("1000.01", "-5,00", "1,234.50", "R$ 1.100,99", "9999999999999999999"):
            with self.subTest(price=price):
                response = self.client.post(url, self.form_data(max_price=price))
                self.assertIn("max_price", response.context["form"].errors)
        self.assertFalse(Alert.objects.filter(name="Oferta nova").exists())

    def test_pause_and_reactivate_only_via_post(self):
        for action, expected in (("pause", False), ("activate", True)):
            url = reverse(f"alerts:{action}", args=[self.owned_alert.pk])
            self.assertEqual(self.client.get(url).status_code, 405)
            self.owned_alert.refresh_from_db()
            self.assertNotEqual(self.owned_alert.is_active, expected)
            previous_update = self.owned_alert.updated_at
            self.assertRedirects(self.client.post(url), reverse("alerts:dashboard"))
            self.owned_alert.refresh_from_db()
            self.assertEqual(self.owned_alert.is_active, expected)
            self.assertGreater(self.owned_alert.updated_at, previous_update)

    def test_delete_get_only_shows_confirmation(self):
        url = reverse("alerts:delete", args=[self.owned_alert.pk])
        self.assertContains(self.client.get(url), "Confirmar exclusão")
        self.assertTrue(Alert.objects.filter(pk=self.owned_alert.pk).exists())
        self.assertRedirects(self.client.post(url), reverse("alerts:dashboard"))
        self.assertFalse(Alert.objects.filter(pk=self.owned_alert.pk).exists())

    def test_cross_owner_actions_return_not_found(self):
        for action in ("edit", "duplicate", "delete", "pause", "activate"):
            url = reverse(f"alerts:{action}", args=[self.foreign_alert.pk])
            with self.subTest(action=action):
                if action in ("edit", "duplicate", "delete"):
                    self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, self.form_data()).status_code, 404)
        self.foreign_alert.refresh_from_db()
        self.assertFalse(self.foreign_alert.is_active)
        self.assertEqual(self.foreign_alert.name, "Alerta privado")

    def test_alert_names_are_escaped(self):
        self.owned_alert.name = "<script>alert(1)</script>"
        self.owned_alert.save()
        for route, args in (("dashboard", []), ("delete", [self.owned_alert.pk])):
            response = self.client.get(reverse(f"alerts:{route}", args=args))
            self.assertContains(response, "&lt;script&gt;")
            self.assertNotContains(response, self.owned_alert.name)

    def test_mutations_require_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        routes = [reverse("alerts:create")]
        routes += [
            reverse(f"alerts:{action}", args=[self.owned_alert.pk])
            for action in ("edit", "duplicate", "pause", "activate", "delete")
        ]
        for url in routes:
            with self.subTest(url=url):
                self.assertEqual(client.post(url, self.form_data()).status_code, 403)

        client.get(reverse("alerts:create"))
        token = client.cookies["csrftoken"].value
        self.assertRedirects(
            client.post(reverse("alerts:create"), self.form_data(csrfmiddlewaretoken=token)),
            reverse("alerts:dashboard"),
        )

    def test_existing_alert_as_template_only_creates_after_reviewed_post(self):
        original = self.owned_alert
        original.max_price_cents = 0
        original.required_terms = "ciclo frio|split"
        original.is_active = False
        original.save()
        url = reverse("alerts:create")
        page = self.client.get(url, {"modelo": original.pk})
        initial = page.context["form"].initial
        self.assertFalse(initial.get("name"))
        self.assertContains(page, "Começar do zero")
        self.assertNotContains(page, "Alerta privado")
        self.assertEqual(self.client.get(url, {"modelo": self.foreign_alert.pk}).status_code, 404)
        self.assertEqual(self.client.post(f"{url}?modelo={self.foreign_alert.pk}", self.form_data()).status_code, 404)
        self.assertEqual(initial["required_terms"], "ciclo frio|split")
        self.assertEqual(initial["max_price"], "0,00")
        self.assertFalse(initial["is_active"])
        self.assertEqual(Alert.objects.count(), 2)
        response = self.client.post(url, self.form_data(name="Revisado", owner=self.other.pk, max_price="0,00"), follow=True)
        self.assertRedirects(response, reverse("alerts:dashboard"))
        duplicate = Alert.objects.get(name="Revisado")
        self.assertEqual(duplicate.owner, self.owner)
        self.assertNotEqual(duplicate.pk, original.pk)
        self.assertEqual(duplicate.max_price_cents, 0)
        self.assertContains(response, "Alerta criado.")

    def test_tag_payload_and_plain_text_have_the_same_rules(self):
        payloads = ("Ciclo Frío|220 V|Ciclo frio", "Ciclo Frío\n220 V")
        url = reverse("alerts:create")
        for index, terms in enumerate(payloads):
            response = self.client.post(url, self.form_data(name=f"Regra {index}", required_terms=terms))
            self.assertRedirects(response, reverse("alerts:dashboard"))
        one, two = (Alert.objects.get(name=f"Regra {index}") for index in range(2))
        self.assertEqual(one.to_filter(), two.to_filter())
        self.assertTrue(one.to_filter().matches("split ciclo frio 220 V", 199990))
        self.assertFalse(one.to_filter().matches("split frio 220 V", 199990))
        self.assertEqual(one.rule_terms["required"], ("Ciclo Frío", "220 V"))
        page = self.client.get(url)
        self.assertContains(page, 'data-tags=""', count=3)
        self.assertContains(page, 'inputmode="decimal"')

    def test_dialog_reuses_validation_and_returns_success_only_after_save(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        headers = {"X-DealWatch-Fragment": "dialog"}
        url = reverse("alerts:edit", args=[self.owned_alert.pk])
        editor = client.get(url, headers=headers)
        self.assertContains(editor, "data-dialog-content")
        self.assertNotContains(editor, "<!doctype html>")
        self.assertIn("no-store", editor.headers["Cache-Control"])
        self.assertEqual(client.post(url, self.form_data(), headers=headers).status_code, 403)
        data = self.form_data(csrfmiddlewaretoken=client.cookies["csrftoken"].value)
        error = client.post(url, data | {"max_price": "invalid"}, headers=headers)
        self.assertContains(error, "Informe um valor válido", status_code=422)
        self.owned_alert.refresh_from_db()
        self.assertEqual(self.owned_alert.name, "Meu filtro")
        success = client.post(url, data, headers=headers)
        self.assertEqual(success.status_code, 204)
        self.assertEqual(success.headers["X-DealWatch-Location"], reverse("alerts:dashboard"))
        self.assertContains(client.get(success.headers["X-DealWatch-Location"]), "Alerta atualizado.")
        foreign = reverse("alerts:edit", args=[self.foreign_alert.pk])
        self.assertEqual(client.get(foreign, headers=headers).status_code, 404)

    def test_delete_confirmation_fragment_is_read_only_and_owned(self):
        headers = {"X-DealWatch-Fragment": "dialog"}
        target = reverse("alerts:delete", args=[self.owned_alert.pk])
        response = self.client.get(target, headers=headers)
        self.assertContains(response, "Meu filtro")
        self.assertContains(response, "data-dialog-initial")
        self.assertTrue(Alert.objects.filter(pk=self.owned_alert.pk).exists())
        self.assertEqual(
            self.client.get(reverse("alerts:delete", args=[self.foreign_alert.pk]), headers=headers).status_code, 404,
        )

    def test_pause_and_reactivation_messages_have_distinct_action_labels(self):
        for route, action in (("pause", "paused"), ("activate", "reactivated")):
            url = reverse(f"alerts:{route}", args=[self.owned_alert.pk])
            response = self.client.post(url, follow=True)
            self.assertContains(response, f'data-message-action="{action}"')
            self.assertContains(response, "data-message-dismiss hidden")
