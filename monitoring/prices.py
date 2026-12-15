"""Interpret bounded BRL offers without retaining the original publication."""
import re
from dataclasses import asdict, dataclass, replace

from .filters import BRL_NUMBER, _fold, parse_brl_amount
from .offer_quality import SELLER, URL, OfferQuality, is_title_continuation, link_label, split_parts

MAX_CENTS = 2**63 - 1
MAX_INSTALLMENTS = 120
MAX_TEXT = 16000
MAX_CANDIDATES = 64
# Treat layout marks as boundaries. Never join fragments of a monetary number.
LAYOUT_SPACES = str.maketrans(dict.fromkeys(
    "\u00a0\u2007\u202f\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060"
    "\u2066\u2067\u2068\u2069\ufeff", " ",
))
DECORATION = re.compile(r"(?![➕➖➗])[\u2600-\u27bf\U0001f300-\U0001faff\ufe0e\ufe0f\u200d]")
SPLIT_AMOUNT = re.compile(r"(?:\s+|[.,]\s+|\s+[.,]\s*)[0-9]")
HASHTAG_LINE = re.compile(r"#[\w-]+(?:\s+#[\w-]+)*")
LINK_LINE = re.compile(r"(?:https?://\S+|(?:compre aqui|link(?: app| pc| do produto)?)\s*:(?:\s*https?://\S+)?)")
AUXILIARY_LINE = re.compile(
    r"^(?:apos\s+(?:entrar|abrir|acessar)\b.*\b(?:link|app)\b"
    r"|(?:abra|acesse)\s+(?:o\s+)?(?:link|app)\b|(?:especificacoes|ficha tecnica)\s*:"
    r"|[0-9.]+\s+moedas?\s*\Z)"
)
PROMOTIONAL_FOOTER = re.compile(r"(?:anuncio\)?|(?:grupo|canal) de ofertas(?:\s*[-–—:].*)?)\Z")
NUMBER = re.compile(rf"(?<![\w.,+−-]){BRL_NUMBER}(?!\w|[.,][0-9]|\s*%)")
CURRENCY = re.compile(r"r\$\s*$", re.I)
INSTALLMENT = re.compile(r"\b([0-9]{1,3})\s*(?:x|×|vezes|parcelas?)(?:\s+de)?\s*[:=-]?\s*$")
TOTAL_INSTALLMENT_SUFFIX = re.compile(
    r"^(?:\s+em\s+|\s*[-–—]\s*|\s*\(\s*)(?:(ate)\s+)?"
    r"([0-9]{1,3})\s*(?:[x×]|parcelas?)\b(?!\s*(?:de\b|por\b|r\$))"
)
BARE_LABEL = re.compile(
    r"(?:\bpor\s*:?|\bde\s*:|\b(?:preco(?:\s+(?:atual|promocional|total|no pix))?|"
    r"pix|boleto|cartao|a vista|parcelado|frete|cashback|entrada|sinal)\s*:)\s*$"
)
ADJUSTMENTS = (
    ("minimum", r"(?:compras?\s+)?(?:acima de|a partir de|minim[oa](?:\s+de)?)"),
    ("coupon", r"cupom\s+de"),
    ("discount", r"(?:desconto|economize|economia)(?:\s+de)?"),
    ("cashback", r"cashback(?:\s+de)?"),
    ("freight", r"frete(?:\s+de)?"),
    ("down_payment", r"(?:entrada|sinal)(?:\s+de)?"),
)
COMMERCIAL_LINE = re.compile(
    r"^(?:r\$|(?:(?:em|apenas)\s+)?(?:ate\s+)?[0-9]{1,3}\s*(?:[x×]|vezes\b|parcelas?\b)|"
    r"de\s*[:r]|por\b|preco\b|pix\b|boleto\b|cartao\b|a vista\b|"
    r"parcelad|frete\b|cupom\b|cashback\b|entrada\b|sinal\b|ou\b|"
    r"(?:sem|com) juros|valid[oa]\b|oferta\s+valida\b|\+)"
)
COUPON_TOKEN = r"(?![0-9]+\s+(?:moedas?|reais)\b)[a-z0-9][a-z0-9_-]{2,31}(?![\w-])"
COUPON_CODE = re.compile(rf"\bcupom\s*[: ]\s*({COUPON_TOKEN})", re.I)
NEXT_COUPON = re.compile(rf"[ \t]*(ou\b|\+)[ \t]*({COUPON_TOKEN})", re.I)
COMMERCIAL_GAP = re.compile(
    r"(?:(?:no|na|via|em|pelo|pix|boleto|cartao|a|vista|de|entrada|sinal|"
    r"parcelado|parcelada|ou|e|em|com|sem|juros|s|c|vezes|parcelas?)\b|[0-9]{1,3}\s*[x×]|[0-9]{1,3}(?=\s+(?:vezes|parcelas))|[\s+/:|(),•·–—-])*"
)
CONDITION_WORDS = {
    "aplicado", "aplicada", "ativo", "valido", "obrigatorio", "incluso", "desconto",
    "frete", "cashback", "moeda", "moedas", "pix", "cartao", "boleto",
}


