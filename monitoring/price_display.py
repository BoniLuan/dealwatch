"""Presentation shared by history, the tester and Telegram notifications."""
from collections import defaultdict
import json

from .filters import format_brl
from .offer_quality import present_product

METHODS = {"pix": "Pix", "cash": "À vista", "boleto": "Boleto", "card": "Cartão", "installments": "Parcelado"}
REASONS = {
    "invalid_amount": "Valor inválido ou acima do limite de interpretação.",
    "conditional_quantity": "Faixa, preço unitário ou quantidade sem um total de compra comparável.",
    "incomplete_installment": "Condições do parcelamento insuficientes ou conflitantes.",
    "multiple_totals": "A publicação contém valores que não puderam ser associados a uma única oferta.",
    "multiple_products": "Mais de um bloco atende aos termos do alerta.",
    "unassociated_product": "Os termos do alerta não aparecem juntos em um bloco de oferta.",
}


def money(cents):
    return f"R$ {format_brl(cents)}"


def _option_details(option):
    details = []
    if method := METHODS.get(option.get("method")):
        details.append(method)
    if option.get("coupon"):
        details.append("Com cupom")
    if option.get("promotion"):
        details.append("Promocional")
    if option.get("origin") == "calculated":
        details.append("Total calculado pelo DealWatch")
    if option.get("quantity"):
        prefix = "Até " if option.get("quantity_is_max") else ""
        installments = f'{prefix}{option["quantity"]}×'
        if option.get("installment_cents") is not None:
            installments += f' de {money(option["installment_cents"])}'
        if option.get("interest") == "free":
            installments += " sem juros"
        elif option.get("interest") == "charged":
            installments += " com juros"
        if option.get("down_payment") is not None:
            installments = f'{money(option["down_payment"])} de entrada + {installments}'
        details.append(installments)
    elif option.get("interest") in {"free", "charged"}:
        details.append("Sem juros" if option["interest"] == "free" else "Com juros")
    return details


def present_price(snapshot, legacy_cents=None, *, telegram=False):
    if not snapshot or snapshot.get("version") != 1:
        return {
            "headline": money(legacy_cents) if legacy_cents is not None else "Não identificado",
            "details": (), "reason": "", "state": "legacy",
        }

    selected = snapshot.get("selected")
    details = _option_details(selected) if selected else []
    for option in snapshot.get("alternatives", ()):
        labels = _option_details(option)
        if telegram and option.get("quantity"):
            details.append(labels[-1])
            total_tag = "Total calculado" if option.get("origin") == "calculated" else "Total divulgado"
            details.append(f'{total_tag}: {money(option["cents"])}')
            details.extend(label for label in labels[1:-1] if label != "Total calculado pelo DealWatch")
        else:
            details.append("Alternativa: " + " · ".join([money(option["cents"]), *labels]))
    for key, label, suffix in (
        ("previous", "Preço anterior", ""),
        ("freight", "Frete", " à parte"),
        ("cashback", "Cashback", " à parte"),
        ("coupon_value", "Cupom divulgado", ""),
        ("minimum", "Compra mínima", ""),
    ):
        if snapshot.get(key) is not None:
            details.append(f"{label}: {money(snapshot[key])}{suffix}")
    if snapshot.get("coupon_code") and not telegram:
        details.append(f'Código do cupom: {snapshot["coupon_code"]}')
    if snapshot.get("cap_unverified"):
        warning = "O limite do alerta não pôde ser verificado."
        if telegram:
            details.insert(0, warning)
        else:
            details.append(warning)
    state = snapshot.get("state")
    headline = money(selected["cents"]) if selected else ("Preço ambíguo" if state == "ambiguous" else "Preço não identificado")
    result = {"headline": headline, "details": details, "reason": REASONS.get(snapshot.get("reason"), ""), "state": state}
    if telegram and snapshot.get("coupon_code"):
        result["coupon_code"] = snapshot["coupon_code"]
    return result


def price_groups(matches, legacy_cents, *, telegram=False, publication=None):
    """Display a common price once, or distinguish the associated alert names."""
    groups = {}
    names = defaultdict(list)
    for match in matches:
        title, url = present_product(getattr(match, "offer_details", None), publication)
        key = (json.dumps(match.price_decision, sort_keys=True), title, url)
        if key not in groups:
            groups[key] = present_price(match.price_decision, legacy_cents, telegram=telegram) | {"title": title, "url": url}
        if match.name not in names[key]:
            names[key].append(match.name)
    if not groups:
        return [present_price(None, legacy_cents, telegram=telegram) | {"names": []}]
    return [price | {"names": names[key]} for key, price in groups.items()]
