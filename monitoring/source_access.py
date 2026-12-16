"""Source audience and per-account delivery preferences."""

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .models import Delivery, SourcePreference, TelegramSource


def available_sources(user):
    grants = TelegramSource.allowed_users.through.objects.filter(user=user, telegramsource_id=OuterRef("pk"))
    muted = SourcePreference.objects.filter(user=user, source_id=OuterRef("pk"), enabled=False)
    return TelegramSource.objects.filter(is_active=True, is_authorized=True).filter(
        Q(public_audience=True) | Exists(grants),
    ).annotate(muted=Exists(muted))


def eligible_owners(source, owners, username):
    if not username:
        owners &= set(source.allowed_users.filter(pk__in=owners).values_list("pk", flat=True))
    return owners - set(SourcePreference.objects.filter(
        source=source, user_id__in=owners, enabled=False,
    ).values_list("user_id", flat=True))


def source_delivery_block(delivery, source):
    if not source.public_audience and not source.allowed_users.filter(pk=delivery.user_id).exists():
        return "source_access"
    disabled = SourcePreference.objects.filter(source=source, user_id=delivery.user_id).filter(
        Q(enabled=False) | Q(disabled_at__gte=delivery.created_at)
    ).exists()
    return "source_muted" if disabled else ""


@transaction.atomic
def set_source_enabled(user, pk, enabled):
    source = get_object_or_404(available_sources(user), pk=pk)
    preferences = SourcePreference.objects.filter(source=source, user=user)
    if enabled:
        preferences.filter(enabled=False).update(enabled=True)
    else:
        now = timezone.now()
        preferences.update_or_create(source=source, user=user, defaults={"enabled": False, "disabled_at": now})
        Delivery.objects.filter(user=user, publication__source=source, status=Delivery.Status.PENDING).update(
            status=Delivery.Status.SUPPRESSED, reason="source_muted", updated_at=now,
        )
