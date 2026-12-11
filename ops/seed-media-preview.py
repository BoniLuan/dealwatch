"""Add a private synthetic photo and a missing-file example to price-demo."""
from io import BytesIO
from pathlib import Path
from secrets import token_hex

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from monitoring.models import CollectedPublication, PublicationPhoto, TelegramSource
from monitoring.private_media import optimize_photo, write_photo

preview = settings.BASE_DIR / ".local/functional-preview"
if (Path(settings.DATABASES["default"]["NAME"]).resolve() != preview / "dealwatch.sqlite3"
        or settings.PRIVATE_MEDIA_DIR.resolve() != preview / "media" or settings.TELEGRAM_BOT_USERNAME != "-"):
    raise SystemExit("Use the dedicated offline media preview.")
settings.PRIVATE_MEDIA_DIR.mkdir(mode=0o700, exist_ok=True)
source = TelegramSource.objects.get(identifier="@synthetic_price_fixture", name="Laboratório de preços sintéticos")
image = Image.new("RGB", (920, 610), "#fff1e4")
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((116, 118, 804, 492), 32, fill="#d15431")
draw.rounded_rectangle((166, 166, 754, 444), 20, fill="#282222")
for offset in range(0, 365, 75):
    draw.rounded_rectangle((215 + offset, 234, 242 + offset, 363), 10, fill="#f6a76e")
draw.ellipse((650, 250, 711, 311), fill="#ffe6cf")
buffer = BytesIO()
image.save(buffer, "PNG")
optimized = optimize_photo(buffer.getvalue())
with transaction.atomic():
    TelegramSource.objects.filter(pk=source.pk).update(
        is_active=True, is_authorized=True, media_storage=True, media_history=True, media_unprotected=True,
    )
    for number in (1, 3):
        publication = CollectedPublication.objects.get(source=source, message_id=number)
        job, _ = PublicationPhoto.objects.get_or_create(publication=publication, defaults={
            "key": token_hex(16), "queued_at": timezone.now(), "source_revision": source.media_revision,
        })
        if number == 1:
            write_photo(job.key, optimized)
        PublicationPhoto.objects.filter(pk=job.pk).update(
            state=PublicationPhoto.State.READY, width=optimized.width, height=optimized.height,
            byte_size=len(optimized.content), digest=optimized.digest,
        )
print("Synthetic image and missing file added to the existing price-demo history.")
