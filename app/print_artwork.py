import html
import re
import unicodedata

from .models import TrendItem


def _text(value: str, limit: int = 36) -> str:
    normalized = unicodedata.normalize("NFKC", value or "")
    return html.escape(re.sub(r"[^\w /-]", "", normalized, flags=re.UNICODE)[:limit])


def _colors(category: str) -> tuple[str, str, str]:
    return {
        "体育": ("#073b4c", "#ffd166", "#06d6a0"),
        "演唱会与明星": ("#231942", "#f72585", "#4cc9f0"),
        "动漫与电影": ("#14213d", "#fca311", "#e5e5e5"),
    }.get(category, ("#263238", "#ffb703", "#8ecae6"))


def _keyword_line(item: TrendItem) -> str:
    words = item.spanish_keywords or item.keywords
    return " / ".join(_text(word, 20) for word in words[:3]) or "trend / fan / style"


def _sports_art(accent: str, secondary: str, variant: int) -> str:
    if variant == 0:
        return (
            f'<circle cx="600" cy="500" r="228" fill="none" stroke="{accent}" stroke-width="30"/>'
            f'<path d="M600 272v456M372 500h456M438 338l324 324M762 338L438 662" '
            f'fill="none" stroke="{secondary}" stroke-width="15" stroke-linecap="round"/>'
            f'<path d="M170 820C320 700 430 900 575 790s275 80 455-72" fill="none" '
            f'stroke="{accent}" stroke-width="28" stroke-linecap="round"/>'
        )
    if variant == 1:
        return (
            f'<path d="M210 770L410 560l112 90 178-260 290 290" fill="none" stroke="{accent}" '
            f'stroke-width="32" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M195 850h810M250 910h700" stroke="{secondary}" stroke-width="16" '
            f'stroke-linecap="round"/>'
            f'<circle cx="700" cy="365" r="122" fill="none" stroke="{secondary}" stroke-width="20"/>'
            f'<path d="M700 243v244M578 365h244M614 279l172 172M786 279L614 451" '
            f'stroke="{accent}" stroke-width="11"/>'
        )
    return (
        f'<path d="M600 175l45 110 117-50-50 117 113 48-124 18 22 125-92-88-92 88 22-125-124-18 '
        f'113-48-50-117 117 50z" fill="none" stroke="{accent}" stroke-width="22" '
        f'stroke-linejoin="round"/>'
        f'<circle cx="600" cy="520" r="170" fill="none" stroke="{secondary}" stroke-width="24"/>'
        f'<path d="M600 350v340M430 520h340M480 400l240 240M720 400L480 640" '
        f'stroke="{accent}" stroke-width="14"/>'
        f'<path d="M300 820h600" stroke="{secondary}" stroke-width="22" stroke-linecap="round"/>'
    )


def _concert_art(accent: str, secondary: str, variant: int) -> str:
    if variant == 0:
        bars = "".join(
            f'<rect x="{300 + index * 72}" y="{690 - height}" width="38" height="{height}" '
            f'rx="19" fill="{accent}"/>'
            for index, height in enumerate((110, 220, 360, 180, 300, 430, 250, 150))
        )
        return (
            f'<path d="M170 510C260 320 350 700 440 510s180-190 270 0 180 190 320-45" '
            f'fill="none" stroke="{secondary}" stroke-width="22" stroke-linecap="round"/>'
            f'{bars}'
            f'<circle cx="600" cy="210" r="54" fill="none" stroke="{accent}" stroke-width="22"/>'
            f'<path d="M600 264v160M540 420h120" stroke="{accent}" stroke-width="22" '
            f'stroke-linecap="round"/>'
        )
    if variant == 1:
        return (
            f'<path d="M260 880L470 300M400 880L530 300M800 880L670 300M940 880L730 300" '
            f'stroke="{secondary}" stroke-width="28" stroke-linecap="round"/>'
            f'<path d="M300 880h600L770 690H430z" fill="none" stroke="{accent}" stroke-width="28" '
            f'stroke-linejoin="round"/>'
            f'<circle cx="600" cy="350" r="98" fill="none" stroke="{accent}" stroke-width="24"/>'
            f'<path d="M520 350h160M600 270v160" stroke="{secondary}" stroke-width="15"/>'
            f'<path d="M390 950h420" stroke="{accent}" stroke-width="24" stroke-linecap="round"/>'
        )
    return (
        f'<circle cx="600" cy="500" r="265" fill="none" stroke="{accent}" stroke-width="24"/>'
        f'<circle cx="600" cy="500" r="170" fill="none" stroke="{secondary}" stroke-width="18"/>'
        f'<path d="M600 150v150M600 700v150M250 500h150M800 500h150" stroke="{accent}" '
        f'stroke-width="22" stroke-linecap="round"/>'
        f'<path d="M380 500C440 420 500 580 560 500s120-80 180 0 120 80 180 0" fill="none" '
        f'stroke="{secondary}" stroke-width="18" stroke-linecap="round"/>'
        f'<path d="M510 270l90-80 90 80-90 78z" fill="none" stroke="{accent}" stroke-width="18"/>'
    )


