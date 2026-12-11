"""Exercise collection, durable media work and reads within a disposable container."""
import asyncio
from collections import Counter
from io import BytesIO
from os import environ
from pathlib import Path
import resource
from statistics import median, mean
from time import perf_counter, process_time
from types import SimpleNamespace
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from telethon.tl.types import Channel, ChatPhotoEmpty, MessageMediaPhoto, Photo, PhotoSize

from alerts.models import Alert
from monitoring.bot import DeliveryResult
from monitoring.collection import persist_page, prepare_page
from monitoring.delivery import MEDIA_WAIT, claim_next, finish_delivery, send_claimed, start_worker
from monitoring.integrated import db_call
from monitoring.media_jobs import acquire_one
from monitoring.models import CollectedPublication, Delivery, PublicationPhoto, TelegramLink, TelegramSource
from monitoring import media_jobs
from monitoring.private_media import read_photo

if settings.DATA_DIR != Path("/tmp/media-benchmark") or settings.TELEGRAM_BOT_USERNAME != "-":
    raise SystemExit("Use the disposable container benchmark.")
if get_user_model().objects.exists():
    raise SystemExit("Use an empty synthetic database.")
profile = environ.get("DEALWATCH_MEDIA_BENCHMARK_PROFILE", "legacy")
batches = {
    "legacy": [["photo"] * 24 + ["no_photo"] * 76],
    "spaced": [["photo"]] * 4,
    "small": [["photo"] * 4] * 2,
    "burst": [["photo"] * 24],
    "controls": [[kind] for kind in ("no_photo", "not_authorized", "protected", "above_cap", "quota", "invalid_image", "timeout")],
}[profile]
recipients = 4 if profile == "legacy" else 1
now = timezone.now()
for i in range(recipients):
    owner = get_user_model().objects.create_user(f"synthetic-{i}")
    TelegramLink.objects.create(user=owner, chat_id=i + 10, linked_at=now)
    Alert.objects.bulk_create([
        Alert(owner=owner, name=f"Offer {j}", required_terms="Eco Master|SSD 1 TB", max_price_cents=110000)
        for j in range(10)
    ])

source = TelegramSource.objects.create(
    name="Synthetic", identifier="@media_fixture", is_authorized=True, peer_id=-1000000000123,
    cursor=0, media_storage=True, media_history=True, media_telegram=True, media_unprotected=True,
)
channel = Channel(id=123, title="Synthetic", photo=ChatPhotoEmpty(), date=now, broadcast=True, noforwards=False)
buffer = BytesIO()
Image.effect_noise((2000, 2000), 28).save(buffer, "JPEG", quality=75)
input_bytes = buffer.getvalue()
image = Photo(id=1, access_hash=2, file_reference=b"", date=now, dc_id=2,
              sizes=[PhotoSize(type="m", w=2000, h=2000, size=len(input_bytes))])
kinds = [kind for batch in batches for kind in batch]
posts = [
    SimpleNamespace(
        id=number, date=now, noforwards=kind == "protected", grouped_id=None,
        media=None if kind == "no_photo" else MessageMediaPhoto(photo=image),
        message=(
            "Ecomaster SSD 1TB R$ 1.499 no Pix" if kind == "above_cap"
            else "Ecomaster SSD 1TB R$ 999 no Pix ou 10x de R$ 105\nCelular OLED R$ 500 no cartão"
        ),
    )
    for number, kind in enumerate(kinds, 1)
]

class FakeTelegram:
    calls = 0

    async def get_entity(self, peer):
        return channel

    async def get_messages(self, entity, *, ids):
        return posts[ids - 1]

    async def download_media(self, message, *, file, thumb):
        self.calls += 1
        kind = kinds[message.id - 1]
        if kind == "timeout":
            await asyncio.sleep(6)
        elif profile != "legacy":
            await asyncio.sleep(0.25)
        file.write(b"invalid image" if kind == "invalid_image" else input_bytes)


class FakeBot:
    photos = 0
    texts = 0

    def __init__(self):
        self.methods = {}

    def send_photo(self, chat, message, content):
        assert message.caption and len(content) <= 128 * 1024
        self.photos += 1
        number = self.photos + self.texts
        self.methods[number] = "photo"
        return DeliveryResult(Delivery.Status.SENT, message_id=number)

    def send(self, chat, message):
        self.texts += 1
        number = self.photos + self.texts
        self.methods[number] = "text"
        return DeliveryResult(Delivery.Status.SENT, message_id=number)


bot = FakeBot()
start_worker(5, now)
cpu_start, begin = process_time(), perf_counter()
collection_times = []
telegram = FakeTelegram()
acquisition, decoding = [], []
real_optimize = media_jobs.optimize_photo


def measured(data):
    start = perf_counter()
    result = real_optimize(data)
    decoding.append((perf_counter() - start) * 1000)
    return result


