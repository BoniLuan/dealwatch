"""Summarize a single owner's visible, confirmed alert matches."""

from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta

from .models import AlertMatch, Delivery
from .policy import RETENTION
from .price_display import METHODS, money

REPOST_WINDOW = timedelta(hours=6)
DISPLAY_POINTS = 20


def _terms(price):
    option = price["selected"]
    # The same total may be announced as an explicit total or calculated from installments.
    return (
        option.get("method"), option.get("quantity"), option.get("quantity_is_max"),
        option.get("interest"), option.get("down_payment"), option.get("promotion"),
        bool(option.get("coupon") or price.get("coupon_code") or price.get("coupon_value") is not None),
        price.get("coupon_code", "").upper(), price.get("coupon_value"), price.get("minimum"),
    )


def _condition(terms):
    method, quantity, is_max, interest, entry, promotion, coupon, code, discount, minimum = terms
    labels = [METHODS[method]] if method in METHODS else []
    if quantity:
        labels.append(f"{'Até ' if is_max else ''}{quantity}×")
    if interest in {"free", "charged"}:
        labels.append("Sem juros" if interest == "free" else "Com juros")
    if entry is not None:
        labels.append(f"Entrada de {money(entry)}")
    if coupon:
        labels.append(f"Cupom {code}" if code else "Com cupom")
    if discount is not None:
        labels.append(f"Cupom divulgado de {money(discount)}")
    if minimum is not None:
        labels.append(f"Compra mínima de {money(minimum)}")
    if promotion:
        labels.append("Preço promocional")
    return " · ".join(labels) or "Sem condição identificada"


@dataclass
class PriceSeries:
    condition: str
    count: int = 0
    minimum: int | None = None
    latest: int | None = None
    points: deque = field(default_factory=lambda: deque(maxlen=DISPLAY_POINTS))
    last_seen: dict = field(default_factory=dict)

    def add(self, date, cents):
        previous = self.last_seen.get(cents)
        if previous is not None and date - previous <= REPOST_WINDOW:
            return False
        self.last_seen[cents] = date
        self.minimum = cents if self.minimum is None else min(self.minimum, cents)
        self.latest = cents
        self.count += 1
        self.points.append((date, cents))
        return True

    def display(self):
        dates, prices = zip(*self.points)
        low, high = min(prices), max(prices)
        elapsed = (dates[-1] - dates[0]).total_seconds()
        # Keep integer arithmetic for the price scale and leave room for point markers.
        coordinates = [
            (
                round(8 + 304 * (date - dates[0]).total_seconds() / elapsed) if elapsed else 160,
                94 - (86 * (cents - low) // (high - low)) if high > low else 51,
            )
            for date, cents in self.points
        ]
        return {
            "condition": self.condition, "count": self.count,
            "minimum": money(self.minimum), "latest": money(self.latest),
            "at_minimum": self.latest == self.minimum,
            "points": list(reversed([(date, money(cents)) for date, cents in self.points])),
            "chart": " ".join(f"{x},{y}" for x, y in coordinates),
            "coordinates": coordinates, "first": dates[0], "last": dates[-1],
        }


def price_history(alert, now):
    matches = AlertMatch.objects.filter(
        alert=alert, alert__owner_id=alert.owner_id, history_product__isnull=False,
        delivery__user_id=alert.owner_id, delivery__status=Delivery.Status.SENT,
        delivery__hidden_at__isnull=True,
        delivery__publication__published_at__range=(now - RETENTION, now),
        delivery__publication__source__is_active=True,
        delivery__publication__source__is_authorized=True,
        delivery__publication__source__media_unprotected=True,
    ).order_by("delivery__publication__published_at", "pk").values_list(
        "history_product", "offer_details", "price_decision", "delivery__publication__published_at",
    )
    products = {}
    for identity, offer, price, date in matches.iterator(chunk_size=200):
        # Old snapshots and rows from a future version need an explicit compatibility rule.
        if not price or price.get("version") != 1 or price.get("state") != "identified":
            continue
        cents = price.get("selected", {}).get("cents")
        if type(cents) is not int or cents <= 0 or not offer or offer.get("version") != 1 or not offer.get("title"):
            continue
        product = products.setdefault(identity, {"title": offer["title"], "latest": date, "series": {}})
        terms = _terms(price)
        if terms not in product["series"]:
            product["series"][terms] = PriceSeries(_condition(terms))
        series = product["series"][terms]
        if series.add(date, cents):
            product["latest"] = date
    return sorted(products.values(), key=lambda product: product["latest"], reverse=True)
