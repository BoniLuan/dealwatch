from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from monitoring.models import CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState
from monitoring.policy import POLL_SECONDS


class DiscoveryAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.admin = users.create_superuser("console-admin")
        cls.reader = users.create_user("console-reader")
        cls.staff = users.create_user("console-staff", is_staff=True)
        now = timezone.now()
        TelegramLink.objects.create(user=cls.reader, chat_id=999993, linked_at=now)
        cls.source = TelegramSource.objects.create(
            name="Fonte sintética visível", identifier="@synthetic_hidden_id", is_authorized=True,
            peer_id=-100234, cursor=15, last_success_at=now - timedelta(minutes=3), last_failure_at=now,
        )
        TelegramSource.objects.create(name="Inativa", identifier="@synthetic_inactive", is_active=False,
                                      is_authorized=True, last_failure_at=now)
        TelegramSource.objects.create(name="Não autorizada", identifier="@synthetic_forbidden")
        TelegramSource.objects.create(name="Recuperada", identifier="@synthetic_recovered", is_authorized=True,
                                      last_success_at=now, last_failure_at=now - timedelta(minutes=3))
        publication = CollectedPublication.objects.create(source=cls.source, peer_id=-100234, message_id=15,
                                                        published_at=now, price_cents=9990)
        for user, status in [(cls.reader, Delivery.Status.PENDING), (cls.admin, Delivery.Status.FAILED)]:
            Delivery.objects.create(
                publication=publication, user=user, link_id_at_match=999991,
                linked_at_match=now, status=status, bot_message_id=999992,
            )
        Alert.objects.create(name="Alerta sintético", owner=cls.reader, required_terms="Termo de uso pessoal")
        WorkerState.objects.create(heartbeat_at=now, last_failure_at=now, last_failure="Falha sintética")

    def grant(self, *codenames):
        self.staff.user_permissions.set(Permission.objects.filter(codename__in=codenames))
        self.client.force_login(self.staff)

    def test_index_access_and_rendering(self):
        url = reverse("admin:index")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertTemplateUsed(response, "admin/discovery_index.html")
        self.assertContains(response, "Visão operacional")
        self.assertContains(response, "Operacional")
        self.assertContains(response, "Última falha registrada")
        self.assertEqual(response.context["source_totals"], {"eligible": 2, "issues": 1})
        self.assertEqual(response.context["delivery_totals"], {"pending": 1, "failed": 1, "sent": 0})
        self.assertEqual(response.context["active_users"], 3)
        self.assertEqual(response.context["active_alerts"], 1)
        self.assertContains(response, reverse("monitoring:history"))
        self.assertEqual(
            [(str(group["name"]), [str(item["name"]) for item in group["models"]])
             for group in response.context["discovery_groups"]],
            [
                ("Usuários", ["Contas"]),
                ("Monitoramento", ["Fontes do Telegram", "Solicitações de fontes", "Alertas", "Publicações"]),
                ("Notificações", ["Entregas"]),
                ("Operações", ["Saúde da operação"]),
                ("Configurações", ["Grupos e permissões"]),
            ],
        )
        for private in ("@synthetic_hidden_id", "999991", "999992", "999993", "Termo de uso pessoal", "Falha sintética"):
            self.assertNotContains(response, private)

    def test_worker_heartbeat_handles_late_and_missing_without_using_failure_as_liveness(self):
        self.grant("view_workerstate")
        url = reverse("admin:index")
        self.assertEqual(self.client.get(url).context["worker"]["tone"], "success")
        WorkerState.objects.update(heartbeat_at=timezone.now() - timedelta(seconds=POLL_SECONDS * 4))
        response = self.client.get(url)
        self.assertContains(response, "Heartbeat desatualizado")
        self.assertContains(response, "não confirma que o processo parou")
        WorkerState.objects.update(heartbeat_at=None)
        self.assertContains(self.client.get(url), "Sem informação")
        WorkerState.objects.all().delete()
        self.assertContains(self.client.get(url), "Sem informação")

    def test_source_viewer_gets_only_source_data_and_native_view_link(self):
        self.grant("view_telegramsource")
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "Fonte sintética visível")
        self.assertContains(response, reverse("admin:monitoring_telegramsource_changelist"))
        for name in ("worker", "delivery_totals", "active_users", "active_alerts"):
            self.assertNotIn(name, response.context)
        self.assertNotContains(response, reverse("admin:monitoring_telegramsource_add"))
        self.assertNotContains(response, reverse("admin:monitoring_workerstate_changelist"))
        self.assertEqual([str(group["name"]) for group in response.context["discovery_groups"]], ["Monitoramento"])
        self.assertEqual(self.client.get(reverse("admin:monitoring_workerstate_changelist")).status_code, 403)
        source_detail = reverse("admin:monitoring_telegramsource_change", args=[self.source.pk])
        self.assertEqual(self.client.get(source_detail).status_code, 200)
        self.assertEqual(self.client.post(source_detail).status_code, 403)

    def test_add_only_staff_keeps_native_access_via_sidebar(self):
        self.grant("add_telegramsource")
        add_url = reverse("admin:monitoring_telegramsource_add")
        response = self.client.get(add_url)
        self.assertContains(response, f'href="{add_url}" aria-current="page"')
        self.assertNotContains(response, reverse("admin:monitoring_workerstate_changelist"))
        self.assertEqual(self.client.get(reverse("admin:monitoring_telegramsource_changelist")).status_code, 403)

    def test_staff_without_permissions_sees_empty_state(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "Sem indicadores disponíveis")
        self.assertEqual(response.context["discovery_groups"], [])
        self.assertNotContains(response, "Fonte sintética visível")

    def test_worker_and_publication_pages_do_not_leak_related_models(self):
        self.grant("view_workerstate", "view_collectedpublication")
        self.assertNotContains(self.client.get(reverse("admin:monitoring_workerstate_changelist")), "Entregas pendentes")
        publications = self.client.get(reverse("admin:monitoring_collectedpublication_changelist"))
        self.assertNotContains(publications, self.source.name)
        self.assertContains(publications, "15")
        self.grant("view_workerstate", "view_delivery", "view_collectedpublication", "view_telegramsource")
        self.assertContains(self.client.get(reverse("admin:monitoring_workerstate_changelist")), "Entregas pendentes")
        self.assertContains(self.client.get(reverse("admin:monitoring_collectedpublication_changelist")), self.source.name)
        delivery = Delivery.objects.first()
        detail = self.client.get(reverse("admin:monitoring_delivery_change", args=[delivery.pk]))
        self.assertNotContains(detail, "999991")
        self.assertNotContains(detail, "999992")

    def test_index_query_cost_is_bounded_as_sources_grow(self):
        self.client.force_login(self.admin)
        url = reverse("admin:index")
        with CaptureQueriesContext(connection) as small:
            self.client.get(url)
        TelegramSource.objects.bulk_create([
            TelegramSource(name=f"Fonte {i}", identifier=f"@synthetic_source_{i}") for i in range(30)
        ])
        with CaptureQueriesContext(connection) as more:
            response = self.client.get(url)
        self.assertEqual(len(response.context["sources"]), 6)
        self.assertEqual(len(more), len(small))
        self.assertLessEqual(len(more), 9)

    def test_user_list_paginates_and_respects_permissions_for_related_metrics(self):
        get_user_model().objects.bulk_create([get_user_model()(username=f"test-user-{i}") for i in range(40)])
        self.grant("view_user")
        url = reverse("admin:auth_user_changelist")
        first = self.client.get(url)
        self.assertEqual(len(first.context["cl"].result_list), 25)
        self.assertEqual(len(self.client.get(url, {"p": 2}).context["cl"].result_list), 18)
        self.assertNotContains(first, "Telegram vinculado")
        self.assertNotContains(self.client.get(reverse("admin:index")), "Usuários ativos com Telegram")
        self.grant("view_user", "view_telegramlink", "view_alert")
        response = self.client.get(url, {"q": self.reader.username})
        self.assertContains(response, "Telegram vinculado")
        self.assertNotContains(response, "999993")
        result = response.context["cl"].result_list[0]
        self.assertTrue(result.has_telegram)
        self.assertEqual(result.alert_total, 1)
        self.assertEqual(self.client.get(reverse("admin:index")).context["linked_users"], 1)

    def test_password_details_are_hidden_and_native_reset_keeps_authorization_and_csrf(self):
        raw = "only-for-the-synthetic-test"
        user = self.reader
        user.password = make_password(raw, salt="privatesaltyvalue")
        user.save(update_fields=["password"])
        detail = reverse("admin:auth_user_change", args=[user.pk])
        reset = reverse("admin:auth_user_password_change", args=[user.pk])
        self.grant("view_user")
        page = self.client.get(detail)
        self.assertContains(page, "Senha configurada")
        self.assertNotContains(page, reset)
        self.assertEqual(self.client.get(reset).status_code, 403)
        from django.test import Client

        admin = Client(enforce_csrf_checks=True)
        admin.force_login(self.admin)
        page = admin.get(detail)
        self.assertContains(page, "Redefinir senha")
        self.assertContains(page, reset)
        for secret in (raw, user.password, "privatesaltyvalue", "pbkdf2_sha256"):
            self.assertNotContains(page, secret)
        self.assertEqual(admin.get(reset).status_code, 200)
        form = {"password1": "synthetic-replacement-481!", "password2": "synthetic-replacement-481!", "usable_password": "true"}
        self.assertEqual(admin.post(reset, form).status_code, 403)
        form["csrfmiddlewaretoken"] = admin.cookies["csrftoken"].value
        self.assertRedirects(admin.post(reset, form), detail)
        user.refresh_from_db()
        self.assertTrue(user.check_password(form["password1"]))
        user.set_unusable_password()
        user.save(update_fields=["password"])
        self.assertContains(admin.get(detail), "Senha não utilizável")