delivery_delays = []


async def acquire_batch():
    while True:
        start = perf_counter()
        if not await acquire_one(telegram, db_call):
            return
        acquisition.append((perf_counter() - start) * 1000)


def publish(batch, kind):
    source.refresh_from_db()
    if kind == "not_authorized":
        TelegramSource.objects.filter(pk=source.pk).update(media_storage=False)
    else:
        TelegramSource.objects.filter(pk=source.pk).update(media_storage=True)
    start = perf_counter()
    persist_page(source, prepare_page(batch), "", batch[-1].id, timezone.now(), False)
    collection_times.append((perf_counter() - start) * 1000)
    return Delivery.objects.count()


async def drain_deliveries(target, published_at):
    # Exercise claim and dispatch without assuming Telegram latency or imposing send pacing.
    while bot.photos + bot.texts < target:
        claimed = await db_call(claim_next, timezone.now(), wait_for_media=True)
        if not claimed:
            await asyncio.sleep(0.025)
            continue
        result = await send_claimed(bot, db_call, claimed)
        assert result is not None
        await db_call(finish_delivery, claimed[0], result, timezone.now())
        delivery_delays.append((perf_counter() - published_at) * 1000)


async def run_benchmark():
    position = 0
    for batch in batches:
        start, position = position, position + len(batch)
        target = await db_call(publish, posts[start:position], batch[0])
        published_at = perf_counter()
        quota = 1 if batch[0] == "quota" else settings.PRIVATE_MEDIA_QUOTA
        with override_settings(PRIVATE_MEDIA_QUOTA=quota):
            await asyncio.gather(acquire_batch(), drain_deliveries(target, published_at))
        if profile in {"spaced", "small"} and position < len(posts):
            await asyncio.sleep(0.5)


with patch.object(media_jobs, "optimize_photo", measured):
    async_to_sync(asyncio.wait_for)(run_benchmark(), timeout=45)

photos = {photo.publication_id: photo for photo in PublicationPhoto.objects.all()}
ready = [photo for photo in photos.values() if photo.state == PublicationPhoto.State.READY]
assert all(read_photo(photo.key, digest=photo.digest) for photo in ready)
reasons = Counter()
for publication in CollectedPublication.objects.prefetch_related("delivery_set"):
    kind = kinds[publication.message_id - 1]
    photo = photos.get(publication.pk)
    deliveries = list(publication.delivery_set.all())
    if kind == "above_cap":
        assert not deliveries and photo is None
        reasons["ineligible_publication"] += 1
        continue
    assert len(deliveries) == recipients
    for delivery in deliveries:
        assert delivery.status == Delivery.Status.SENT
        method = bot.methods[delivery.bot_message_id]
        if photo is None:
            expected = {"no_photo": "no_photo", "not_authorized": "not_authorized", "protected": "protected"}
            reason = expected.get(kind, "queue_full")
        elif photo.state != PublicationPhoto.State.READY:
            reason = photo.reason
        elif photo.updated_at > photo.queued_at + MEDIA_WAIT:
            reason = "photo_ready_after_deadline"
        else:
            reason = "photo"
        assert method == ("photo" if reason == "photo" else "text"), (reason, method)
        reasons[reason] += 1

if profile in {"spaced", "small"}:
    assert bot.photos == len(posts) * recipients and not bot.texts
if profile in {"legacy", "burst"}:
    assert len(ready) == 16 and reasons["queue_full"] == 8 * recipients
if profile == "controls":
    assert reasons == Counter(no_photo=1, not_authorized=1, protected=1, ineligible_publication=1,
                              quota=1, invalid_image=1, timeout=1)

wall = perf_counter() - begin
cpu = process_time() - cpu_start
print(f"{profile}: {len(posts)} posts, {recipients * 10} alerts, {len(ready)} files, {telegram.calls} fake downloads")
print(f"Deliveries {bot.photos} photos / {bot.texts} text, explained counts {dict(sorted(reasons.items()))}")
print(f"Collection {sum(collection_times):.1f} ms; input {len(input_bytes)} bytes")
if acquisition:
    print(f"Acquisition median {median(acquisition):.1f} ms, max {max(acquisition):.1f} ms")
if decoding:
    print(f"Decode median {median(decoding):.1f} ms")
if ready:
    print(f"JPEG mean {mean(photo.byte_size for photo in ready):.0f} bytes")
if delivery_delays:
    print(f"Simulated delivery elapsed since collection median {median(delivery_delays):.1f} ms, max {max(delivery_delays):.1f} ms")
print(f"Process RSS peak {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB; CPU {cpu:.2f}s / wall {wall:.2f}s")
peak = Path("/sys/fs/cgroup/memory.peak")
if peak.is_file():
    print(f"Container memory peak {int(peak.read_text()) / 1024**2:.1f} MiB")
