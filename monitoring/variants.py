"""Controlled equivalences for positive alert terms."""
import re

ALIASES = {
    "ecomaster": ("eco master",),
    "arcondicionado": ("ar condicionado",),
    "wifi": ("wi fi",),
}
UNITS = {"v": "v", "tb": "tb", "btu": "btu", "btus": "btu"}
TOKEN = r"[^\W_]+"
BOUNDARY_START = r"(?<![^\W_])"
BOUNDARY_END = r"(?![^\W_])"
SEPARATOR = r"[\s\-‐‑‒–—―−]*"
# Parse quantities before discarding punctuation, so 12.000 is distinct from 12 000.
NUMBER = r"(?:[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+)(?:,[0-9]+)?"
PARTS = re.compile(
    rf"(?P<quantity>{BOUNDARY_START}(?<![0-9][.,])(?P<number>{NUMBER})"
    rf"(?P<thousands>\s+mil)?{SEPARATOR}(?P<unit>{'|'.join(UNITS)}){BOUNDARY_END})|{TOKEN}"
)
ALIASED = {tuple(variant.split()): key for key, aliases in ALIASES.items() for variant in aliases}


def _quantity(match):
    unit = UNITS[match["unit"]]
    number = match["number"].replace(".", "")
    if match["thousands"]:
        if unit != "btu" or not number.isdigit():
            return tuple(re.findall(TOKEN, match[0]))
        number = number.lstrip("0") + "000" if number.strip("0") else "0"
    return number, unit


def variant_tokens(folded):
    """Yield canonical tokens and their contributing folded source text."""
    parts = iter(PARTS.finditer(folded))
    current = next(parts, None)
    while current is not None:
        following = next(parts, None)
        if current["quantity"]:
            for token in _quantity(current):
                yield token, current[0]
        elif (
            following is not None
            and (key := ALIASED.get((current[0], following[0])))
            and re.fullmatch(r"[\s\-‐‑‒–—―−]+", folded[current.end():following.start()])
            and "\n" not in folded[current.end():following.start()]
        ):
            yield key, folded[current.start():following.end()]
            following = next(parts, None)
        else:
            yield current[0], current[0]
        current = following
