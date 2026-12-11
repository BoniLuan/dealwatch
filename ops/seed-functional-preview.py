"""Seed only the dedicated, offline functional preview database."""
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from alerts.models import Alert
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramSource

expected = settings.BASE_DIR / ".local/functional-preview/dealwatch.sqlite3"
if Path(settings.DATABASES["default"]["NAME"]).resolve() != expected or settings.TELEGRAM_BOT_USERNAME != "-":
    raise SystemExit("Use the dedicated functional preview with Telegram disabled.")
users = get_user_model().objects
if users.filter(username="functional-demo").exists():
    raise SystemExit("The functional preview is already populated.")
if users.exists() or TelegramSource.objects.exists():
    raise SystemExit("Refusing to seed a database with existing records.")

with transaction.atomic():
    demo = users.create_user("functional-demo")
    other = users.create_user("functional-other")
    alert = Alert.objects.create(owner=demo, name="Notebook com SSD", required_terms="SSD 1 TB", alternative_terms="Wi-Fi")
    Alert.objects.create(owner=demo, name="Exemplo preciso", required_terms="Wi-Fi", match_mode=Alert.MatchMode.PRECISE)
    source = TelegramSource.objects.create(name="Laboratório sintético", identifier="@functional_fixture", is_active=False)
    now = timezone.now()
    for index in range(42):
        date = now - timedelta(hours=index * 3)
        post = CollectedPublication.objects.create(
            source=source, peer_id=-100060, message_id=100 + index, published_at=date, price_cents=99900 + index * 100,
        )
        status = (Delivery.Status.SENT, Delivery.Status.PENDING, Delivery.Status.SENDING,
                  Delivery.Status.FAILED, Delivery.Status.UNCERTAIN, Delivery.Status.SUPPRESSED)[index % 6]
        delivery = Delivery.objects.create(
            publication=post, user=demo, status=status, link_id_at_match=1, linked_at_match=now,
        )
        Delivery.objects.filter(pk=delivery.pk).update(created_at=date, updated_at=date)
        AlertMatch.objects.create(
            delivery=delivery, alert=alert if index < 31 else None,
            name=alert.name if index < 31 else "Alerta excluído", alert_updated_at=alert.updated_at,
        )
        if index == 0:
            Delivery.objects.create(publication=post, user=other, status="sent", link_id_at_match=2, linked_at_match=now)
print("Functional preview populated. Set preview passwords interactively with changepassword.")
