import io
import json
from http.client import IncompleteRead
from unittest.mock import MagicMock
from urllib.error import HTTPError

from django.test import SimpleTestCase

from monitoring.bot import TelegramBot
from monitoring.models import Publication

Status = Publication.Status


class BotTests(SimpleTestCase):
    def setUp(self):
        self.bot = TelegramBot("123456:synthetic")
        self.bot.opener = MagicMock()

    def set_reply(self, status, data):
        response = self.bot.opener.open.return_value
        response.code = status
        response.read.return_value = json.dumps(data).encode()

    def test_bot_accepts_a_valid_message_id(self):
        self.set_reply(200, {"ok": True, "result": {"message_id": 3}})
        result = self.bot.send(77, "Teste")
        self.assertEqual(result.status, Status.SENT)
        self.assertEqual(result.message_id, 3)

    def test_explicit_rejection_is_failed(self):
        self.bot.opener.open.side_effect = HTTPError(
            "ignored", 403, "forbidden", {}, io.BytesIO(b'{"ok":false,"error_code":403}')
        )
        self.assertEqual(self.bot.send(77, "Teste").status, Status.FAILED)

    def test_429_preserves_retry_after(self):
        self.set_reply(429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 45}})
        result = self.bot.send(77, "Teste")
        self.assertEqual(result.status, Status.FAILED)
        self.assertEqual(result.retry_after, 45)

    def test_timeout_and_incomplete_response_are_uncertain(self):
        for error in (TimeoutError(), IncompleteRead(b"partial")):
            with self.subTest(error=type(error)):
                self.bot.opener.open.side_effect = error
                self.assertEqual(self.bot.send(77, "Teste").status, Status.UNCERTAIN)

    def test_server_failure_and_malformed_success_are_uncertain(self):
        for status, data in [(500, {"ok": False}), (200, {"ok": True, "result": {}})]:
            with self.subTest(status=status):
                self.set_reply(status, data)
                self.assertEqual(self.bot.send(77, "Teste").status, Status.UNCERTAIN)

    def test_chat_discovery_only_uses_private_start_messages(self):
        self.set_reply(200, {"ok": True, "result": [
            {"message": {"text": "/start", "chat": {"type": "private", "id": 940}}},
            {"message": {"text": "hi", "chat": {"type": "private", "id": 950}}},
            {"message": {"text": "/start", "chat": {"type": "group", "id": -100}}},
        ]})
        self.assertEqual(self.bot.started_chats(), {940})