def _film_art(accent: str, secondary: str, variant: int) -> str:
    if variant == 0:
        holes = "".join(
            f'<circle cx="{300 + index * 150}" cy="300" r="22" fill="none" stroke="{secondary}" stroke-width="12"/>'
            f'<circle cx="{300 + index * 150}" cy="700" r="22" fill="none" stroke="{secondary}" stroke-width="12"/>'
            for index in range(5)
        )
        return (
            f'<rect x="205" y="250" width="790" height="500" rx="28" fill="none" stroke="{accent}" '
            f'stroke-width="28"/>{holes}'
            f'<path d="M330 650l135-190 118 132 106-154 180 212" fill="none" stroke="{secondary}" '
            f'stroke-width="26" stroke-linejoin="round"/>'
            f'<circle cx="770" cy="430" r="58" fill="none" stroke="{accent}" stroke-width="20"/>'
        )
    if variant == 1:
        return (
            f'<circle cx="600" cy="510" r="230" fill="none" stroke="{accent}" stroke-width="28"/>'
            f'<path d="M600 210l54 178 186 8-146 112 48 180-142-102-142 102 48-180-146-112 186-8z" '
            f'fill="none" stroke="{secondary}" stroke-width="20" stroke-linejoin="round"/>'
            f'<circle cx="600" cy="510" r="75" fill="{accent}"/>'
            f'<path d="M280 900h640" stroke="{secondary}" stroke-width="20" stroke-linecap="round"/>'
        )
    return (
        f'<path d="M245 760V330h710v430" fill="none" stroke="{accent}" stroke-width="28" '
        f'stroke-linejoin="round"/>'
        f'<path d="M300 680l150-205 105 130 102-155 200 230" fill="none" stroke="{secondary}" '
        f'stroke-width="26" stroke-linejoin="round"/>'
        f'<circle cx="800" cy="420" r="55" fill="none" stroke="{accent}" stroke-width="18"/>'
        f'<path d="M245 820h710M365 920h470" stroke="{secondary}" stroke-width="20" stroke-linecap="round"/>'
    )


def _general_art(accent: str, secondary: str, variant: int) -> str:
    if variant == 0:
        return (
            f'<path d="M190 760C330 590 410 830 540 650s220-170 350-10 170 120 240-20" '
            f'fill="none" stroke="{accent}" stroke-width="30"/>'
            f'<circle cx="360" cy="420" r="105" fill="none" stroke="{secondary}" stroke-width="22"/>'
            f'<circle cx="840" cy="420" r="105" fill="none" stroke="{secondary}" stroke-width="22"/>'
            f'<path d="M465 420h270M600 315v210" stroke="{accent}" stroke-width="20"/>'
        )
    if variant == 1:
        return (
            f'<path d="M260 820L420 580l140 100 170-300 210 220" fill="none" stroke="{accent}" '
            f'stroke-width="30" stroke-linejoin="round"/>'
            f'<path d="M220 900h760" stroke="{secondary}" stroke-width="20" stroke-linecap="round"/>'
            f'<circle cx="760" cy="320" r="74" fill="none" stroke="{secondary}" stroke-width="18"/>'
        )
    return (
        f'<path d="M600 190l84 170 188 27-136 132 32 186-168-88-168 88 32-186-136-132 188-27z" '
        f'fill="none" stroke="{accent}" stroke-width="24" stroke-linejoin="round"/>'
        f'<circle cx="600" cy="520" r="80" fill="{secondary}"/>'
        f'<path d="M330 850h540" stroke="{accent}" stroke-width="24" stroke-linecap="round"/>'
    )


def make_print_svg(item: TrendItem, variant: int = 0) -> str:
    _, accent, secondary = _colors(item.category)
    category = _text(item.category, 28)
    keywords = _keyword_line(item)
    variant = variant % 3
    if item.category == "体育":
        art = _sports_art(accent, secondary, variant)
    elif item.category == "演唱会与明星":
        art = _concert_art(accent, secondary, variant)
    elif item.category == "动漫与电影":
        art = _film_art(accent, secondary, variant)
    else:
        art = _general_art(accent, secondary, variant)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1200" viewBox="0 0 1200 1200">'
        f'<title>{category} print {variant + 1}</title>'
        f'<desc>Original abstract print direction based on: {keywords}</desc>'
        f'<g stroke-linecap="round" stroke-linejoin="round">{art}</g>'
        f'<text x="600" y="1020" text-anchor="middle" fill="{accent}" font-family="Arial,sans-serif" '
        f'font-size="30" font-weight="700" letter-spacing="2">{category.upper()}</text>'
        f'<text x="600" y="1070" text-anchor="middle" fill="{secondary}" font-family="Arial,sans-serif" '
        f'font-size="21">{keywords}</text>'
        '</svg>'
    )
