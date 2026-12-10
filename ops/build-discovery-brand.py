"""Build the local brand SVGs from shared, hand-drawn vector paths."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static/discovery"
DESIGN = ROOT / "design/discovery"
ORANGE = "#bc3c0c"
IVORY = "#fff7ec"
GRAPHITE = "#24211f"
MARK = """<rect width="64" height="64" rx="16" fill="#bc3c0c"/>
<path d="M15 23a3 3 0 0 1 3-3h13l15 15a3 3 0 0 1 0 4L35 50a3 3 0 0 1-4 0L15 34Z" fill="none" stroke="#fff7ec" stroke-width="3.5" stroke-linejoin="round"/>
<circle cx="23" cy="28" r="2.8" fill="#fff7ec"/>
<path d="M37 16a13 13 0 0 1 11 11m-11-5a7 7 0 0 1 5 5" fill="none" stroke="#ffcd9f" stroke-width="3.3" stroke-linecap="round"/>"""

WORDMARK = (
    "M3 29V4h6c8 0 13 5 13 12.5S17 29 9 29H3Z "
    "M42 26a9 9 0 0 1-6 3c-5 0-9-4-9-9s4-9 8-9 8 4 8 9H27 "
    "M48 14a8 8 0 0 1 7-3c5 0 7 2.5 7 7v11m0-8c-2-2-6-2-9-1s-5 3-5 5 2 4 6 4c3 0 6-2 8-4 "
    "M69 4v25 "
    "M75 4l6 25 7-18 7 18 6-25 "
    "M105 14a8 8 0 0 1 7-3c5 0 7 2.5 7 7v11m0-8c-2-2-6-2-9-1s-5 3-5 5 2 4 6 4c3 0 6-2 8-4 "
    "M128 6v17c0 4 1 6 5 6h2m-11-17h11 "
    "M152 14a8 8 0 0 0-6-3c-5 0-8 4-8 9s3 9 8 9a8 8 0 0 0 6-3 "
    "M158 4v25m0-13c2-3 4-5 8-5s6 3 6 7v11"
)


def svg(size, content, label=""):
    accessible = f' role="img" aria-label="{label}"' if label else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{size}"{accessible}>\n{content}\n</svg>\n'


def mark(transform):
    return f'<g transform="{transform}">\n{MARK}\n</g>'


def wordmark(transform, color):
    return (
        f'<path transform="{transform}" d="{WORDMARK}" fill="none" stroke="{color}" '
        'stroke-width="3.1" stroke-linecap="round" stroke-linejoin="round"/>'
    )


def main():
    for filename, color in (("logo.svg", GRAPHITE), ("logo-dark.svg", IVORY)):
        elements = mark("translate(1 2) scale(.625)") + "\n" + wordmark("translate(49 9) scale(.72)", color)
        (STATIC / filename).write_text(svg("0 0 176 44", elements, "DealWatch"), encoding="utf-8")
    (STATIC / "mark.svg").write_text(svg("0 0 64 64", MARK), encoding="utf-8")
    (DESIGN / "mobile-icon.svg").write_text(svg(
        "0 0 180 180",
        f'<path fill="{ORANGE}" d="M0 0h180v180H0z"/>\n' + mark("translate(18 18) scale(2.25)"),
    ), encoding="utf-8")
    frame = '<path fill="#241f1c" d="M0 0h512v512H0z"/><circle cx="256" cy="256" r="180" fill="#372923" stroke="#785044" stroke-width="2"/>'
    (DESIGN / "bot-avatar.svg").write_text(svg(
        "0 0 512 512", frame + "\n" + mark("translate(112 112) scale(4.5)"), "DealWatch",
    ), encoding="utf-8")
    (DESIGN / "open-graph.svg").write_text(svg(
        "0 0 1200 630",
        f'''<path fill="#faf5ee" d="M0 0h1200v630H0z"/>
<path fill="{GRAPHITE}" d="M827 0h373v630H720z"/>
<path d="M803 0 696 630M821 0 714 630" stroke="#efcfb6" stroke-width="2"/>
{mark("translate(73 76) scale(.9)")}
{wordmark("translate(148 86) scale(1.14)", GRAPHITE)}
<g font-family="system-ui,sans-serif" font-size="68" font-weight="750" letter-spacing="-2.5">
<text x="73" y="272" fill="{GRAPHITE}">Você escolhe</text>
<text x="73" y="353" fill="{GRAPHITE}">o que procura.</text>
<text x="73" y="452" fill="{ORANGE}" font-size="48">O DealWatch acompanha.</text>
</g>
<text x="74" y="533" font-family="system-ui,sans-serif" font-size="25" fill="#685247">Alertas personalizados no Telegram</text>
<circle cx="986" cy="311" r="147" fill="#382d27" stroke="#563f34" stroke-width="2"/>
<circle cx="986" cy="311" r="174" fill="none" stroke="#563f34" stroke-width="2"/>
{mark("translate(874 199) scale(3.5)")}''',
        "DealWatch, alertas personalizados no Telegram",
    ), encoding="utf-8")


if __name__ == "__main__":
    main()
