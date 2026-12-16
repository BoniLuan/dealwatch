from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from telethon.tl.types import Channel, ChatPhotoEmpty

from alerts.models import Alert
from monitoring.collection import persist_page, prepare_page
from monitoring.delivery import claim_next, send_claimed, start_worker
from monitoring.integrated import db_call
from monitoring.models import (
    Delivery, SourcePreference, SourceProposal, SourceRequest, TelegramLink, TelegramSource,
)
from monitoring.source_access import set_source_enabled
from monitoring.source_notices import claim_notice, send_source_notice
from monitoring.source_requests import normalize_channel, prune_requests, request_source
from monitoring.source_review import validate_source


class SourceAccessTests(TestCase):
    def setUp(self):
        self.owner, self.other = [get_user_model().objects.create_user(name) for name in ("owner", "other")]
        self.now = timezone.now()
        for user in (self.owner, self.other):
            Alert.objects.create(owner=user, name="SSD", required_terms="SSD")
            TelegramLink.objects.create(user=user, chat_id=100 + user.pk, linked_at=self.now)
        self.source = TelegramSource.objects.create(
            name="Public", identifier="@public_test", peer_id=-1000000000001, cursor=0,
            is_authorized=True, public_username="public_test", public_audience=True,
        )
        self.private = TelegramSource.objects.create(
            name="Private restricted", identifier="-1000000000002", peer_id=-1000000000002,
            cursor=0, is_authorized=True,
        )
        start_worker(99, self.now)

    def publish(self, number, source=None, prepared=None):
        source = source or self.source
        source.refresh_from_db()
        message = SimpleNamespace(id=number, date=timezone.now(), message="SSD R$ 400,00", noforwards=False)
        username = source.public_username
        if prepared is None:
            prepared = prepare_page([message], source, username)
        persist_page(source, prepared, username, number, timezone.now(), False)

    def test_default_access_and_private_grants(self):
        url = reverse("monitoring:sources")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.owner)
        page = self.client.get(url)
        self.assertContains(page, self.source.name)
        self.assertNotContains(page, self.private.name)
        self.assertIn("no-store", page.headers["Cache-Control"])
        disable = reverse("monitoring:source_disable", args=[self.private.pk])
        self.assertEqual(self.client.post(disable).status_code, 404)
        self.private.allowed_users.add(self.owner)
        self.assertContains(self.client.get(url), self.private.name)
        self.publish(1, self.private)
        self.assertEqual(list(Delivery.objects.values_list("user_id", flat=True)), [self.owner.pk])
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(url), self.private.name)

    def test_disable_is_post_csrf_protected_and_scoped_to_recipient(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        post = reverse("monitoring:source_disable", args=[self.source.pk])
        page = client.get(reverse("monitoring:sources"))
        self.assertContains(page, post)
        self.assertEqual(client.get(post).status_code, 405)
        self.assertEqual(client.post(post).status_code, 403)
        self.publish(1)
        self.assertEqual(client.post(post, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}).status_code, 302)
        self.assertEqual(Delivery.objects.get(user=self.owner).reason, "source_muted")
        self.assertEqual(Delivery.objects.get(user=self.other).status, Delivery.Status.PENDING)
        self.publish(2)
        self.assertEqual(Delivery.objects.filter(user=self.owner).count(), 1)
        self.assertEqual(Delivery.objects.filter(user=self.other).count(), 2)
        self.source.refresh_from_db()
        self.assertTrue(self.source.is_authorized)

    def test_disable_after_match_and_after_claim(self):
        message = SimpleNamespace(id=1, date=timezone.now(), message="SSD R$ 400,00", noforwards=False)
        prepared = prepare_page([message], self.source, self.source.public_username)
        set_source_enabled(self.owner, self.source.pk, False)
        self.publish(1, prepared=prepared)
        self.assertFalse(Delivery.objects.filter(user=self.owner).exists())
        Delivery.objects.update(status=Delivery.Status.SENT, bot_message_id=777)
        set_source_enabled(self.owner, self.source.pk, True)
        self.publish(2)
        claimed = claim_next(timezone.now())
        self.assertEqual(Delivery.objects.get(pk=claimed[0]).user_id, self.owner.pk)
        set_source_enabled(self.owner, self.source.pk, False)
        set_source_enabled(self.owner, self.source.pk, True)
        bot = Mock()
        self.assertIsNone(async_to_sync(send_claimed)(bot, db_call, claimed))
        bot.send.assert_not_called()
        self.assertEqual(Delivery.objects.get(pk=claimed[0]).reason, "source_muted")
        self.assertTrue(Delivery.objects.filter(bot_message_id=777, status=Delivery.Status.SENT).exists())


class SourceIntakeTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user("first-applicant")
        self.other = users.create_user("second-applicant")
        self.admin = users.create_superuser("operator")
        self.now = timezone.now()

    def submit(self, name, user=None, now=None):
        return request_source(user or self.owner, name, now or timezone.now())

    def test_canonical_input_only(self):
        self.assertEqual(normalize_channel("https://T.ME/Canal_Teste/"), "@canal_teste")
        for value in (
            "https://outside.example/canal", "https://t.me@outside.example/canal", "https://t.me/+Secret",
            "https://t.me/joinchat", "https://t.me/canal/12", "https://t.me/canal?x=1",
            "https://t.me/canal#parte", "https://t.me/%63anal", "http://t.me/canal",
            "@canal🚀", "@canal\nxxxx", "@canal" + " " * 124,
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_channel(value)

    def test_consolidation_quota_and_individual_status(self):
        self.assertTrue(self.submit("@Public_Teste"))
        self.assertFalse(self.submit("https://t.me/public_teste"))
        self.assertTrue(self.submit("@public_teste", self.other))
        self.assertTrue(self.submit("@Segundo"))
        self.assertTrue(self.submit("@Terceiro"))
        with self.assertRaises(ValidationError):
            self.submit("@Quarto")
        self.assertEqual(SourceRequest.objects.count(), 4)
        self.assertEqual(SourceProposal.objects.count(), 3)
        self.client.force_login(self.other)
        page = self.client.get(reverse("monitoring:sources"))
        self.assertContains(page, "@public_teste")
        self.assertNotContains(page, "@segundo")
        self.assertNotContains(page, self.owner.username)
        self.assertEqual(self.client.get(reverse("monitoring:source_request")).status_code, 405)

    def test_pending_and_global_limits(self):
        for i in range(5):
            self.submit(f"@canal{i}", now=self.now + timedelta(days=i))
        with self.assertRaisesMessage(ValidationError, "cinco"):
            self.submit("@outro", now=self.now + timedelta(days=6))
        for field, limit in (("GLOBAL_PENDING_LIMIT", 5), ("GLOBAL_REQUEST_LIMIT", 5)):
            with patch(f"monitoring.source_requests.{field}", limit), self.assertRaisesMessage(ValidationError, "fila"):
                self.submit("@outro", self.other)

    def test_receipts_are_paginated_with_account_scope(self):
        for i in range(21):
            proposal = SourceProposal.objects.create(identifier=f"@channel{i}", status="approved")
            SourceRequest.objects.create(proposal=proposal, user=self.owner)
        SourceRequest.objects.create(
            proposal=SourceProposal.objects.create(identifier="@otherreceipt"), user=self.other,
        )
        self.client.force_login(self.owner)
        url = reverse("monitoring:sources")
        self.assertContains(self.client.get(url), "?pagina=2#source-status")
        page = self.client.get(url, {"pagina": 2})
        self.assertContains(page, "@channel0")
        self.assertNotContains(page, "@otherreceipt")

    def test_review_requires_worker_evidence_and_never_activates(self):
        self.submit("@verified")
        proposal = SourceProposal.objects.get()
        url = reverse("admin:monitoring_sourceproposal_change", args=[proposal.pk])
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(url, {"decision": "approve", "decision_note": "Approved"}).status_code, 302)
        self.client.force_login(self.admin)
        self.assertContains(self.client.post(url, {"decision": "approve", "decision_note": "Approved"}),
                            "Valide o canal pelo coletor")
        self.assertEqual(self.client.post(url, {"decision": "validate"}).status_code, 302)
        self.assertFalse(TelegramSource.objects.exists())
        proposal.refresh_from_db()
        fake = SimpleNamespace(
            get_entity=AsyncMock(return_value=Channel(
                id=101, title="Synthetic", username="verified", date=self.now,
                broadcast=True, photo=ChatPhotoEmpty(),
            )), get_messages=AsyncMock(return_value=[]),
        )
        async_to_sync(validate_source)(fake, db_call, proposal)
        fake.get_entity.assert_awaited_once_with("@verified")
        fake.get_messages.assert_awaited_once()
        self.assertFalse(TelegramSource.objects.exists())
        self.assertEqual(self.client.post(url, {"decision": "approve", "decision_note": "Reviewed"}).status_code, 302)
        source = TelegramSource.objects.get()
        self.assertFalse(source.is_active)
        self.assertFalse(source.is_authorized)
        self.assertFalse(source.media_storage)
        self.assertIsNone(source.allow_commercial_links)
        proposal.refresh_from_db()
        self.assertEqual((proposal.status, proposal.decided_by_id, proposal.reason), ("approved", self.admin.pk, "Reviewed"))
        self.assertFalse(source.allowed_users.exists())

    def test_direct_admin_activation_requires_a_fresh_validation(self):
        self.client.force_login(self.admin)
        url = reverse("admin:monitoring_telegramsource_add")
        response = self.client.post(url, {
            "name": "Restricted", "identifier": "-1000000000101", "is_active": "on", "is_authorized": "on",
        })
        self.assertContains(response, "Salve a fonte")
        self.assertFalse(TelegramSource.objects.exists())

    def test_validation_rejects_noncanonical_identity_before_reading(self):
        self.submit("@requested")
        proposal = SourceProposal.objects.get()
        proposal.validation_requested_at = self.now
        proposal.save(update_fields=["validation_requested_at"])
        telegram = SimpleNamespace(
            get_entity=AsyncMock(return_value=Channel(
                id=101, title="Synthetic", username="different", date=self.now,
                broadcast=True, photo=ChatPhotoEmpty(),
            )), get_messages=AsyncMock(),
        )
        async_to_sync(validate_source)(telegram, db_call, proposal)
        telegram.get_messages.assert_not_awaited()
        proposal.refresh_from_db()
        self.assertEqual(proposal.validation_result, "canonical_mismatch")
        self.assertIsNone(proposal.validated_peer_id)

    def test_reject_cooldown_and_retention(self):
        self.submit("@rejected")
        proposal = SourceProposal.objects.get()
        self.client.force_login(self.admin)
        url = reverse("admin:monitoring_sourceproposal_change", args=[proposal.pk])
        self.assertEqual(self.client.post(url, {"decision": "reject", "decision_note": "Policy"}).status_code, 302)
        with self.assertRaisesMessage(ValidationError, "30 dias"):
            self.submit("@rejected")
        proposal.refresh_from_db()
        self.assertTrue(self.submit("@rejected", now=proposal.decided_at + timedelta(days=30)))
        prune_requests(proposal.decided_at + timedelta(days=91))
        self.assertFalse(SourceProposal.objects.filter(pk=proposal.pk).exists())

    def test_notice_targets_linked_administrators_and_is_not_retried_after_failure(self):
        start_worker(14, self.now)
        for user in (self.admin, self.owner):
            TelegramLink.objects.create(user=user, chat_id=user.pk, linked_at=self.now)
        self.submit("@private_payload")
        bot = Mock()
        bot.send.side_effect = RuntimeError("simulated failure")
        with self.assertLogs("monitoring.source_notices", level="WARNING"):
            async_to_sync(send_source_notice)(bot, db_call)
        chat_id, message = bot.send.call_args.args
        self.assertEqual(chat_id, self.admin.pk)
        self.assertNotIn("@private_payload", message.text)
        self.submit("@next_public")
        self.assertFalse(claim_notice(timezone.now()))
        self.assertEqual(len(claim_notice(timezone.now() + timedelta(minutes=16))), 1)


class SourceAudienceMigrationTests(TransactionTestCase):
    def test_migration_preserves_public_audience_and_restricts_unverified_sources(self):
        leaf = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(leaf))
        executor = MigrationExecutor(connection)
        previous = [("monitoring", "0010_alert_price_history")]
        executor.migrate(previous)
        source = executor.loader.project_state(previous).apps.get_model("monitoring", "TelegramSource")
        source.objects.create(name="Public", identifier="@legacy", is_authorized=True, public_username="legacy", cursor=42)
        source.objects.create(name="Private", identifier="-1000000000004", is_authorized=True, cursor=14)
        MigrationExecutor(connection).migrate(leaf)
        self.assertEqual(list(TelegramSource.objects.order_by("cursor").values_list(
            "public_audience", "cursor", "is_authorized",
        )), [(None, 14, True), (True, 42, True)])
        self.assertFalse(SourcePreference.objects.exists())
