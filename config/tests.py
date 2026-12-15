from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from monitoring.models import AlertMatch, ChannelProgress, CollectedPublication, Delivery, TelegramLink, TelegramSource
from monitoring.policy import RETENTION

User = get_user_model()


class AccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("reader", password="synthetic-test-password")

    def test_institutional_page_is_public_and_has_no_internal_data(self):
        TelegramSource.objects.create(name="Fonte administrativa", identifier="@private_candidate")
        response = self.client.get(reverse("home"))
        self.assertContains(response, "DealWatch")
        self.assertContains(response, "Projeto pessoal de engenharia de software")
        self.assertContains(response, reverse("login"))
        self.assertNotContains(response, "Fonte administrativa")
        self.assertNotContains(response, "@private_candidate")

    def test_public_brand_assets_and_signed_in_call_to_action(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'property="og:image"')
        self.assertContains(response, "http://testserver/static/discovery/og-image.png")
        self.assertContains(response, 'rel="apple-touch-icon"')
        self.assertContains(response, "dados ilustrativos")
        for asset in ("air-conditioner.svg", "ssd.svg", "controller.svg"):
            self.assertContains(response, f"/static/discovery/{asset}")
        self.assertNotContains(response, 'href="#como-funciona"')
        self.assertContains(response, 'id="como-funciona"')
        self.assertNotContains(response, reverse("monitoring:history"))
        self.client.force_login(self.user)
        signed_in = self.client.get(reverse("home"))
        self.assertContains(signed_in, reverse("monitoring:history"))
        self.assertNotContains(signed_in, "Acessar minha conta")

    def test_login_with_error_and_logout_via_post(self):
        url = reverse("login")
        self.assertContains(self.client.get(url), "Entrar")
        failure = self.client.post(url, {"username": "reader", "password": "wrong"})
        self.assertTrue(failure.context["form"].non_field_errors())
        response = self.client.post(url, {"username": "reader", "password": "synthetic-test-password"})
        self.assertRedirects(response, reverse("monitoring:history"))
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("home"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_preserves_safe_next_and_rejects_external_redirect(self):
        for next_url, destination in [
            (reverse("alerts:create"), reverse("alerts:create")),
            ("https://example.invalid/", reverse("monitoring:history")),
        ]:
            response = self.client.post(reverse("login"), {
                "username": "reader", "password": "synthetic-test-password", "next": next_url,
            })
            self.assertRedirects(response, destination)
            self.client.logout()

    def test_guest_cannot_access_alert_pages_or_mutations(self):
        for route, args in [
            ("dashboard", []), ("create", []), ("duplicate", [1]), ("edit", [1]), ("delete", [1]),
            ("pause", [1]), ("activate", [1]),
        ]:
            url = reverse(f"alerts:{route}", args=args)
            with self.subTest(route=route):
                if route not in ("pause", "activate"):
                    self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
                self.assertRedirects(self.client.post(url), f"{reverse('login')}?next={url}")

    def test_no_public_signup(self):
        for url in ("/signup/", "/register/", "/cadastro/"):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(url).status_code, 404)

    def test_login_and_logout_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("login"), {
            "username": "reader", "password": "synthetic-test-password",
        }).status_code, 403)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse("logout")).status_code, 403)
        self.assertIn("_auth_user_id", client.session)


class AdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = User.objects.create_user("reader")
        cls.staff = User.objects.create_user("staff", is_staff=True)
        cls.admin = User.objects.create_superuser("admin")

    def test_regular_users_and_staff_without_permission_cannot_manage_users_or_sources(self):
        for user, expected in ((self.reader, 302), (self.staff, 403)):
            self.client.force_login(user)
            for route in ("admin:auth_user_add", "admin:monitoring_telegramsource_add"):
                url = reverse(route)
                with self.subTest(user=user, route=route):
                    self.assertEqual(self.client.get(url).status_code, expected)
                    self.assertEqual(self.client.post(url).status_code, expected)

    def test_account_menu_links_to_admin_only_for_eligible_accounts(self):
        for user in (self.reader, self.staff, self.admin):
            with self.subTest(user=user):
                self.client.force_login(user)
                response = self.client.get(reverse("monitoring:history"))
                self.assertContains(response, "Sair da conta")
                link = f'href="{reverse("admin:index")}"'
                if user.is_staff:
                    self.assertContains(response, link, count=1)
                    self.assertContains(response, "Painel administrativo")
                else:
                    self.assertNotContains(response, link)

    def test_superuser_can_create_user_through_native_admin(self):
        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_add")
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {
            "username": "managed", "usable_password": "true",
            "password1": "example-chalk-river-359!", "password2": "example-chalk-river-359!",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="managed", is_staff=False).exists())

    def test_superuser_can_create_inactive_source_without_creating_worker_progress(self):
        self.client.force_login(self.admin)
        url = reverse("admin:monitoring_telegramsource_add")
        response = self.client.post(url, {"name": "Fonte", "identifier": "@Example_Channel"})
        self.assertRedirects(response, reverse("admin:monitoring_telegramsource_changelist"))
        source = TelegramSource.objects.get()
        self.assertEqual(source.identifier, "@example_channel")
        self.assertFalse(source.is_active)
        self.assertFalse(ChannelProgress.objects.exists())
        for identifier in ("https://t.me/source", "@EXAMPLE_CHANNEL"):
            response = self.client.post(url, {"name": "Outra", "identifier": identifier})
            self.assertIn("identifier", response.context["adminform"].form.errors)
        self.assertEqual(TelegramSource.objects.count(), 1)


class PublicGuideTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = User.objects.create_user("private-guide-reader")
        other = User.objects.create_user("private-guide-other")
        source = TelegramSource.objects.create(name="Private guide source", identifier="@private_guide_source")
        publication = CollectedPublication.objects.create(
            source=source, peer_id=-100123456, message_id=953421, published_at=timezone.now(),
        )
        for user, name in ((cls.reader, "Private reader rule"), (other, "Private other rule")):
            Alert.objects.create(owner=user, name=name, required_terms="private records")
            delivery = Delivery.objects.create(
                publication=publication, user=user, link_id_at_match=1, linked_at_match=timezone.now(),
            )
            AlertMatch.objects.create(delivery=delivery, name=name, alert_updated_at=timezone.now())
        TelegramLink.objects.create(user=cls.reader, chat_id=84736502, linked_at=timezone.now())

    def test_guide_is_public_and_uses_the_application_version_and_retention(self):
        response = self.client.get("/guia/")
        self.assertContains(response, "Guia de uso")
        self.assertContains(response, f"DealWatch {settings.DEALWATCH_VERSION}")
        self.assertContains(response, f"por {RETENTION.days} dias")
        for topic in ("/start", "/status", "/teste", "/ajuda", "Testar conexão", "Comunicação confirmada"):
            self.assertContains(response, topic)
        for topic in ("Ver oferta", "Título do produto", "possíveis repetições entre fontes"):
            self.assertContains(response, topic)
        self.assertContains(response, 'href="#primeiros-passos"')
        self.assertContains(response, f'href="{reverse("login")}"')
        self.assertNotContains(response, reverse("alerts:test_rules"))

    def test_landing_login_and_workspace_link_to_the_guide(self):
        expected_link = f'href="{reverse("guide")}"'
        for route in ("home", "login"):
            self.assertContains(self.client.get(reverse(route)), expected_link, count=1)
        self.client.force_login(self.reader)
        for route in ("alerts:dashboard", "monitoring:history", "monitoring:telegram"):
            with self.subTest(route=route):
                self.assertContains(self.client.get(reverse(route)), expected_link, count=1)

    def test_guide_does_not_disclose_private_data_for_anonymous_or_signed_in_reads(self):
        for signed_in in (False, True):
            with self.subTest(signed_in=signed_in):
                if signed_in:
                    self.client.force_login(self.reader)
                with self.assertNumQueries(2 if signed_in else 0):
                    response = self.client.get(reverse("guide"))
                for value in (
                    self.reader.username, "private-guide-other", "Private reader rule", "Private other rule",
                    "Private guide source", "@private_guide_source", "953421", "84736502",
                ):
                    self.assertNotContains(response, value)
                self.assertIn("no-store", response.headers["Cache-Control"])
                if signed_in:
                    self.assertContains(response, f'href="{reverse("monitoring:history")}"')
