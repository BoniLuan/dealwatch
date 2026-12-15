"""Compare confirmed cross-source deliveries for one recipient and chat binding."""

from datetime import timedelta

from django.conf import settings

from .models import Delivery

WINDOW = timedelta(hours=6)


def duplicate_mode():
    mode = settings.DEALWATCH_CROSS_SOURCE_DEDUPE
    return mode if mode in {"off", "observe", "suppress"} else "observe"


def earlier_delivery(delivery, now):
    published = delivery.publication.published_at
    return Delivery.objects.filter(
        user_id=delivery.user_id,
        link_id_at_match=delivery.link_id_at_match,
        linked_at_match=delivery.linked_at_match,
        offer_signature=delivery.offer_signature,
        status=Delivery.Status.SENT,
        bot_message_id__isnull=False,
        updated_at__gte=now - WINDOW,
        updated_at__lte=now,
        publication__published_at__range=(published - WINDOW, published + WINDOW),
    ).exclude(publication__source_id=delivery.publication.source_id).order_by(
        "-updated_at", "-pk",
    ).values_list("pk", flat=True).first()
