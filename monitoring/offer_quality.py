"""Bounded product metadata from a single monetary offer block."""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit

from .filters import _fold

URL = re.compile(r"https?://[^\s<>\"|]+", re.I)
PART_SEPARATOR = re.compile(r"[\r\n\u2028\u2029;|]+")
LINK_LABEL = re.compile(
    r"^(compre aqui|ver oferta|link(?:\s+(?:app|pc|do produto))?|comprar|loja)\s*:[ \t]*$"
)
SELLER = re.compile(r"^(?:vendedor\s*:|loja\s*:|vendid[oa] por\s*:?\s+)\s*(\S.+)$", re.I)
CATEGORY = re.compile(
    r"^(?:ar[ -]?condicionado|ssd|notebook|laptop|monitor|televisor|(?:smart )?tv|smartphone|celular|"
    r"fone(?: de ouvido)?|headset|teclado|mouse|controle|impressora|placa de video|"
    r"geladeira|freezer|tenis|relogio|processador|memoria|cafeteira|aspirador|"
    r"air fryer|ventilador|camera|tablet|console|lava[- ]?roupas|power bank)\b"
)
TITLE_NOISE = re.compile(
    r"^(?:ofertas?\b|promocao\b|aproveite\b|imperdivel\b|confira\b|"
    r"compre\b|somente\b|grupos?\b|canais?\b|link\b|valido\b|preco\b)"
)
# Without an explicit specification boundary, a second heading is another possible offer.
SPEC_CONTINUATION = re.compile(
    r"^(?:(?:modelo|versao|voltagem|capacidade)\s*:|\(?\d[\d.,]*\s*(?:mil\s+btus?|"
    r"btus?|v|gb|tb|hz|w|litros?|pol(?:egadas)?|(?:\"|”))(?!\w))"
)
SPEC_TAIL = re.compile(r"^(?:$|[0-9]|inverter\b|frio\b|quente\b|ram\b|ddr[345]?\b|nvme\b|bivolt\b)")
HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z")
PRODUCT_PATH = re.compile(r"/(?:produto|product|products|item|dp|p|gp/product)/[^/]+", re.I)
RETAIL_SHORTCUTS = frozenset({"meli.la", "a.aliexpress.com", "amzn.to", "s.click.aliexpress.com"})
SOCIAL_DOMAINS = ("t.me", "telegram.me", "telegram.org", "whatsapp.com", "wa.me",
                  "instagram.com", "facebook.com", "fb.me", "x.com", "twitter.com",
                  "youtube.com", "youtu.be", "tiktok.com", "discord.gg", "discord.com")
PRIVATE_KEYS = frozenset({
    "auth", "authorization", "token", "accesstoken", "refreshtoken", "password", "passwd",
    "secret", "apikey", "session", "sessionid", "sessiontoken", "signature",
    "xamzsignature", "xamzcredential", "xamzsecuritytoken", "email", "jwt", "credential", "key",
    "redirect", "redirecturl", "returnurl", "next", "target", "destination", "url",
})


def fold_layout(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def split_parts(text):
    """Keep accepted literal separators inside URLs intact."""
    last = 0
    for token in re.finditer(r"https?://[^\s<>\"|]+|[\r\n\u2028\u2029;|]+", text, re.I):
        if PART_SEPARATOR.fullmatch(token[0]):
            yield text[last:token.start()]
            last = token.end()
    yield text[last:]


def _host_is(host, domains):
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def link_kind(url, label=None):
    """Recognize public HTTPS product paths or a recognized buy link without resolving it."""
    if label == "loja" or len(url) > 512 or not url.startswith("https://") or re.search(
        r"[\s\x00-\x1f\x7f\\<>\"'()]|[^\x21-\x7e]|%(?![a-fA-F0-9]{2})", url,
    ):
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            not HOST.fullmatch(host) or not host.rsplit(".", 1)[1].isalpha()
            or parts.username is not None or parts.password is not None or parts.port not in (None, 443)
            or _host_is(host, SOCIAL_DOMAINS)
            or host.rsplit(".", 1)[1] in {"localhost", "local", "internal", "invalid", "test", "example", "onion"}
            or not parts.path.strip("/")
            or re.search(r"[\\\x00-\x1f\x7f]", unquote(parts.path))
            or re.match(r"^/(?:grupo|group|canal|channel|social|cupom|coupon|login|account|promo|store|loja)(?:/|$)", parts.path, re.I)
        ):
            return ""
        keys = parse_qsl(parts.query, max_num_fields=40) + parse_qsl(parts.fragment, max_num_fields=20)
        if any(re.sub(r"[^a-z0-9]", "", key.lower()) in PRIVATE_KEYS for key, _ in keys):
            return ""
    except ValueError:
        return ""
    if host in RETAIL_SHORTCUTS:
        if label is None or (label and label != "loja"):
            return "app" if label == "link app" else "short"
        return ""
    if PRODUCT_PATH.search(parts.path):
        return "app" if label == "link app" else "product"
    # A label alone does not identify the destination of a general-purpose short link.
    return ""