@dataclass(frozen=True, slots=True)
class Candidate:
    cents: int
    start: int
    end: int
    kind: str
    method: str = ""
    quantity: int | None = None
    interest: str = ""
    coupon: bool = False
    promotion: bool = False
    line: int = 0
    linked: bool = True
    quantity_is_max: bool = False


@dataclass(frozen=True, slots=True)
class PriceOption:
    cents: int
    method: str = ""
    origin: str = "explicit"
    quantity: int | None = None
    installment_cents: int | None = None
    down_payment: int | None = None
    interest: str = ""
    coupon: bool = False
    promotion: bool = False
    quantity_is_max: bool = False


@dataclass(frozen=True, slots=True)
class PriceDecision:
    state: str = "unknown"
    selected: PriceOption | None = None
    alternatives: tuple[PriceOption, ...] = ()
    previous: int | None = None
    freight: int | None = None
    coupon_value: int | None = None
    coupon_code: str = ""
    cashback: int | None = None
    minimum: int | None = None
    reason: str = ""
    cap_unverified: bool = False

    @property
    def cents(self):
        return self.selected.cents if self.selected else None

    def snapshot(self):
        def present(values):
            return {key: value for key, value in values.items()
                    if value is not None and value is not False and value != "" and value != ()}

        payload = present(asdict(self))
        if self.selected:
            payload["selected"] = present(payload["selected"])
        if self.alternatives:
            payload["alternatives"] = [present(item) for item in payload["alternatives"]]
        return {"version": 1, **payload}


@dataclass(frozen=True, slots=True)
class Offer:
    text: str
    price: PriceDecision
    quality: OfferQuality = OfferQuality()
    signature: str | None = None


def _method(before, after):
    for name, label in (("pix", "pix"), ("boleto", "boleto"), ("card", "cartao"), ("cash", "a vista")):
        if re.search(rf"\b{label}\s*:?\s*$", before) or re.match(
            rf"\s*(?:(?:no|na|via|em|pelo)\s+)?{label}\b", after
        ):
            return name
    return ""


def _interest(text):
    text = re.sub(r"^\s*(?:(?:no\s+)?parcelad[oa]\b)?[\s,(]*", "", text)
    if re.match(r"(?:sem|s\s*/\s*)\s*juros\b", text):
        return "free"
    if re.match(r"(?:com|c\s*/\s*)\s*juros\b", text):
        return "charged"
    return ""


