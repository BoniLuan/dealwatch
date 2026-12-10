"""Seed the Discovery preview through manage.py shell, using only the preview database."""

import os
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from alerts.models import Alert
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource


database = Path(settings.DATABASES["default"]["NAME"]).resolve()
expected = Path(settings.BASE_DIR) / ".local" / "ux-v2-preview" / "dealwatch.sqlite3"
if (
    os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings"
    or database != expected
    or settings.TELEGRAM_BOT_USERNAME != "-"
):
    raise SystemExit("Set the dedicated preview path and disable the Telegram bot as documented.")

users = get_user_model().objects
if users.filter(username__in=["discovery-demo", "discovery-empty", "discovery-unlinked"]).count() == 3:
    print("Discovery preview already populated.")
    raise SystemExit(0)
if users.exists() or TelegramSource.objects.exists():
    raise SystemExit("Refusing to seed a nonempty database.")

with transaction.atomic():
    reader = users.create_user("discovery-demo")
    users.create_user("discovery-empty")
    unlinked = users.create_user("discovery-unlinked")
    TelegramLink.objects.create(user=reader, chat_id=1, linked_at=timezone.now())
    active = Alert.objects.create(
        owner=reader, name="Split inverter silencioso para quarto de apartamento",
        required_terms="ciclo frio\n220 V", alternative_terms="Midea|Gree|LG Dual Inverter",
        excluded_terms="usado|recondicionado", max_price_cents=190000,
    )
    second = Alert.objects.create(
        owner=reader, name="SSD para notebook e estação de trabalho", required_terms="SSD NVMe|1 TB",
        alternative_terms="garantia nacional|envio imediato", excluded_terms="usado",
    )
    Alert.objects.create(owner=reader, name="Controle sem fio com garantia", is_active=False,
                         required_terms="Controle sem fio", max_price_cents=29990)
    Alert.objects.create(owner=unlinked, name="Primeiro alerta", required_terms="notebook")
    sources = [
        TelegramSource.objects.create(name="Laboratório sintético", identifier="@discovery_demo_lab", is_active=False),
        TelegramSource.objects.create(name="Mostruário de teste", identifier="@discovery_demo_showcase", is_active=False),
    ]
    now = timezone.now()
    statuses = tuple(Delivery.Status)
    for index in range(27):
        published = now - timedelta(days=index // 3, hours=index % 3)
        publication = CollectedPublication.objects.create(
            source=sources[index % 2], peer_id=-100001 - (index % 2), message_id=200 + index,
            published_at=published, price_cents=None if index % 4 == 1 else 9990 + index * 7500,
        )
        delivery = Delivery.objects.create(
            publication=publication, user=reader, link_id_at_match=1, linked_at_match=now,
            status=statuses[index % len(statuses)],
            reason="expired" if statuses[index % len(statuses)] == Delivery.Status.SUPPRESSED else "",
        )
        Delivery.objects.filter(pk=delivery.pk).update(created_at=published, updated_at=published)
        for alert in (active, second) if index % 3 == 0 else (second,):
            AlertMatch.objects.create(
                delivery=delivery, alert=alert, name=alert.name, alert_updated_at=alert.updated_at,
            )

print("Discovery preview populated. Use changepassword for the synthetic accounts.")
