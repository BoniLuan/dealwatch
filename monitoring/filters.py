import re
import unicodedata
from dataclasses import dataclass


BRL_NUMBER = r"(?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+)(?:,[0-9]{2})?"
MONEY = re.compile(rf"r\$\s*(?P<amount>{BRL_NUMBER})(?![0-9]|[.,][0-9]|\w)", re.I)
AMOUNT = re.compile(BRL_NUMBER)
INSTALLMENT_PREFIX = re.compile(
    r"(?:\b[0-9]+\s*(?:x|vezes)(?:\s+de)?|\bparcelas?(?:\s+de)?|prestacoes(?:\s+de)?|\bmensalidade(?:\s+de)?)\s*[:=-]?\s*$"
)
INSTALLMENT_SUFFIX = re.compile(
    r"^\s*(?:/\s*(?:mes|parcela)\b|por\s+(?:mes|parcela)\b|cada\s+parcela\b)"
)
NON_TOTAL_PREFIX = re.compile(r"\b(?:a partir de|entre|ate|desde|menos de|mais de|frete|desconto|cashback|cupom(?:\s+de)?)\s*[:=-]?\s*$")
NON_TOTAL_SUFFIX = re.compile(r"^\s*(?:\+|a\s+r\$|(?:de\s+)?(?:frete|desconto|cashback)\b)")


def _fold(text):
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(character)
    )


def normalize(text):
    return " ".join(re.findall(r"[^\W_]+", _fold(text)))


def format_brl(cents):
    if cents is None:
        return ""
    reais, fraction = divmod(cents, 100)
    grouped = f"{reais:,}".replace(",", ".")
    return f"{grouped},{fraction:02d}"


def parse_brl_amount(value):
    """Parse a bare Brazilian amount into integer centavos."""
    if not AMOUNT.fullmatch(value) or len(value) > 20:
        raise ValueError("Expected a non-negative BRL amount, such as 1.999,90")
    whole, _, fraction = value.partition(",")
    cents = int(whole.replace(".", "")) * 100 + int(fraction or "0")
    if cents > 2**63 - 1:
        raise ValueError("BRL amount exceeds the supported centavo range")
    return cents


def extract_price(text):
    """Return one unambiguous explicit BRL total, if available."""
    folded = _fold(text)
    matches = list(MONEY.finditer(folded))
    if len(matches) != folded.count("r$"):
        return None

    totals = set()
    for match in matches:
        line_start = folded.rfind("\n", 0, match.start()) + 1
        before = folded[line_start:match.start()]
        after = folded[match.end():]
        if INSTALLMENT_PREFIX.search(before) or INSTALLMENT_SUFFIX.match(after):
            continue
        if NON_TOTAL_PREFIX.search(before) or NON_TOTAL_SUFFIX.match(after):
            return None
        try:
            totals.add(parse_brl_amount(match["amount"]))
        except ValueError:
            return None

    return totals.pop() if len(totals) == 1 else None


@dataclass(frozen=True)
class MatchEvaluation:
    has_text: bool
    required: bool | None
    alternatives: bool | None
    excluded: bool | None
    price: bool | None
    found_terms: frozenset[str]

    @property
    def matched(self):
        return _conditions_pass((self.has_text, self.required, self.alternatives, self.excluded, self.price))


def _conditions_pass(conditions):
    return all(result is not False for result in conditions)


@dataclass(frozen=True)
class DealFilter:
    required: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    max_price_cents: int | None = None

    def matches(self, text, price_cents):
        return self.matches_normalized(normalize(text), price_cents)

    def matches_normalized(self, text, price_cents):
        return _conditions_pass(self._conditions(text, price_cents))

    def evaluate(self, text, price_cents):
        """Explain the same conditions checked by the worker without short-circuiting."""
        observed = {}
        conditions = tuple(self._conditions(normalize(text), price_cents, observed))
        return MatchEvaluation(*conditions, found_terms=frozenset(term for term, found in observed.items() if found))

    def _conditions(self, text, price_cents, observed=None):
        normalized = f" {text} "

        def contains(term):
            return f" {term} " in normalized

        has_term = contains
        if observed is not None:
            # The explanation needs every term, including those after the first failed condition.
            observed.update((term, contains(term)) for term in self.required + self.alternatives + self.excluded)
            has_term = observed.__getitem__

        yield bool(normalized.strip())
        yield all(has_term(term) for term in self.required) if self.required else None
        yield any(has_term(term) for term in self.alternatives) if self.alternatives else None
        yield not any(has_term(term) for term in self.excluded) if self.excluded else None
        yield None if self.max_price_cents is None else price_cents is not None and price_cents <= self.max_price_cents


def parse_terms(value):
    terms = (normalize(term) for term in value.split("|"))
    return tuple(dict.fromkeys(term for term in terms if term))