def link_label(text):
    match = LINK_LABEL.fullmatch(_fold(text).strip(" •*-–—"))
    return match[1] if match else ""


def is_title_continuation(text):
    normalized = _fold(text)
    match = SPEC_CONTINUATION.match(normalized)
    if not match:
        return False
    tail = normalized[match.end():].lstrip(" )/,-–—")
    return match[0].endswith(":") or bool(SPEC_TAIL.match(tail))


def product_title(lines):
    if not lines:
        return ""
    title = " ".join(" ".join(lines).split()).strip(" •*-–—")
    title = re.split(r"\s*(?:r\$|(?:\b(?:por|preço)\s*:\s*)[0-9])", title, maxsplit=1, flags=re.I)[0].strip(" •*-–—:")
    if not 9 <= len(title) <= 180 or URL.search(title) or "@" in title or "#" in title:
        return ""
    signal = _fold(title)
    if TITLE_NOISE.match(signal) or re.search(r"\b(?:senha|token|chave api|codigo de acesso)\s*:", signal):
        return ""
    category = CATEGORY.match(signal)
    tail = signal[category.end():] if category else signal
    words = set(re.findall(r"[\w-]+", tail)) - {"de", "em", "com", "novo", "nova", "oferta", "promocao"}
    if (category and len(words) >= 2) or (len(words) >= 3 and re.search(r"(?=\w*[a-z])(?=\w*\d)\w+", tail)):
        return title
    return ""


@dataclass(frozen=True, slots=True)
class OfferQuality:
    title: str = ""
    links: tuple[tuple[str, str], ...] = ()
    seller: str = ""

    @classmethod
    def from_block(cls, headings, urls, sellers):
        title = product_title(headings)
        if not title:
            return cls()
        links = tuple(dict.fromkeys((kind, url) for label, url in urls if (kind := link_kind(url, label))))
        seller = sellers[0] if len(sellers) == 1 and 2 <= len(sellers[0]) <= 80 else ""
        return cls(title, links, seller)

    @property
    def commercial_url(self):
        # Prefer a product permalink over app/short links, only if the choice is unique.
        for kinds in ({"product"}, {"app", "short"}):
            matches = {url for kind, url in self.links if kind in kinds}
            if matches:
                return next(iter(matches)) if len(matches) == 1 else ""
        return ""

    def snapshot(self, allow_link):
        if not self.title:
            return None
        url = self.commercial_url if allow_link else ""
        return {"version": 1, "title": self.title} | ({"url": url} if url else {})

    def signature(self, text, price):
        if (
            not self.seller or not self.title or price.cents is None
            or len(self.links) != 1 or self.links[0][0] != "product"
        ):
            return None
        # Exact link, seller, variant, price and substantive block wording. No redirect,
        # tracking removal, fuzzy title comparison, or equivalence from a short link.
        evidence = [1, fold_layout(self.title), self.links[0][1], fold_layout(self.seller),
                    price.snapshot(), fold_layout(text)]
        return hashlib.sha256(json.dumps(evidence, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def present_product(snapshot, publication):
    if not isinstance(snapshot, dict) or snapshot.get("version") != 1 or publication is None:
        return "", ""
    source = publication.source
    if not (source.is_active and source.is_authorized and source.media_unprotected is True):
        return "", ""
    url = snapshot.get("url", "")
    if not (source.allow_commercial_links is True and isinstance(url, str) and link_kind(url)):
        url = ""
    return snapshot.get("title", ""), url
