"""Populate synthetic contextual-price examples for the isolated preview."""
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from alerts.models import Alert
from monitoring.collection import persist_page, prepare_page
from monitoring.models import Delivery, TelegramLink, TelegramSource

expected = settings.BASE_DIR / ".local/functional-preview/dealwatch.sqlite3"
if Path(settings.DATABASES["default"]["NAME"]).resolve() != expected or settings.TELEGRAM_BOT_USERNAME != "-":
    raise SystemExit("Use the dedicated functional preview with Telegram disabled.")

users = get_user_model().objects
if users.filter(username="price-demo").exists():
    print("Contextual price preview already populated.")
else:
    with transaction.atomic():
        demo = users.create_user("price-demo")
        now = timezone.now()
        TelegramLink.objects.create(user=demo, chat_id=991, linked_at=now)
        Alert.objects.create(owner=demo, name="Notebook com SSD", required_terms="Notebook|SSD 1 TB",
                             max_price_cents=105000, allow_unconfirmed_price=True)
        Alert.objects.create(owner=demo, name="Celular OLED", required_terms="Celular|OLED")
        source = TelegramSource.objects.create(
            name="Laboratório de preços sintéticos", identifier="@synthetic_price_fixture",
            peer_id=-100071, is_authorized=True, cursor=0,
        )
        samples = (
            "Notebook com SSD 1TB: R$ 999 no Pix ou 10x de R$ 105 sem juros + R$ 30 de frete\n"
            "Celular OLED por R$ 499 no cartão",
            "Notebook com SSD 1 TB: a partir de R$ 899",
            "Notebook com SSD 1TB: R$ 100 de entrada + 10x de R$ 90",
            "Celular OLED: R$ 439,99 no Pix, usando o cupom PROMO10",
        )
        messages = [SimpleNamespace(id=i, date=now, message=text, noforwards=True)
                    for i, text in enumerate(samples, 1)]
        persist_page(source, prepare_page(messages), "", 0, now, False)
        Delivery.objects.filter(user=demo).update(status=Delivery.Status.SENT)
        source.is_active = False
        source.save(update_fields=["is_active"])
    print("Contextual price preview populated. Set a preview password with changepassword price-demo.")