def _classify(cents, start, end, before, after, line, whole):
    # Nearby syntax decides the role. Context from one amount does not flow into the next.
    installment = INSTALLMENT.search(before)
    if installment:
        if re.search(r"\bate\s*$", before[:installment.start()]):
            return Candidate(cents, start, end, "range", line=line)
        return Candidate(cents, start, end, "installment", "installments",
                         int(installment[1]), _interest(after), line=line)
    for kind, pattern in ADJUSTMENTS:
        if re.search(rf"\b{pattern}\s*[:=]?\s*$", before):
            if kind == "minimum" and not re.search(r"\b(?:cupom|compras?|pedido|minim[oa])\b", whole):
                continue
            return Candidate(cents, start, end, kind, line=line)
        if kind in {"freight", "cashback", "down_payment"}:
            suffix = {"freight": "frete", "cashback": "cashback", "down_payment": "(?:entrada|sinal)"}[kind]
            if re.match(rf"\s+de\s+{suffix}\b", after):
                return Candidate(cents, start, end, kind, line=line)

    if re.match(r"\s*(?:off\b|de desconto\b)", after):
        return Candidate(cents, start, end, "discount", line=line)
    schedule = TOTAL_INSTALLMENT_SUFFIX.match(after)
    if re.search(r"\b(?:a partir de|ate|desde|entre|preco inicial)\s*[:=]?\s*$", before) or (
        not schedule and re.match(r"\s*(?:a|ate|[-–—])\s*(?:r\$\s*)?[0-9]", after)
    ):
        return Candidate(cents, start, end, "range", line=line)
    if (
        re.search(r"\b(?:parcelas?(?: de)?|mensalidade)\s*:?\s*$", before)
        or re.search(r"\b(?:leve\s+[0-9]+|kit\b.{0,32}|combo\b.{0,32})\s+por\s*$", before)
        or re.match(r"\s*(?:cada\b|/\s*(?:un|kg|mes|parcela)\b|por\s+(?:unidade|quilo|mes|parcela)\b|de parcela\b|a unidade\b)", after)
    ):
        return Candidate(cents, start, end, "unit_or_bundle", line=line)
    if re.search(r"\bde\s*:?\s*$", before) and (
        re.fullmatch(r"\s*[,|·]?\s*por\s*:?\s*", after) or re.fullmatch(r"\s*de\s*:?\s*", before)
    ):
        return Candidate(cents, start, end, "previous", line=line)
    if re.search(r"\b(?:preco anterior|antes)\s*:?\s*$", before):
        return Candidate(cents, start, end, "previous", line=line)
    method = _method(before, after)
    if schedule or re.match(r"\s*(?:no\s+)?parcelad[oa]\b", after) or re.search(r"\bparcelad[oa]\s*:?\s*$", before):
        method = "installments"
    coupon = bool(re.match(
        r"\s*(?:(?:(?:no|na|via|em|pelo)\s+)?(?:pix|boleto|cartao|a vista|parcelad[oa])\b[\s,]*)?"
        r"(?:ja\s+com|com|usando|ao aplicar)\s+(?:o\s+)?cupom\b",
        after,
    ))
    promotion = bool(re.search(r"\b(?:preco )?promocional\s*:?\s*$", before)
                     or re.match(r"\s*promocional\b", after))
    interest = _interest(after[schedule.end():] if schedule else after) if method == "installments" else ""
    return Candidate(
        cents, start, end, "total", method, quantity=int(schedule[2]) if schedule else None,
        interest=interest, coupon=coupon, promotion=promotion, line=line,
        quantity_is_max=bool(schedule and schedule[1]),
    )


def _scan_line(text, offset, line):
    matches = []
    whole = _fold(text)
    # Folding individual context slices preserves positions into the original line.
    markers = list(re.finditer(r"r\$", text, re.I))
    accepted_markers = 0
    malformed = False
    for number in NUMBER.finditer(text):
        begin = max(0, number.start() - 128)
        marker = CURRENCY.search(text[begin:number.start()])
        left = begin + marker.start() if marker else number.start()
        before = _fold(text[max(0, left - 128):left])
        if not marker and not (BARE_LABEL.search(before) or INSTALLMENT.search(before)):
            continue
        if marker:
            accepted_markers += 1
        if SPLIT_AMOUNT.match(text, number.end()):
            malformed = True
            continue
        if not marker:
            tail = _fold(text[number.end():number.end() + 80])
            if re.match(r"\s*(?:v|btus?|tb|gb|dias?|mes(?:es)?|kg|cm|mm|horas?|anos?)\b", tail):
                continue
            if re.search(r"\bpor\s*$", before) and number[0].isdigit() and not (
                _method("", tail) or re.match(r"\s*reais\b", tail)
                or re.search(r"\b(?:leve|kit de|combo de)\s+[0-9]+\s+por\s*$", before)
            ):
                continue
        try:
            cents = parse_brl_amount(number[0])
        except ValueError:
            malformed = True
            continue
        matches.append((left, number.end(), cents))
        if len(matches) > MAX_CANDIDATES:
            return [], True

    candidates = []
    for index, (left, right, cents) in enumerate(matches):
        previous_end = matches[index - 1][1] if index else 0
        next_start = matches[index + 1][0] if index + 1 < len(matches) else len(text)
        before = _fold(text[previous_end:left])
        after = _fold(text[right:next_start])
        item = _classify(cents, left, right, before, after, line, whole)
        if item.kind in {"total", "installment"} and candidates and candidates[-1].kind in {"total", "installment"}:
            item = replace(item, linked=bool(COMMERCIAL_GAP.fullmatch(before)))
        candidates.append(item)
    return [
        replace(item, start=item.start + offset, end=item.end + offset) for item in candidates
    ], malformed or accepted_markers != len(markers)


