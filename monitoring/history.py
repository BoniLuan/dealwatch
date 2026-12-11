"""Private history queries and bounded, confirmed removal."""
import re
from array import array
from datetime import timedelta
from hashlib import sha256

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .models import AlertMatch, Delivery
from .policy import RETENTION

PAGE_SIZE = 20
REMOVE_BATCH = 200
CONFIRM_MAX_AGE = 600
CONFIRM_SALT = "monitoring.history-removal"


def owned_history(user, now):
    return Delivery.objects.filter(user=user, publication__published_at__gte=now - RETENTION)


def filter_history(history, filters, now):
    if filters.get("period"):
        history = history.filter(publication__published_at__gte=now - timedelta(days=int(filters["period"])))
    if filters.get("status"):
        history = history.filter(status=filters["status"])
    if filters.get("source"):
        history = history.filter(publication__source_id=int(filters["source"]))
    matches = AlertMatch.objects.filter(delivery_id=OuterRef("pk"))
    if filters.get("alert"):
        history = history.filter(Exists(matches.filter(name=filters["alert"])))
    if filters.get("q"):
        term = filters["q"]
        search = Q(publication__source__name__icontains=term) | Q(Exists(matches.filter(name__icontains=term)))
        number = term.removeprefix("#")
        if re.fullmatch(r"[0-9]{1,18}", number):
            search |= Q(publication__message_id=int(number))
        history = history.filter(search)
    return history


def removal_scope(user, scope, snapshot, high_id, selected, filters):
    rows = owned_history(user, snapshot).filter(pk__lte=high_id, created_at__lte=snapshot).filter(
        Q(hidden_at__isnull=True) | Q(hidden_at__gte=snapshot)
    )
    if scope == "selected":
        return rows.filter(pk__in=selected)
    if scope == "filtered":
        return filter_history(rows, filters, snapshot)
    return rows


def eligible_at(rows, snapshot):
    # A delivery that became terminal after confirmation must not enter the selection.
    return rows.filter(status__in=Delivery.TERMINAL, updated_at__lte=snapshot)


def confirmed_ids(rows, *, collect=False):
    digest = sha256()
    ids = array("q")
    count = 0
    for pk in rows.order_by("pk").values_list("pk", flat=True).iterator(chunk_size=REMOVE_BATCH):
        digest.update(pk.to_bytes(8, "big"))
        if collect:
            ids.append(pk)
        count += 1
    return digest.hexdigest(), count, ids


def hide_confirmed(user, ids, snapshot):
    now = timezone.now()
    rows = eligible_at(owned_history(user, now).filter(hidden_at__isnull=True), snapshot)
    return sum(
        rows.filter(pk__in=list(ids[start:start + REMOVE_BATCH])).update(hidden_at=now)
        for start in range(0, len(ids), REMOVE_BATCH)
    )
