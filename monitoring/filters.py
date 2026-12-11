import re
import unicodedata
from dataclasses import dataclass, field
from itertools import groupby

from .variants import variant_tokens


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


def _normalized_tokens(folded):
    return " ".join(re.findall(r"[^\W_]+", folded))


def normalize(text):
    return _normalized_tokens(_fold(text))


def normalize_for_matching(text, *, flexible=False):
    folded = _fold(text)
    precise = _normalized_tokens(folded)
    variants = " ".join(token for token, _ in variant_tokens(folded)) if flexible else precise
    return precise, variants


@dataclass(frozen=True)
class MatchText:
    precise: str
    variants: str
    has_text: bool


def prepare_match_text(text, *, flexible=False):
    precise, variants = normalize_for_matching(text, flexible=flexible)
    return MatchText(f" {precise} ", f" {variants} " if flexible else "", bool(precise))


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
    positive_matches: dict[str, str]
    negative_matches: frozenset[str]
    associated: bool = True

    @property
    def found_terms(self):
        return self.positive_matches.keys() | self.negative_matches

    @property
    def matched(self):
        return _conditions_pass((self.has_text, self.required, self.alternatives, self.excluded, self.price, self.associated))


def _conditions_pass(conditions):
    return all(result is not False for result in conditions)


@dataclass(frozen=True)
class DealFilter:
    required: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    max_price_cents: int | None = None
    positive_variants: dict[str, tuple[str, ...]] = field(default_factory=dict)
    allow_unconfirmed_price: bool = False

    @property
    def is_flexible(self):
        return bool(self.positive_variants)

    def matches(self, text, price_cents):
        prepared = prepare_match_text(text, flexible=self.is_flexible)
        return self.matches_prepared(prepared, price_cents)

    def _find_positive(self, term, precise, variants):
        if f" {term} " in precise:
            return term, True
        for variant in self.positive_variants.get(term, ()):
            if f" {variant} " in variants:
                return variant, False
        return None

    def matches_prepared(self, text, price_cents):
        return self.matches_terms(text) and self.check_price(price_cents) is not False

    def matches_terms(self, text, *, check_negatives=True):
        return _conditions_pass(self._terms(
            text.has_text,
            lambda term: self._find_positive(term, text.precise, text.variants) is not None,
            lambda term: check_negatives and f" {term} " in text.precise,
        ))

    def check_price(self, cents):
        if self.max_price_cents is None or (cents is None and self.allow_unconfirmed_price):
            return None
        return cents is not None and cents <= self.max_price_cents

    def evaluate(self, text, price_cents):
        """Explain the same predicates used by the worker."""
        folded = _fold(text)
        precise = f" {_normalized_tokens(folded)} "
        tokens = list(variant_tokens(folded)) if self.is_flexible else []
        canonical = [token for token, _ in tokens]
        alternatives = f" {' '.join(canonical)} "
        found = {}
        for term in dict.fromkeys(self.required + self.alternatives):
            match = self._find_positive(term, precise, alternatives)
            if match is None:
                continue
            variant, exact = match
            if exact:
                found[term] = term
                continue
            words = variant.split()
            for start in range(len(canonical) - len(words) + 1):
                if canonical[start:start + len(words)] == words:
                    supplied = (origin for _, origin in tokens[start:start + len(words)])
                    found[term] = " ".join(part for part, _ in groupby(supplied))
                    break
        negatives = frozenset(term for term in self.excluded if f" {term} " in precise)
        return MatchEvaluation(
            *self._terms(bool(precise.strip()), found.__contains__, negatives.__contains__),
            self.check_price(price_cents), positive_matches=found, negative_matches=negatives,
        )

    def _terms(self, has_text, positive, negative):
        yield has_text
        yield all(map(positive, self.required)) if self.required else None
        yield any(map(positive, self.alternatives)) if self.alternatives else None
        yield not any(map(negative, self.excluded)) if self.excluded else None


def parse_terms(value):
    terms = (normalize(term) for term in value.split("|"))
    return tuple(dict.fromkeys(term for term in terms if term))


def compile_positive_variants(*values):
    variants = {}
    for value in values:
        for term in value.split("|"):
            precise, flexible = normalize_for_matching(term, flexible=True)
            if precise:
                variants.setdefault(precise, {})[flexible] = None
    return {precise: tuple(options) for precise, options in variants.items()}
