import asyncio
from datetime import timedelta
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from telethon.extensions import BinaryReader
from telethon.tl.types import (
    Channel, ChatPhotoEmpty, Message, MessageMediaPhoto, MessageMediaWebPage, PeerChannel, Photo, PhotoCachedSize,
    PhotoSize, PhotoSizeProgressive, PhotoStrippedSize, WebPageEmpty,
)

from alerts.models import Alert
from monitoring.bot import DeliveryResult
from monitoring.collection import persist_page, prepare_page
from monitoring.delivery import MEDIA_WAIT, claim_next, finish_delivery, send_claimed, start_worker
from monitoring.integrated import db_call, run_worker
from monitoring.media_jobs import acquire_one, observe_protection, prune_media, reserve, resume_interrupted
from monitoring.models import CollectedPublication, Delivery, PublicationPhoto, TelegramLink, TelegramSource
from monitoring.private_media import (
    BoundedBuffer, MAX_INPUT, MAX_OUTPUT, MediaError, optimize_photo, read_photo, sweep_files, write_photo,
)


def synthetic_picture(*, size=(1100, 660), mode="RGB", fmt="JPEG", **kwargs):
    content = BytesIO()
    Image.new(mode, size, "#ef752b").save(content, format=fmt, **kwargs)
    return content.getvalue()


class ConversionTests(SimpleTestCase):
    def test_orientation_proportion_transparency_and_stripping(self):
        exif = Image.Exif()
        exif[274] = 6
        output = optimize_photo(synthetic_picture(exif=exif.tobytes()))
        self.assertEqual((output.width, output.height), (384, 640))
        self.assertLessEqual(len(output.content), MAX_OUTPUT)
        with Image.open(BytesIO(output.content)) as image:
            self.assertEqual((image.format, image.mode, len(image.getexif())), ("JPEG", "RGB", 0))
        output = optimize_photo(synthetic_picture(size=(17, 30), mode="RGBA", fmt="PNG"))
        self.assertEqual((output.width, output.height), (17, 30))

    def test_invalid_disguised_huge_and_animated(self):
        png = BytesIO()
        Image.new("RGB", (8, 8)).save(png, format="PNG", save_all=True,
                                      append_images=[Image.new("RGB", (8, 8), "red")])
        for content, reason in (
            (b"not really a .jpg", "invalid_image"),
            (synthetic_picture(fmt="GIF"), "invalid_image"),
            (synthetic_picture(size=(2001, 2000)), "pixels"),
            (b"x" * (MAX_INPUT + 1), "input_size"),
            (png.getvalue(), "animated"),
        ):
            with self.subTest(reason=reason), self.assertRaisesMessage(MediaError, reason):
                optimize_photo(content)
        with BoundedBuffer() as file, self.assertRaisesMessage(MediaError, "input_size"):
            file.write(b"x" * (MAX_INPUT + 1))


