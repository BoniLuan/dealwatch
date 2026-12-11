import io
import json
from email.parser import BytesParser
from email.policy import default
from http.client import IncompleteRead
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError
from socket import gaierror

from django.test import SimpleTestCase

from monitoring.bot import TelegramBot
from monitoring.models import Publication
from monitoring.notifications import TelegramMessage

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

    def test_dns_error_is_known_to_precede_sending(self):
        self.bot.opener.open.side_effect = URLError(gaierror("synthetic DNS failure"))
        outcome = self.bot.send(77, "Teste")
        self.assertTrue(outcome.not_sent)

    def test_get_updates_long_poll_includes_committed_offset(self):
        self.set_reply(200, {"ok": True, "result": [{"update_id": 19}]})
        updates, delay, error = self.bot.get_updates(19)
        self.assertEqual((updates, delay, error), ([{"update_id": 19}], 0, None))
        args, kwargs = self.bot.opener.open.call_args
        self.assertEqual(json.loads(args[0].data)["offset"], 19)
        self.assertEqual(json.loads(args[0].data)["timeout"], 20)
        self.assertEqual(kwargs["timeout"], 30)

    def test_photo_upload_is_multipart_with_html_and_inline_buttons(self):
        self.set_reply(200, {"ok": True, "result": {"message_id": 31}})
        message = TelegramMessage("Text", (("Ver publicação", "https://t.me/fixture/1"),), "<b>Preço</b>")
        binary = b"\xff\xd8JPEG"
        self.assertEqual(self.bot.send_photo(42, message, binary).message_id, 31)
        request = self.bot.opener.open.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/sendPhoto"))
        mime_header = ("Content-Type: " + request.get_header("Content-type") + "\r\n\r\n").encode()
        mime = BytesParser(policy=default).parsebytes(mime_header + request.data)
        parts = {part.get_param("name", header="content-disposition"): part for part in mime.iter_parts()}
        self.assertEqual(parts["photo"].get_payload(decode=True), binary)
        self.assertEqual(parts["photo"].get_content_type(), "image/jpeg")
        self.assertEqual(parts["chat_id"].get_payload(decode=True), b"42")
        self.assertEqual(parts["caption"].get_payload(decode=True), "<b>Preço</b>".encode())
        self.assertEqual(parts["parse_mode"].get_payload(decode=True), b"HTML")
        self.assertEqual(json.loads(parts["reply_markup"].get_payload(decode=True)), {
            "inline_keyboard": [[{"text": "Ver publicação", "url": "https://t.me/fixture/1"}]],
        })

    def test_only_verified_media_specific_rejection_allows_text_fallback(self):
        message = TelegramMessage("Text", (), "<b>Preço</b>")
        for code, body, expected, fallback in (
            (400, {"ok": False, "error_code": 400, "description": "Bad Request: IMAGE_PROCESS_FAILED"},
             Status.FAILED, True),
            (400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
             Status.FAILED, False),
            (400, {"ok": False, "error_code": 403, "description": "Bad Request: IMAGE_PROCESS_FAILED"},
             Status.UNCERTAIN, False),
            (200, {"ok": True, "result": {}}, Status.UNCERTAIN, False),
            (408, {"ok": False, "error_code": 408}, Status.UNCERTAIN, False),
        ):
            with self.subTest(code=code, body=body):
                self.set_reply(code, body)
                result = self.bot.send_photo(42, message, b"synthetic")
                self.assertEqual((result.status, result.media_rejected), (expected, fallback))
        self.bot.opener.open.side_effect = TimeoutError()
        result = self.bot.send_photo(42, message, b"synthetic")
        self.assertEqual(result.status, Status.UNCERTAIN)
        self.assertFalse(result.media_rejected)
