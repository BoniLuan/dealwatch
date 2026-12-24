import re
from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from monitoring.linking import apply_updates, current_offset, digest, issue_code, redeem_code
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState


def update(id, chat, code, chat_type="private", sender_id=None):
    return {"update_id": id, "message": {
        "from": {"id": sender_id or chat}, "chat": {"type": chat_type, "id": chat},
        "text": f"/start {code}",
    }}


@override_settings(TELEGRAM_BOT_USERNAME="DealWatchExampleBot")
class LinkingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = get_user_model().objects.create_user("alice")
        cls.bob = get_user_model().objects.create_user("bob")
        WorkerState.objects.create(bot_id=123456)

    def test_one_time_token_is_hashed_and_offset_committed(self):
        code = issue_code(self.alice)
        self.assertEqual(len(code), 43)
        link = TelegramLink.objects.get(user=self.alice)
        self.assertEqual(link.code_digest, digest(code))
        now = timezone.now()
        apply_updates([update(9, 42, code)], now)
        link.refresh_from_db()
        self.assertEqual(link.chat_id, 42)
        self.assertIsNone(link.code_digest)
        self.assertEqual(current_offset(now), 10)
        apply_updates([update(9, 43, code), update(10, 44, code)], now)
        link.refresh_from_db()
        self.assertEqual(link.chat_id, 42)
        self.assertEqual(current_offset(now), 11)

    def test_expired_replaced_or_disabled_requests_cannot_link(self):
        old = issue_code(self.alice)
        new = issue_code(self.alice)
        self.assertFalse(redeem_code(old, 42, timezone.now()))
        self.assertFalse(redeem_code(new, 42, timezone.now() + timedelta(minutes=11)))
        self.alice.is_active = False
        self.alice.save()
        self.assertFalse(redeem_code(new, 42, timezone.now()))

    def test_private_sender_and_unique_chat(self):
        first = issue_code(self.alice)
        second = issue_code(self.bob)
        now = timezone.now()
        apply_updates([update(1, 42, first, "group"), update(2, 42, first, sender_id=19)], now)
        self.assertFalse(TelegramLink.objects.filter(chat_id__isnull=False).exists())
        apply_updates([update(3, 42, first), update(4, 42, second)], now)
        self.assertEqual(TelegramLink.objects.get(chat_id=42).user, self.alice)
        self.assertFalse(TelegramLink.objects.filter(user=self.bob, chat_id__isnull=False).exists())

    def test_offset_resets_after_bot_inactivity(self):
        old = timezone.now() - timedelta(days=7)
        apply_updates([update(9990, 42, "invalid")], old)
        now = timezone.now()
        self.assertIsNone(current_offset(now))
        code = issue_code(self.bob)
        apply_updates([update(8, 42, code)], now)
        self.assertEqual(current_offset(now), 9)
        self.assertEqual(TelegramLink.objects.get(chat_id=42).user, self.bob)

    def test_web_link_and_unlink_enforce_csrf_through_ssh_tunnel(self):
        origin = "http://127.0.0.1:18089"
        url = reverse("monitoring:telegram")
        web = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:18089", SERVER_PORT="18088")
        self.assertEqual(web.get(url).status_code, 302)
        web.force_login(self.alice)
        page = web.get(url)
        self.assertEqual(page.headers["Referrer-Policy"], "same-origin")
        token_pattern = r'<input type="hidden" name="csrfmiddlewaretoken" value="([^"]+)"'
        token = re.search(token_pattern, page.content.decode().split('class="form-actions"', 1)[1])[1]
        form = {"csrfmiddlewaretoken": token}
        for invalid_origin in ("null", "http://127.0.0.1:18088", "https://example.org"):
            with self.subTest(origin=invalid_origin):
                self.assertEqual(web.post(url, form, HTTP_ORIGIN=invalid_origin).status_code, 403)
        self.assertEqual(web.post(url, HTTP_ORIGIN=origin).status_code, 403)
        cookie = web.cookies.pop("csrftoken")
        self.assertEqual(web.post(url, form, HTTP_ORIGIN=origin).status_code, 403)
        web.cookies["csrftoken"] = cookie
        self.assertFalse(TelegramLink.objects.filter(user=self.alice).exists())

        response = web.post(url, form, HTTP_ORIGIN=origin)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(response.headers["Referrer-Policy"], "same-origin")
        self.assertContains(response, 'rel="noreferrer" referrerpolicy="no-referrer"')
        code = re.search(r"start=([A-Za-z0-9_-]{43})", response.content.decode())[1]
        self.assertTrue(redeem_code(code, 42, timezone.now()))
        linked_page = web.get(url)
        self.assertContains(linked_page, "Chat vinculado")
        self.assertEqual(linked_page.headers["Referrer-Policy"], "same-origin")
        self.assertIsNone(issue_code(self.alice))

        target = reverse("monitoring:unlink")
        confirmation = web.get(target)
        self.assertContains(confirmation, "Desvincular Telegram")
        self.assertTrue(TelegramLink.objects.filter(user=self.alice).exists())
        token = re.search(token_pattern, confirmation.content.decode().split('class="form-actions"', 1)[1])[1]
        form = {"csrfmiddlewaretoken": token}
        self.assertEqual(web.post(target, HTTP_ORIGIN=origin).status_code, 403)
        self.assertEqual(web.post(target, form, HTTP_ORIGIN="null").status_code, 403)
        self.assertTrue(TelegramLink.objects.filter(user=self.alice).exists())
        self.assertRedirects(web.post(target, form, HTTP_ORIGIN=origin), url)
        self.assertFalse(TelegramLink.objects.filter(user=self.alice).exists())

        logout = reverse("logout")
        page = web.get(url)
        logout_form = page.content.decode().split(f'action="{logout}"', 1)[1].split("</form>", 1)[0]
        form = {"csrfmiddlewaretoken": re.search(token_pattern, logout_form)[1]}
        self.assertEqual(web.post(logout, form, HTTP_ORIGIN="null").status_code, 403)
        self.assertRedirects(web.post(logout, form, HTTP_ORIGIN=origin), reverse("home"))

    def test_https_link_checks_referer_when_origin_is_absent(self):
        url = reverse("monitoring:telegram")
        web = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:18089")
        web.force_login(self.alice)
        web.get(url, secure=True)
        form = {"csrfmiddlewaretoken": web.cookies["csrftoken"].value}
        self.assertEqual(web.post(url, form, secure=True).status_code, 403)
        self.assertEqual(web.post(url, form, secure=True, HTTP_REFERER="https://example.org/").status_code, 403)
        self.assertFalse(TelegramLink.objects.filter(user=self.alice).exists())
        self.assertEqual(web.post(url, form, secure=True, HTTP_REFERER=f"https://127.0.0.1:18089{url}").status_code, 200)

    def test_history_is_authenticated_and_filtered_by_user(self):
        source = TelegramSource.objects.create(
            name="Source", identifier="@source", is_authorized=True, allow_public_links=True,
            public_username="source",
        )
        info = CollectedPublication.objects.create(source=source, peer_id=-100001, message_id=42,
                                                    published_at=timezone.now(), price_cents=199990,
                                                    public_username="source")
        for user, title in [(self.alice, "Alice alert"), (self.bob, "Bob alert")]:
            delivery = Delivery.objects.create(
                publication=info, user=user, link_id_at_match=1, linked_at_match=timezone.now(),
            )
            AlertMatch.objects.create(delivery=delivery, name=title, alert_updated_at=timezone.now())
        url = reverse("monitoring:history")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.alice)
        response = self.client.get(url)
        self.assertContains(response, "Alice alert")
        self.assertNotContains(response, "Bob alert")
        self.assertContains(response, "1.999,90")
        self.assertContains(response, "https://t.me/source/42")
        source.allow_public_links = False
        source.save(update_fields=["allow_public_links"])
        self.assertNotContains(self.client.get(url), "https://t.me/source/42")

    def test_history_renders_sao_paulo_date_and_preserves_utc_on_disk(self):
        source = TelegramSource.objects.create(name="Clock", identifier="@clock")
        publication = CollectedPublication.objects.create(
            source=source, peer_id=-100099, message_id=9,
            published_at=datetime(2026, 12, 10, 1, 30, tzinfo=UTC),
        )
        Delivery.objects.create(
            publication=publication, user=self.alice, link_id_at_match=1, linked_at_match=timezone.now(),
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse("monitoring:history"))
        self.assertContains(response, 'datetime="2026-12-09T22:30:00-03:00"')
        self.assertContains(response, "09/12/2026 22:30")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT strftime('%%Y-%%m-%%d %%H:%%M:%%S', published_at) "
                "FROM monitoring_collectedpublication WHERE id = %s", [publication.pk],
            )
            self.assertEqual(cursor.fetchone()[0], "2026-12-10 01:30:00")

    def test_link_request_cannot_act_for_another_user(self):
        now = timezone.now()
        redeem_code(issue_code(self.bob), 43, now)
        self.client.force_login(self.alice)
        target = reverse("monitoring:telegram")
        self.assertContains(self.client.get(target, {"user_id": self.bob.pk}), "Nenhum chat vinculado")
        response = self.client.post(target, {"user_id": self.bob.pk, "chat_id": 43})
        self.assertContains(response, "Abrir bot do DealWatch")
        self.assertIsNone(TelegramLink.objects.get(user=self.alice).chat_id)
        self.assertEqual(TelegramLink.objects.get(user=self.bob).chat_id, 43)

    def test_unlink_cannot_remove_another_users_chat(self):
        redeem_code(issue_code(self.alice), 42, timezone.now())
        redeem_code(issue_code(self.bob), 43, timezone.now())
        self.client.force_login(self.alice)
        self.assertRedirects(
            self.client.post(reverse("monitoring:unlink"), {"user_id": self.bob.pk, "chat_id": 43}),
            reverse("monitoring:telegram"),
        )
        self.assertFalse(TelegramLink.objects.filter(user=self.alice).exists())
        self.assertEqual(TelegramLink.objects.get(user=self.bob).chat_id, 43)

    def test_unlink_dialog_get_preserves_link_and_explicit_post_unlinks(self):
        headers = {"X-DealWatch-Fragment": "dialog"}
        redeem_code(issue_code(self.alice), 42, timezone.now())
        self.client.force_login(self.alice)
        target = reverse("monitoring:unlink")
        self.assertContains(self.client.get(target, headers=headers), "data-dialog-initial")
        self.assertTrue(TelegramLink.objects.filter(user=self.alice, chat_id=42).exists())
        response = self.client.post(target, headers=headers)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["X-DealWatch-Location"], reverse("monitoring:telegram"))
        self.assertFalse(TelegramLink.objects.filter(user=self.alice).exists())
        self.assertContains(self.client.get(response.headers["X-DealWatch-Location"]), "Telegram desvinculado.")