def _unique(items, kind):
    values = {item.cents for item in items if item.kind == kind}
    return values.pop() if len(values) == 1 else None


def _installment_options(candidates, text):
    installments = [item for item in candidates if item.kind == "installment"]
    entries = [item for item in candidates if item.kind == "down_payment"]
    options = []
    incomplete = False
    for item in installments:
        entry = None
        if entries:
            prior = [value for value in entries if value.line == item.line and value.end < item.start]
            if len(entries) != 1 or len(prior) != 1 or "+" not in text[prior[0].end:item.start]:
                incomplete = True
                continue
            entry = prior[0].cents
        quantity = item.quantity
        if not 1 <= quantity <= MAX_INSTALLMENTS:
            incomplete = True
            continue
        total = quantity * item.cents + (entry or 0)
        if total > MAX_CENTS:
            incomplete = True
            continue
        options.append(PriceOption(total, "installments", "calculated", quantity, item.cents, entry, item.interest))
    return options, incomplete


def _coupon_expression(text):
    code = COUPON_CODE.search(text)
    if not code or _fold(code[1]) in CONDITION_WORDS:
        return ""
    expression = code[1]
    end = code.end()
    while extra := NEXT_COUPON.match(text, end):
        token = extra[2]
        if _fold(token) in CONDITION_WORDS or not (token.isupper() or any(char.isdigit() for char in token)):
            break
        expression += f" {extra[1].lower()} {token}"
        end = extra.end()
    return expression


def _decision(text, candidates, malformed):
    if malformed or len(candidates) > MAX_CANDIDATES:
        return PriceDecision("ambiguous", reason="invalid_amount")
    if any(item.kind in {"range", "unit_or_bundle"} for item in candidates):
        return PriceDecision("ambiguous", reason="conditional_quantity")
    if any(not item.linked for item in candidates):
        return PriceDecision("ambiguous", reason="multiple_totals")
    totals = [PriceOption(
        item.cents, item.method, quantity=item.quantity, interest=item.interest,
        coupon=item.coupon, promotion=item.promotion, quantity_is_max=item.quantity_is_max,
    ) for item in candidates if item.kind == "total"]
    if any(item.quantity is not None and not 1 <= item.quantity <= MAX_INSTALLMENTS for item in totals):
        return PriceDecision("ambiguous", reason="incomplete_installment")
    installment, incomplete = _installment_options(candidates, text)
    if re.search(r"\b(?:entrada|sinal)\b", _fold(text)) and _unique(candidates, "down_payment") is None and installment:
        return PriceDecision("ambiguous", reason="incomplete_installment")
    if any(item.kind == "down_payment" for item in candidates) and not installment:
        return PriceDecision("ambiguous", reason="incomplete_installment")
    if len({item.cents for item in totals}) > 1 and (
        any(not item.method for item in totals) or len({item.method for item in totals}) != len(totals)
    ):
        return PriceDecision("ambiguous", reason="multiple_totals")

    explicit_installment = {item.cents for item in totals if item.method == "installments"}
    if explicit_installment and installment and {item.cents for item in installment} != explicit_installment:
        return PriceDecision("ambiguous", reason="incomplete_installment")
    if len({item.cents for item in installment}) > 1:
        return PriceDecision("ambiguous", reason="multiple_totals")
    # An explicit and a calculated total for the same plan can be shown together.
    if installment and explicit_installment:
        plan = installment[0]
        if any(item.method == "installments" and item.quantity not in (None, plan.quantity) for item in totals):
            return PriceDecision("ambiguous", reason="incomplete_installment")
        totals = [replace(plan, origin="explicit", interest=item.interest or plan.interest, coupon=item.coupon, promotion=item.promotion)
                  if item.method == "installments" else item for item in totals]
    else:
        totals += installment
    options = sorted(dict.fromkeys(totals), key=lambda item: (item.cents, item.coupon, item.origin != "explicit"))
    extras = {
        "previous": _unique(candidates, "previous"), "freight": _unique(candidates, "freight"),
        "coupon_value": _unique(candidates, "coupon"), "cashback": _unique(candidates, "cashback"),
        "minimum": _unique(candidates, "minimum"),
    }
    if not options:
        return PriceDecision("ambiguous", reason="incomplete_installment", **extras) if incomplete else PriceDecision(**extras)
    best, *others = options
    if incomplete:
        # An explicit cash option can still stand alone when an alternative plan is incomplete.
        others = [option for option in others if option.method != "installments"]
        if best.method == "installments":
            return PriceDecision("ambiguous", reason="incomplete_installment")
    return PriceDecision(
        "identified", best, tuple(others[:3]), coupon_code=_coupon_expression(text), **extras,
    )


