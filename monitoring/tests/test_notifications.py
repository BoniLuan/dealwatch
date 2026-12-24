from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

from django.test import SimpleTestCase, override_settings

from monitoring.bot import TelegramBot
from monitoring.models import Delivery
from monitoring.notifications import CAPTION_LIMIT, MESSAGE_LIMIT, format_notification
from monitoring.prices import interpret_offers


class NotificationFormatTests(SimpleTestCase):
    @override_settings(DEALWATCH_PUBLIC_URL="https://dealwatch.example.test/")
    def test_html_payload_inline_buttons_and_malicious_names(self):
        snapshot = interpret_offers("R$ 439,99 no Pix ou 10x R$ 45 sem juros")[0].price.snapshot()
        match = SimpleNamespace(name="<a href='https://bad.invalid'>&Oferta</a>", price_decision=snapshot)
        publication = SimpleNamespace(message_id=25, price_cents=4500)
        message = format_notification("<b>Fonte & Co.</b>", publication, "https://t.me/test_source/25", matches=[match])
        self.assertIn("&lt;b&gt;Fonte &amp; Co.&lt;/b&gt;", message.text)
        self.assertIn("&lt;a href=", message.text)
        self.assertIn("<b>R$ 439,99</b>", message.text)
        self.assertIn("R$ 450,00", message.text)
        bot = TelegramBot("synthetic")
        with patch.object(bot, "_request", return_value=(200, {"ok": True, "result": {"message_id": 103}})) as request:
            outcome = bot.send(15, message)
        self.assertEqual((outcome.status, outcome.message_id), (Delivery.Status.SENT, 103))
        method, payload = request.call_args.args
        self.assertEqual((method, payload["parse_mode"]), ("sendMessage", "HTML"))
        buttons = payload["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(buttons, [{"text": "Ver publicação", "url": "https://t.me/test_source/25"},
                                   {"text": "Abrir DealWatch", "url": "https://dealwatch.example.test/"}])

    def test_uncertainty_rate_limits_and_explicit_rejection_still_use_one_request(self):
        bot = TelegramBot("synthetic")
        message = format_notification("Fonte sintética", SimpleNamespace(message_id=25, price_cents=None))
        for response, status, wait in (
            ((None, {}), Delivery.Status.UNCERTAIN, 0),
            ((200, {"ok": True, "result": {"text": "malformed"}}), Delivery.Status.UNCERTAIN, 0),
            ((400, {"ok": False, "error_code": 400}), Delivery.Status.FAILED, 0),
            ((429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 6}}), Delivery.Status.FAILED, 6),
        ):
            with self.subTest(response=response):
                with patch.object(bot, "_request", return_value=response) as request:
                    outcome = bot.send(15, message)
                self.assertEqual((outcome.status, outcome.retry_after), (status, wait))
                request.assert_called_once()

    def test_budgets_and_invalid_buttons(self):
        matches = [
            SimpleNamespace(name="💥<&" * 250, price_decision=interpret_offers(f"R$ {1000 + i}")[0].price.snapshot())
            for i in range(20)
        ]
        publication = SimpleNamespace(message_id=10, price_cents=0)
        for caption, limit in ((False, MESSAGE_LIMIT), (True, CAPTION_LIMIT)):
            with self.subTest(caption=caption), override_settings(DEALWATCH_PUBLIC_URL="https://fake@bad.invalid/"):
                result = format_notification("💥<&" * 250, publication, "https://t.me.evil.invalid/a/10",
                                             matches=matches, caption=caption)
                self.assertLessEqual(len(result.text.encode("utf-16-le")) // 2, limit)
                html = ElementTree.fromstring(f"<message>{result.text}</message>")
                self.assertTrue({node.tag for node in html} <= {"b", "i", "code"})
                self.assertLessEqual(len("".join(html.itertext()).encode("utf-16-le")) // 2, limit)
                self.assertIn("não verificados", result.text)
                self.assertEqual(result.buttons, ())
                self.assertNotRegex(result.text, r"&(?:[^;\s<]{0,8})(?:\s|$)")
        for bad in ("javascript:alert(1)", "https://\tbad.invalid/", "http://bad.invalid/", "https://test.invalid/#secret"):
            with self.subTest(bad=bad), override_settings(DEALWATCH_PUBLIC_URL=bad):
                self.assertEqual(format_notification("Fonte", publication).buttons, ())

    def test_format_used_for_text_and_photo_with_separate_alert_prices(self):
        notebook = interpret_offers("🔥 R$ 2.050 (ou 12x de R$195)\n🏷 Cupom: EXEMPLO20")[0].price.snapshot()
        unknown = interpret_offers("Celular sem preço")[0].price.snapshot()
        # Snapshots may contain older or externally supplied values.
        notebook["coupon_code"] = "TECH<&>MELI"
        unknown["cap_unverified"] = True
        matches = [
            SimpleNamespace(name="Notebook <&>", price_decision=notebook),
            SimpleNamespace(name="Celular 💥", price_decision=unknown),
        ]
        publication = SimpleNamespace(message_id=25, price_cents=None)
        url = "https://t.me/test_source/25"
        message = format_notification("Loja <b>&", publication, url, matches=matches)
        caption = format_notification("Loja <b>&", publication, url, matches=matches, caption=True)
        for formatted in (message, caption):
            html = ElementTree.fromstring(f"<message>{formatted.text}</message>")
            text = "".join(html.itertext())
            self.assertIn("🏷️ DealWatch | Nova oportunidade", text)
            self.assertIn("🔔 Alertas:", text)
            self.assertIn("💰 R$ 2.050,00 · Notebook <&>", text)
            self.assertIn("💳 12× de R$ 195,00", text)
            self.assertIn("Total calculado: R$ 2.340,00", text)
            self.assertIn("🎟️ Cupom: TECH<&>MELI", text)
            self.assertEqual(html.find("code").text, "TECH<&>MELI")
            self.assertIn("Preço não identificado · Celular 💥", text)
            self.assertIn("O limite do alerta não pôde ser verificado.", text)
            self.assertIn("📢 Fonte: Loja <b>&", text)
            self.assertEqual(formatted.buttons, message.buttons)

        bot = TelegramBot("synthetic")
        reply = (200, {"ok": True, "result": {"message_id": 103}})
        with patch.object(bot, "_request", return_value=reply) as request:
            self.assertEqual(bot.send(15, message).status, Delivery.Status.SENT)
            method, payload = request.call_args.args
            self.assertEqual((method, payload["text"], payload["parse_mode"]), ("sendMessage", message.text, "HTML"))
            result = bot.send_photo(15, replace(message, caption=caption.text), b"jpeg")
            self.assertEqual(result.status, Delivery.Status.SENT)
            method, photo_payload = request.call_args.args
            self.assertEqual((method, photo_payload["caption"], photo_payload["parse_mode"]),
                             ("sendPhoto", caption.text, "HTML"))
            self.assertEqual(photo_payload["reply_markup"], payload["reply_markup"])
