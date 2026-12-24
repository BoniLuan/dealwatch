import asyncio
from datetime import timedelta
from unittest.mock import Mock, patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from monitoring.bot import DeliveryResult, TelegramBot
from monitoring.bot_control import (
    CHECK_LIFETIME, COMMANDS, CommandLimiter, State, _claim_check, check_state,
    control_message, recover_checks, request_check, send_check,
)
from monitoring.integrated import db_call, poll_bot
from monitoring.linking import apply_updates, current_offset, issue_code, redeem_code, unlink
from monitoring.models import Delivery, TelegramConnectionCheck, TelegramLink, UsedLinkCode, WorkerState


def bot_update(update_id, chat_id, text, **extra):
    return {"update_id": update_id, "message": {
        "from": {"id": chat_id}, "chat": {"id": chat_id, "type": "private"}, "text": text, **extra,
    }}


class BotInteractionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = get_user_model().objects.create_user("check-alpha")
        cls.bob = get_user_model().objects.create_user("check-beta")
        WorkerState.objects.create(bot_id=1234)

    def test_start_explains_link_states_without_replacing_a_link(self):
        code = issue_code(self.alice)
        expired = issue_code(self.bob)
        now = timezone.now()
        TelegramLink.objects.filter(user=self.bob).update(expires_at=now)
        updates = [
            bot_update(1, 11, "/start"),
            bot_update(2, 11, "/start invalid"),
            bot_update(3, 22, f"/start {expired}"),
            bot_update(4, 11, f"/start {code}"),
            bot_update(5, 11, "/start"),
            bot_update(6, 11, f"/start {code}"),
        ]
        self.assertEqual(apply_updates(updates, now), [
            (11, "unlinked"), (11, "invalid"), (22, "expired"), (11, "linked"),
            (11, "already_linked"), (11, "used"),
        ])
        self.assertEqual(TelegramLink.objects.get(user=self.alice).chat_id, 11)
        self.assertIsNone(TelegramLink.objects.get(user=self.bob).chat_id)
        self.assertEqual(UsedLinkCode.objects.count(), 1)
        self.assertEqual(apply_updates(updates, now), [])
        self.assertEqual(current_offset(now), 7)
        fresh = issue_code(self.bob)
        self.assertEqual(apply_updates([bot_update(7, 11, f"/start {fresh}")], now), [(11, "already_linked")])
        self.assertIsNone(TelegramLink.objects.get(user=self.bob).chat_id)
        for kind in ("invalid", "expired", "used", "linked"):
            self.assertNotIn(code, control_message(kind).text)

    @override_settings(DEALWATCH_PUBLIC_URL="https://dealwatch.example.test/")
    def test_commands_require_private_sender_and_explain_unlinked_state(self):
        redeem_code(issue_code(self.alice), 11, timezone.now())
        updates = [
            bot_update(1, 11, "/status"), bot_update(2, 22, "/teste"),
            bot_update(3, 11, "/teste"), bot_update(4, 22, "/ajuda@ExampleBot"),
            bot_update(5, 22, "/ajuda@OtherBot"),
            bot_update(6, 11, "/status", **{"from": {"id": 22}}),
            bot_update(7, 11, "/ajuda", chat={"id": 11, "type": "group"}),
        ]
        self.assertEqual(apply_updates(updates, timezone.now(), bot_username="examplebot"), [
            (11, "already_linked"), (22, "test_unlinked"), (11, "test"), (22, "help"),
        ])
        self.assertTrue(any(link.endswith("/guia/") for _, link in control_message("help").buttons))
        self.assertFalse(Delivery.objects.exists())

    def test_command_rate_limit_bounds_work_and_reuses_decision_when_database_retries(self):
        limiter = CommandLimiter()
        admit = limiter.batch(100)
        self.assertTrue(admit(1, 11, "start", False))
        self.assertTrue(admit(1, 11, "start", False))
        self.assertFalse(admit(2, 11, "status", False))
        self.assertTrue(admit(3, 11, "start", True))
        self.assertTrue(admit(4, 11, "teste", False))
        for index in range(5, 10):
            self.assertTrue(admit(index, index, "ajuda", False))
        self.assertFalse(admit(10, 55, "status", False))
        self.assertFalse(limiter.batch(120)(11, 11, "teste", False))
        self.assertTrue(limiter.batch(161)(12, 11, "teste", False))

    def test_poll_sends_link_confirmation_only_after_commit_and_skips_replayed_update(self):
        code = issue_code(self.alice)
        event = bot_update(1, 11, f"/start {code}")
        bot = Mock()
        bot.get_updates.side_effect = [([event], 0, None), ([event], 0, None), asyncio.CancelledError()]

        def check_reply(chat_id, message):
            self.assertEqual(chat_id, 11)
            self.assertIn("Vinculação concluída", message.text)
            self.assertEqual(TelegramLink.objects.get(user=self.alice).chat_id, 11)
            return DeliveryResult(Delivery.Status.SENT)

        # The call itself is mocked. Database assertions run on the request thread.
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT)
        original = bot.send
        async def to_thread(call, *args):
            if call is original:
                await db_call(check_reply, *args)
            return call(*args)

        with patch("monitoring.integrated.asyncio.to_thread", side_effect=to_thread):
            with self.assertRaises(asyncio.CancelledError):
                async_to_sync(poll_bot)(bot, db_call)
        self.assertEqual(bot.send.call_count, 1)
        self.assertEqual([call.args[0] for call in bot.get_updates.call_args_list], [None, 2, 2])

    def test_native_menu_is_updated_only_when_different_and_verified(self):
        bot = TelegramBot("synthetic")
        commands = [{"command": name, "description": description} for name, description in COMMANDS]
        with patch.object(bot, "_request", side_effect=[
            (200, {"ok": True, "result": []}), (200, {"ok": True, "result": True}),
            (200, {"ok": True, "result": commands}),
        ]) as request:
            self.assertTrue(bot.sync_private_commands(COMMANDS))
        self.assertEqual(request.call_args_list[1].args, (
            "setMyCommands", {"scope": {"type": "all_private_chats"}, "commands": commands},
        ))
        with patch.object(bot, "_request", return_value=(503, {})) as request:
            self.assertFalse(bot.sync_private_commands(COMMANDS))
            request.assert_called_once()

    def test_portal_csrf_and_isolation_with_account_cooldown(self):
        redeem_code(issue_code(self.alice), 11, timezone.now())
        redeem_code(issue_code(self.bob), 22, timezone.now())
        client = Client(enforce_csrf_checks=True)
        target = reverse("monitoring:telegram_test")
        page = reverse("monitoring:telegram")
        self.assertEqual(client.get(target).status_code, 302)
        client.force_login(self.alice)
        self.assertEqual(client.get(target).status_code, 405)
        self.assertEqual(client.post(target).status_code, 403)
        self.assertContains(client.get(page), "Testar conexão")
        post = {"csrfmiddlewaretoken": client.cookies["csrftoken"].value, "user_id": self.bob.pk, "chat_id": 22}
        self.assertRedirects(client.post(target, post), page)
        check = TelegramConnectionCheck.objects.get()
        self.assertEqual(check.pk, self.alice.pk)
        self.assertContains(client.get(page), "Teste solicitado")
        self.assertRedirects(client.post(target, post), page)
        self.assertEqual(TelegramConnectionCheck.objects.get().requested_at, check.requested_at)
        self.client.force_login(self.bob)
        self.assertNotContains(self.client.get(page, {"user_id": self.alice.pk}), "Teste solicitado")
        self.assertIn("no-store", self.client.get(page, headers={"X-DealWatch-Fragment": "telegram-check"})["Cache-Control"])

        bot = Mock()
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=182)
        async_to_sync(send_check)(bot, db_call)
        async_to_sync(send_check)(bot, db_call)
        bot.send.assert_called_once()
        self.assertEqual(bot.send.call_args.args[0], 11)
        self.assertContains(client.get(page), "Comunicação confirmada")
        self.assertFalse(Delivery.objects.exists())

    def test_portal_status_for_rejection_timeout_expiry_and_interruption(self):
        now = timezone.now()
        self.assertEqual(request_check(self.alice, now), "unlinked")
        redeem_code(issue_code(self.alice), 11, now)
        bot = Mock()
        for result, status in (
            (DeliveryResult(Delivery.Status.FAILED, error_code=403), State.BLOCKED),
            (DeliveryResult(Delivery.Status.FAILED, error_code=429, retry_after=30), State.FAILED),
            (DeliveryResult(Delivery.Status.UNCERTAIN), State.UNCERTAIN),
        ):
            with self.subTest(status=status):
                TelegramConnectionCheck.objects.all().delete()
                request_check(self.alice, now)
                bot.send.return_value = result
                self.assertEqual(async_to_sync(send_check)(bot, db_call), result.retry_after)
                self.assertEqual(TelegramConnectionCheck.objects.get().state, status)
        TelegramConnectionCheck.objects.all().delete()
        request_check(self.alice, now - CHECK_LIFETIME - timedelta(seconds=1))
        link = TelegramLink.objects.get(user=self.alice)
        self.assertEqual(check_state(self.alice, link.pk, now), State.EXPIRED)
        self.assertIsNone(_claim_check(now))
        request_check(self.alice, now)
        self.assertIsNotNone(_claim_check(now))
        recover_checks()
        self.assertEqual(check_state(self.alice, link.pk, now), State.UNCERTAIN)
        self.assertIsNone(_claim_check(now))

    def test_queued_check_cannot_follow_a_replaced_link(self):
        now = timezone.now()
        redeem_code(issue_code(self.alice), 11, now)
        request_check(self.alice, now)
        unlink(self.alice)
        redeem_code(issue_code(self.alice), 33, now)
        self.assertEqual(request_check(self.alice, now), "limited")
        bot = Mock()
        async_to_sync(send_check)(bot, db_call)
        bot.send.assert_not_called()
        self.assertIsNone(check_state(self.alice, TelegramLink.objects.get(user=self.alice).pk, now))