def interpret_offers(text):
    """Return offers in source order. Distinct product lines are conservative boundaries."""
    if len(text) > MAX_TEXT:
        return (Offer(text, PriceDecision("ambiguous", reason="invalid_amount")),)
    blocks = []
    lines = []
    original_lines = []
    headings, urls, sellers = [], [], []
    candidates = []
    malformed = False
    heading = False
    after_link = False
    offset = 0

    def flush():
        if lines:
            block = "\n".join(lines)
            blocks.append(Offer("\n".join(original_lines), _decision(block, candidates, malformed),
                                OfferQuality.from_block(headings, urls, sellers)))

    for raw in split_parts(text):
        # Keep literal URL bytes for metadata and leave addresses out of the price scan.
        links = tuple(URL.finditer(raw))
        line = DECORATION.sub(" ", URL.sub(" ", raw).translate(LAYOUT_SPACES)).strip()
        raw_head = DECORATION.sub(" ", raw.translate(LAYOUT_SPACES)).strip()
        label = link_label(line)
        if LINK_LINE.fullmatch(_fold(raw_head).lstrip(" •*-–—(")) or (links and (not line or label)):
            if lines and len(urls) < 8:
                urls.extend((label, match[0]) for match in links[:8 - len(urls)])
            after_link |= any(item.kind in {"total", "installment"} for item in candidates)
            continue
        if not line:
            continue
        head = _fold(line).lstrip(" •*-–—(")
        footer = bool(PROMOTIONAL_FOOTER.fullmatch(head))
        seller = SELLER.fullmatch(line.lstrip(" •*-–—"))
        if lines and (HASHTAG_LINE.fullmatch(head) or AUXILIARY_LINE.match(head) or seller):
            if seller and len(sellers) < 2:
                sellers.append(seller[1])
            original_lines.append(raw.strip())
            lines.append("")
            offset += 1
            continue
        commercial = bool(COMMERCIAL_LINE.match(head.lstrip("#")))
        items, invalid = ([], False) if footer else _scan_line(line, 0, 0)
        continuation = (heading and not candidates and not malformed and not items and not invalid
                        and len(headings) < 3 and is_title_continuation(line))
        # A later price beyond a link could belong to a separate item without a title.
        price_after_link = after_link and any(item.kind in {"total", "installment"} for item in items)
        if lines and (price_after_link or (not commercial and not continuation and (heading or candidates or malformed))):
            flush()
            lines, original_lines, candidates = [], [], []
            headings, urls, sellers = [], [], []
            malformed = heading = after_link = False
            offset = 0
        if footer:
            continue
        if not commercial and len(headings) < 3:
            headings.append(line)
        if links and len(urls) < 8:
            urls.extend(("", match[0]) for match in links[:8 - len(urls)])
        line_number = len(lines)
        original_lines.append(URL.sub(" ", raw).strip())
        lines.append(line)
        candidates.extend(replace(item, start=item.start + offset, end=item.end + offset, line=line_number) for item in items)
        offset += len(line) + 1
        malformed |= invalid
        heading |= not commercial
    flush()
    if len(blocks) == 1 and blocks[0].quality.seller:
        offer = blocks[0]
        blocks[0] = replace(offer, signature=offer.quality.signature(offer.text, offer.price))
    return tuple(blocks) or (Offer("", PriceDecision()),)
