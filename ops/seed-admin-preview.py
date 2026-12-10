"""Seed a private Discovery Dark database through manage.py shell."""

import os
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import transaction
from django.utils import timezone

from alerts.models import Alert
from monitoring.models import AlertMatch, CollectedPublication, Delivery, TelegramLink, TelegramSource, WorkerState

root = Path(settings.BASE_DIR) / ".local"
database = Path(settings.DATABASES["default"]["NAME"]).resolve()
allowed = {
    root / name / "dealwatch.sqlite3"
    for name in ("admin-preview", "admin-preview-stale", "visual-preview")
}
if not (
    os.environ.get("DJANGO_SETTINGS_MODULE") == "config.settings"
    and database in allowed
    and settings.TELEGRAM_BOT_USERNAME == "-"
):
    raise SystemExit("Use a dedicated Discovery Dark preview database with the Telegram bot disabled.")

users = get_user_model().objects
if users.filter(username__in=("discovery-admin", "discovery-staff", "discovery-reader")).count() == 3:
    print("Discovery preview already populated.")
    raise SystemExit(0)
if users.exists() or TelegramSource.objects.exists() or WorkerState.objects.exists():
    raise SystemExit("Refusing to write to a nonempty database.")

now = timezone.now()
stale = database.parent.name.endswith("-stale")
with transaction.atomic():
    operator = users.create_superuser("discovery-admin")
    staff = users.create_user("discovery-staff", is_staff=True)
    reader = users.create_user("discovery-reader")
    staff.user_permissions.add(Permission.objects.get(content_type__app_label="monitoring", codename="view_telegramsource"))
    reader_alert = Alert.objects.create(
        owner=reader, name="Notebook com SSD e 16 GB", required_terms="ssd|16 GB", max_price_cents=380000,
    )
    Alert.objects.create(owner=reader, name="Alerta de monitor", required_terms="monitor", is_active=False)
    WorkerState.objects.create(
        heartbeat_at=now - timedelta(minutes=20) if stale else now,
        last_failure_at=now - timedelta(hours=1), last_failure="Falha sintética anterior",
    )
    lab = TelegramSource.objects.create(
        name="Laboratório Discovery", identifier="@synthetic_admin_lab", is_authorized=True,
        cursor=124, last_success_at=now - timedelta(minutes=2),
    )
    TelegramSource.objects.create(
        name="Canal de demonstração com falha", identifier="@synthetic_admin_retry", is_authorized=True,
        cursor=41, last_success_at=now - timedelta(hours=1), last_failure_at=now - timedelta(minutes=3),
        last_failure="Falha sintética de coleta",
    )
    TelegramSource.objects.create(name="Fonte em revisão", identifier="@synthetic_admin_review")
    TelegramSource.objects.create(name="Arquivo do laboratório", identifier="@synthetic_admin_archive",
                                  is_active=False, is_authorized=True)
    integrated = database.parent.name == "visual-preview"
    if integrated:
        TelegramLink.objects.create(user=reader, chat_id=1, linked_at=now - timedelta(days=5))
    statuses = tuple(Delivery.Status) * (2 if integrated else 1)
    for offset, status in enumerate(statuses):
        index = 119 + offset
        published = now - timedelta(days=offset // 3 if integrated else 0, minutes=index)
        post = CollectedPublication.objects.create(
            source=lab, peer_id=-100000001, message_id=index, published_at=published,
            price_cents=None if integrated and offset % 4 == 1 else 49990 + index * 100,
        )
        delivery = Delivery.objects.create(
            publication=post, user=reader if integrated else operator, link_id_at_match=1,
            linked_at_match=now, status=status,
        )
        if integrated:
            Delivery.objects.filter(pk=delivery.pk).update(created_at=published, updated_at=published)
            AlertMatch.objects.create(
                delivery=delivery, alert=reader_alert, name=reader_alert.name, alert_updated_at=reader_alert.updated_at,
            )
print("Discovery preview populated. Choose passwords interactively for the synthetic accounts.")