class PrivateMediaTests(TransactionTestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.override = override_settings(PRIVATE_MEDIA_DIR=Path(self.directory.name))
        self.override.enable()
        self.addCleanup(self.override.disable)
        users = get_user_model().objects
        self.reader = users.create_user("reader")
        self.other = users.create_user("other")
        self.guest = users.create_user("no-delivery")
        self.source = TelegramSource.objects.create(
            name="Synthetic", identifier="@media_fixture", is_authorized=True, peer_id=-1000000000123,
            cursor=0, media_storage=True, media_history=True, media_unprotected=True,
        )
        self.channel = Channel(id=123, title="Synthetic", photo=ChatPhotoEmpty(), date=timezone.now(),
                               broadcast=True, noforwards=False)
        self.source.allowed_users.add(self.reader, self.other)
        for owner in (self.reader, self.other):
            Alert.objects.create(owner=owner, name="SSD", required_terms="SSD")
            TelegramLink.objects.create(user=owner, chat_id=100 + owner.pk, linked_at=timezone.now())

    def message(self, number=1, **overrides):
        image = Photo(id=1, access_hash=2, file_reference=b"", date=timezone.now(), dc_id=2,
                      sizes=[PhotoSize(type="m", w=640, h=384, size=12000)])
        return SimpleNamespace(**({
            "id": number, "date": timezone.now(), "message": "SSD 1 TB R$ 499",
            "noforwards": False, "grouped_id": None, "media": MessageMediaPhoto(photo=image),
        } | overrides))

    def persist(self, *posts, username=""):
        self.source.refresh_from_db()
        persist_page(self.source, prepare_page(posts), username, max(post.id for post in posts), timezone.now(), False)

    def fake_client(self, post, download=None):
        async def default_download(message, *, file, thumb):
            file.write(synthetic_picture())
        return SimpleNamespace(
            get_entity=AsyncMock(return_value=self.channel), get_messages=AsyncMock(return_value=post),
            download_media=AsyncMock(side_effect=download or default_download),
        )

    def acquire(self, client):
        return async_to_sync(acquire_one)(client, db_call)

    def test_worker_consumes_queued_telegram_photo_and_sends_it(self):
        self.source.media_telegram = True
        self.source.save(update_fields=["media_telegram"])
        self.other.is_active = False
        self.other.save(update_fields=["is_active"])
        fixture = self.message()
        fixture.media.photo.sizes = [
            PhotoSize(type="m", w=89, h=72, size=3000),
            PhotoStrippedSize(type="i", bytes=b"thumbnail"),
        ]
        message = Message(
            id=fixture.id, peer_id=PeerChannel(self.channel.id), date=fixture.date,
            message=fixture.message, media=fixture.media,
        )
        post = BinaryReader(bytes(message)).tgread_object()
        self.assertIs(post.noforwards, False)
        telegram = self.fake_client(post)
        telegram.is_connected = Mock(return_value=True)
        telegram.disconnect = AsyncMock()
        bot = Mock()
        bot.send_photo.return_value = DeliveryResult(Delivery.Status.SENT, message_id=120)

        async def collect(client, db):
            await db(self.persist, post)
            await asyncio.Future()

        async def poll(bot, db):
            await asyncio.Future()

        async def exercise_worker():
            loop = asyncio.get_running_loop()
            with (
                patch("monitoring.integrated.collect_forever", collect),
                patch("monitoring.integrated.poll_bot", poll),
                patch.object(loop, "add_signal_handler") as add_handler,
                patch.object(loop, "remove_signal_handler"),
            ):
                worker = asyncio.create_task(run_worker(telegram, bot, 99))
                try:
                    deadline = loop.time() + 3
                    while loop.time() < deadline and not worker.done():
                        if await db_call(Delivery.objects.filter(status=Delivery.Status.SENT).exists):
                            break
                        await asyncio.sleep(0.05)
                finally:
                    if add_handler.call_args:
                        add_handler.call_args.args[1]()
                    await asyncio.wait_for(worker, timeout=3)

        async_to_sync(exercise_worker)()
        photo = PublicationPhoto.objects.get()
        self.assertEqual((photo.state, photo.attempts), (PublicationPhoto.State.READY, 1))
        self.assertEqual(Delivery.objects.get().bot_message_id, 120)
        telegram.download_media.assert_awaited_once()
        self.assertEqual(telegram.download_media.await_args.kwargs["thumb"], "m")
        telegram.disconnect.assert_awaited_once()
        bot.send_photo.assert_called_once()
        bot.send.assert_not_called()

    def test_one_job_and_file_for_both_recipients_and_private_view(self):
        post = self.message()
        self.persist(post)
        self.persist(post)
        telegram = self.fake_client(post)
        self.assertTrue(self.acquire(telegram))
        self.assertFalse(self.acquire(telegram))
        telegram.download_media.assert_awaited_once()
        photo = PublicationPhoto.objects.get()
        self.assertEqual(photo.state, PublicationPhoto.State.READY)
        self.assertEqual(list(Path(self.directory.name).glob("*.jpg")), [Path(self.directory.name) / f"{photo.key}.jpg"])
        self.assertEqual(len(read_photo(photo.key, digest=photo.digest)), photo.byte_size)
        self.assertEqual((photo.width, photo.height), (640, 384))
        deliveries = {row.user_id: row for row in Delivery.objects.all()}
        url = reverse("monitoring:history_photo", args=[deliveries[self.reader.pk].pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.guest)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.reader)
        response = self.client.get(url)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertContains(self.client.get(reverse("monitoring:history")), url)
        larger = reverse("monitoring:enlarge_photo", args=[deliveries[self.reader.pk].pk])
        self.assertContains(self.client.get(larger), url)
        Delivery.objects.filter(pk=deliveries[self.reader.pk].pk).update(hidden_at=timezone.now())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(larger).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(larger).status_code, 404)
        other_url = reverse("monitoring:history_photo", args=[deliveries[self.other.pk].pk])
        self.assertEqual(self.client.get(other_url).status_code, 200)

    def test_noneligible_and_unverified_posts_never_enqueue(self):
        posts = [
            self.message(1, noforwards=True), self.message(2, grouped_id=1),
            self.message(3, media=MessageMediaWebPage(webpage=WebPageEmpty(id=1))),
            self.message(4, message="No alert R$ 499"), self.message(5, noforwards=None),
        ]
        self.persist(*posts)
        self.assertFalse(PublicationPhoto.objects.exists())
        TelegramSource.objects.filter(pk=self.source.pk).update(media_unprotected=None)
        self.persist(self.message(6))
        TelegramSource.objects.filter(pk=self.source.pk).update(media_unprotected=True, media_storage=False)
        self.persist(self.message(7))
        self.assertFalse(PublicationPhoto.objects.exists())

    def test_channel_protection_revocation_and_cleanup(self):
        post = self.message()
        self.persist(post)
        self.assertTrue(self.acquire(self.fake_client(post)))
        photo = PublicationPhoto.objects.get()
        delivery = Delivery.objects.get(user=self.reader)
        self.client.force_login(self.reader)
        url = reverse("monitoring:history_photo", args=[delivery.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        TelegramSource.objects.filter(pk=self.source.pk).update(media_history=False)
        self.assertEqual(self.client.get(url).status_code, 404)
        TelegramSource.objects.filter(pk=self.source.pk).update(media_history=True)
        observe_protection(self.source, True)
        self.assertEqual(self.client.get(url).status_code, 404)
        observe_protection(self.source, False)
        self.assertEqual(self.client.get(url).status_code, 404)
        sweep_files(prune_media(timezone.now()), grace=0)
        self.assertFalse(list(Path(self.directory.name).iterdir()))
        photo.refresh_from_db()
        self.assertEqual(photo.state, PublicationPhoto.State.REVOKED)

    def test_timeout_quota_invalid_and_absent_storage_leave_telegram_delivery(self):
        async def slow(*args, **kwargs):
            await asyncio.sleep(2)
        async def invalid(message, *, file, thumb):
            file.write(b"not an image")
        for number, expected in enumerate(("timeout", "quota", "invalid_image", "storage"), 1):
            post = self.message(number)
            self.persist(post)
            client = self.fake_client(post, slow if expected == "timeout" else invalid if expected == "invalid_image" else None)
            with self.settings(
                PRIVATE_MEDIA_QUOTA=1 if expected == "quota" else 256 * 1024**2,
                PRIVATE_MEDIA_DIR=Path(self.directory.name) / "missing" if expected == "storage" else Path(self.directory.name),
            ), patch("monitoring.media_jobs.ACQUISITION_TIMEOUT", 0.05 if expected == "timeout" else 5):
                self.assertTrue(self.acquire(client))
            photo = PublicationPhoto.objects.get(publication__message_id=number)
            self.assertEqual((photo.state, photo.reason), (PublicationPhoto.State.FAILED, expected))
        self.assertEqual(Delivery.objects.filter(status=Delivery.Status.PENDING).count(), 8)
        self.assertFalse(list(Path(self.directory.name).iterdir()))

    def test_interruption_recovers_atomic_file_and_sweeps_orphan_and_expired(self):
        post = self.message()
        self.persist(post)
        reserved = reserve(timezone.now())
        write_photo(reserved.key, optimize_photo(synthetic_picture()))
        self.assertIsNone(reserve(timezone.now()))
        resume_interrupted(timezone.now())
        telegram = self.fake_client(post)
        self.assertTrue(self.acquire(telegram))
        telegram.download_media.assert_not_called()
        photo = PublicationPhoto.objects.get()
        write_photo("1" * 32, optimize_photo(synthetic_picture()))
        sweep_files(prune_media(timezone.now()), grace=0)
        self.assertEqual(len(list(Path(self.directory.name).glob("*.jpg"))), 1)
        CollectedPublication.objects.filter(pk=photo.publication_id).update(published_at=timezone.now() - timedelta(days=91))
        sweep_files(prune_media(timezone.now()), grace=0)
        self.assertFalse(list(Path(self.directory.name).iterdir()))

    def test_single_reservation_and_paused_alert_prevents_new_download(self):
        self.persist(self.message(1), self.message(2))
        self.assertIsNotNone(reserve(timezone.now()))
        self.assertIsNone(reserve(timezone.now()))
        resume_interrupted(timezone.now())
        Alert.objects.update(is_active=False)
        client = self.fake_client(self.message())
        self.assertFalse(self.acquire(client))
        client.download_media.assert_not_called()

    def test_revocation_during_download_and_unsafe_path(self):
        post = self.message()
        self.persist(post)

        async def revoked(message, *, file, thumb):
            await db_call(TelegramSource.objects.filter(pk=self.source.pk).update, media_storage=False)
            file.write(synthetic_picture())

        telegram = self.fake_client(post, revoked)
        self.assertTrue(self.acquire(telegram))
        self.assertEqual(PublicationPhoto.objects.get().reason, "revoked")
        self.assertFalse(list(Path(self.directory.name).iterdir()))
        with self.assertRaisesMessage(MediaError, "invalid_key"):
            read_photo("../not-a-key")
        key = "a" * 32
        os.symlink("/dev/null", Path(self.directory.name) / f"{key}.jpg")
        with self.assertRaises(OSError):
            read_photo(key)

    def test_progressive_thumb_is_passed_by_type_and_cached_thumb_needs_no_download(self):
        progressive = self.message()
        progressive.media.photo.sizes = [PhotoSizeProgressive(type="x", w=640, h=384, sizes=[400, 12000])]
        self.persist(progressive)
        telegram = self.fake_client(progressive)
        self.assertTrue(self.acquire(telegram))
        self.assertEqual(telegram.download_media.await_args.kwargs["thumb"], "x")

        embedded = self.message(2)
        embedded.media.photo.sizes = [PhotoCachedSize(type="m", w=640, h=384, bytes=synthetic_picture())]
        self.persist(embedded)
        telegram = self.fake_client(embedded)
        self.assertTrue(self.acquire(telegram))
        telegram.download_media.assert_not_awaited()
        self.assertEqual(PublicationPhoto.objects.filter(state=PublicationPhoto.State.READY).count(), 2)

    def test_photo_wait_skips_other_work_and_shares_one_file(self):
        start_worker(99, timezone.now())
        TelegramSource.objects.filter(pk=self.source.pk).update(media_telegram=True, allow_public_links=True,
                                                                   public_username="media_fixture")
        post = self.message()
        self.persist(post, self.message(2, media=None), username="media_fixture")
        bot = Mock()
        bot.send_photo.return_value = DeliveryResult(Delivery.Status.SENT, message_id=101)
        first = claim_next(timezone.now(), wait_for_media=True)
        self.assertEqual(Delivery.objects.get(pk=first[0]).publication.message_id, 2)
        finish_delivery(first[0], DeliveryResult(Delivery.Status.SENT, message_id=102), timezone.now())
        telegram = self.fake_client(post)
        self.assertTrue(self.acquire(telegram))
        for _ in range(3):
            claimed = claim_next(timezone.now(), wait_for_media=True)
            self.assertIsNotNone(claimed)
            if claimed[2].caption is None:
                bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=103)
            result = async_to_sync(send_claimed)(bot, db_call, claimed)
            finish_delivery(claimed[0], result, timezone.now())
        telegram.download_media.assert_awaited_once()
        self.assertEqual(bot.send_photo.call_count, 2)
        self.assertEqual(bot.send.call_count, 1)
        self.assertEqual(Delivery.objects.filter(bot_message_id=101).count(), 2)
        for args, _ in bot.send_photo.call_args_list:
            self.assertIn("DealWatch", args[1].caption)
            self.assertIn(("Ver publicação", "https://t.me/media_fixture/1"), args[1].buttons)
            self.assertTrue(args[2].startswith(b"\xff\xd8"))
        self.persist(post)
        start_worker(99, timezone.now())
        self.assertIsNone(claim_next(timezone.now(), wait_for_media=True))
        self.assertEqual(Delivery.objects.count(), 4)

    def test_deadline_allows_text_and_late_file_only_enriches_history(self):
        start_worker(99, timezone.now())
        self.source.media_telegram = True
        self.source.save()
        post = self.message()
        self.persist(post)
        self.assertIsNone(claim_next(timezone.now(), wait_for_media=True))
        PublicationPhoto.objects.update(queued_at=timezone.now() - MEDIA_WAIT - timedelta(seconds=1))
        bot = Mock()
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=103)
        first = claim_next(timezone.now(), wait_for_media=True)
        finish_delivery(first[0], async_to_sync(send_claimed)(bot, db_call, first), timezone.now())
        self.assertTrue(self.acquire(self.fake_client(post)))
        second = claim_next(timezone.now(), wait_for_media=True)
        finish_delivery(second[0], async_to_sync(send_claimed)(bot, db_call, second), timezone.now())
        bot.send_photo.assert_not_called()
        self.assertEqual(bot.send.call_count, 2)
        self.assertEqual(Delivery.objects.filter(status=Delivery.Status.SENT).count(), 2)
        self.assertTrue(Delivery.objects.get(pk=first[0]).has_history_photo)

    def test_safe_fallback_and_uncertain_photo_recovery(self):
        start_worker(99, timezone.now())
        self.source.media_telegram = True
        self.source.save()
        post = self.message()
        self.persist(post)
        self.assertTrue(self.acquire(self.fake_client(post)))
        bot = Mock()
        bot.send_photo.return_value = DeliveryResult(Delivery.Status.FAILED, error_code=400, media_rejected=True)
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=104)
        first = claim_next(timezone.now(), wait_for_media=True)
        finish_delivery(first[0], async_to_sync(send_claimed)(bot, db_call, first), timezone.now())
        bot.send.assert_called_once()
        self.assertEqual(Delivery.objects.get(pk=first[0]).bot_message_id, 104)
        bot.reset_mock()
        bot.send_photo.return_value = DeliveryResult(Delivery.Status.UNCERTAIN)
        second = claim_next(timezone.now(), wait_for_media=True)
        finish_delivery(second[0], async_to_sync(send_claimed)(bot, db_call, second), timezone.now())
        bot.send_photo.assert_called_once()
        bot.send.assert_not_called()
        start_worker(99, timezone.now())
        self.assertIsNone(claim_next(timezone.now(), wait_for_media=True))
        self.assertEqual(Delivery.objects.get(pk=second[0]).status, Delivery.Status.UNCERTAIN)

    def test_media_revoked_during_read_and_recipient_changed_during_fallback(self):
        start_worker(99, timezone.now())
        self.source.media_telegram = True
        self.source.save()
        post = self.message()
        self.persist(post)
        self.assertTrue(self.acquire(self.fake_client(post)))
        bot = Mock()
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=105)
        first = claim_next(timezone.now(), wait_for_media=True)

        async def revoke_before_refresh(func, *args, **kwargs):
            if kwargs.get("expected_photo"):
                await db_call(TelegramSource.objects.filter(pk=self.source.pk).update, media_telegram=False)
            return await db_call(func, *args, **kwargs)

        finish_delivery(first[0], async_to_sync(send_claimed)(bot, revoke_before_refresh, first), timezone.now())
        bot.send_photo.assert_not_called()
        bot.send.assert_called_once()

        TelegramSource.objects.filter(pk=self.source.pk).update(media_telegram=True)
        second = claim_next(timezone.now(), wait_for_media=True)
        bot.reset_mock()

        def reject_and_unlink(*args):
            TelegramLink.objects.filter(user_id=Delivery.objects.get(pk=second[0]).user_id).delete()
            return DeliveryResult(Delivery.Status.FAILED, error_code=400, media_rejected=True)

        bot.send_photo.side_effect = reject_and_unlink
        self.assertIsNone(async_to_sync(send_claimed)(bot, db_call, second))
        bot.send.assert_not_called()
        self.assertEqual(Delivery.objects.get(pk=second[0]).reason, "recipient_changed")

    def test_missing_file_and_rate_limit_keep_conservative_state(self):
        start_worker(99, timezone.now())
        self.source.media_telegram = True
        self.source.save()
        post = self.message()
        self.persist(post)
        self.assertTrue(self.acquire(self.fake_client(post)))
        bot = Mock()
        bot.send_photo.return_value = DeliveryResult(Delivery.Status.FAILED, error_code=429, retry_after=15)
        first = claim_next(timezone.now(), wait_for_media=True)
        result = async_to_sync(send_claimed)(bot, db_call, first)
        now = timezone.now()
        finish_delivery(first[0], result, now)
        self.assertEqual(Delivery.objects.get(pk=first[0]).reason, "rate_limit")
        self.assertIsNone(claim_next(now, wait_for_media=True))
        bot.send.assert_not_called()
        photo = PublicationPhoto.objects.get()
        (Path(self.directory.name) / f"{photo.key}.jpg").unlink()
        next_attempt = claim_next(now + timedelta(seconds=16), wait_for_media=True)
        self.assertEqual(next_attempt[0], first[0])
        bot.send.return_value = DeliveryResult(Delivery.Status.SENT, message_id=106)
        finish_delivery(first[0], async_to_sync(send_claimed)(bot, db_call, next_attempt), timezone.now())
        bot.send.assert_called_once()
        self.assertEqual(bot.send_photo.call_count, 1)
