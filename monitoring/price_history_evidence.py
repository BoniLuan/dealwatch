"""Identify comparable offers while the original price block is still in memory."""

import hashlib
import json
import re
import unicodedata

from .filters import BRL_NUMBER, _fold
from .offer_quality import SELLER
from .prices import DECORATION, LAYOUT_SPACES

AMOUNT = rf"(?:r\$\s*)?{BRL_NUMBER}"
METHOD = r"pix|boleto|cartao|a vista"
PLAN = r"(?:em\s+)?(?:ate\s+)?[0-9]{1,3}\s*[x×](?:\s+(?:sem|com) juros)?"
INSTALLMENTS = rf"{PLAN}\s*(?:de\s*)?{AMOUNT}(?:\s+(?:sem|com) juros)?"
TOTAL = (
    rf"(?:por\s*:?\s*|preco\s*:?\s*|preco promocional\s*:?\s*|(?:{METHOD})\s*:\s*)?"
    rf"{AMOUNT}(?:\s+(?:(?:no|na|via|em|pelo)\s+)?(?:{METHOD}|{PLAN}))?"
    r"(?:\s+(?:ja\s+)?com (?:o )?cupom)?"
)
PRICE_LINE = re.compile(
    rf"(?:de\s*:?\s*{AMOUNT}\s*)?(?:{TOTAL}|{INSTALLMENTS})"
    rf"(?:\s*(?:ou|\()\s*(?:{TOTAL}|{INSTALLMENTS})\)?)*"
)
ADJUSTMENT_LINE = re.compile(
    rf"(?:frete\s*:?\s*{AMOUNT}|frete gratis|cashback\s*:?\s*{AMOUNT}|"
    rf"de\s*:\s*{AMOUNT}|cupom\s+de\s+{AMOUNT}|"
    rf"(?:compra minima|minimo de|compras acima de)\s*:?\s*{AMOUNT})"
)
COUPON_LINE = re.compile(
    r"cupom\s*:\s*([a-z0-9][a-z0-9_-]{2,31}(?:\s+(?:ou|\+)\s+[a-z0-9][a-z0-9_-]{2,31})*)"
)
QUALIFIERS = re.compile(
    r"\b(?:somente|apenas|exclusiv\w*|assinant\w*|primeira compra|novos clientes|"
    r"cupom|cashback|moedas|aplicativo|no app|kit|combo|atacado)\b"
)


def history_identity(offer):
    quality = offer.quality
    price = offer.price
    if (not quality.title or len(quality.links) != 1 or quality.links[0][0] != "product"
            or price.cents is None or price.cents <= 0 or price.state != "identified"):
        return None
    # Verify the whole block because a recognized total can still carry other requirements.
    headings = []
    sellers = 0
    for raw in offer.text.splitlines():
        line = DECORATION.sub(" ", raw.translate(LAYOUT_SPACES)).strip(" \t•*-–—")
        folded = " ".join(_fold(line).split())
        if not folded:
            continue
        if SELLER.fullmatch(line):
            sellers += 1
            if sellers > 1 or not quality.seller or QUALIFIERS.search(folded):
                return None
            continue
        if PRICE_LINE.fullmatch(folded):
            if "cupom" in folded and not price.selected.coupon:
                return None
        elif coupon := COUPON_LINE.fullmatch(folded):
            if coupon[1] != _fold(price.coupon_code):
                return None
        elif ADJUSTMENT_LINE.fullmatch(folded):
            if (folded.startswith("cupom") and price.coupon_value is None
                    or folded.startswith(("compra", "minimo")) and price.minimum is None):
                return None
        else:
            headings.append(line)
    if " ".join(" ".join(headings).split()) != quality.title or QUALIFIERS.search(_fold(quality.title)):
        return None
    evidence = [1, unicodedata.normalize("NFC", quality.title), quality.links[0][1],
                unicodedata.normalize("NFC", quality.seller)]
    return hashlib.sha256(json.dumps(evidence, ensure_ascii=False).encode()).hexdigest()
