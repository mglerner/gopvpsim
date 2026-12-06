"""Palette, glyph sets (configure: Unicode / --ascii) and colour arithmetic. Glyph names are rebound by
configure(), so other modules read them as theme.NAME."""
import time
import unicodedata
from functools import lru_cache

from rich import box
from rich.color import Color, ColorSystem, ColorType, blend_rgb

from . import logparse


# The palette and the 256-colour fix come from ~/coding/DNA/cluster/dashboard.py. Every colour
# is a hex value (named ANSI colours follow the terminal profile). Roles, one each: cyan =
# chrome and time, amber = the live dive and nothing else, violet = the next dive, olive =
# done and fine, lemon + triangle = look at this, red (bold, always with a glyph or word) =
# needs a human.
ASCII = False
MONO = False                       # set by render(): no colour, so meaning needs a glyph
BG, BAR_BG = "#2c313c", "#21252b"
INK, VALUE, DIM, FAINT, SOCKET_C = "#eef0f4", "#dcdfe4", "#9da5b4", "#7f8796", "#6f7789"
BORDER, TROUGH, BAND, HEAD_BG = "#565e70", "#3e4452", "#323846", "#394050"
ACCENT, ACC_DARK, ACC_BRIGHT = "#56b6c2", "#1f6f7d", "#8be9f4"
RED, RED_FILL = "#ff6e7a", "#ee1133"     # text and glyphs / the solid chip fill only
WARN, OK, VIOLET = "#e6e06a", "#98c379", "#c678dd"
# the live dive is white / near-white (amber would read as Ultra League); it breathes in --watch
RUN_DARK, RUN_BRIGHT = "#8a93a6", "#f6f8fc"
NEXT_C = "#aeb6c4"                 # the next dive's glyph: a light grey (no league hue, not the live white)
# League hues from the sibling app (../gobattlekit/src/gobattlekit/theme.py): filled cells and bars
# use them exactly; text on the dark page uses a tint with >= 4.5:1 contrast (league_text below).
LEAGUE_HUE = {"Great": "#1565C0", "Ultra": "#F9A825", "Master": "#6A1B9A"}


def configure(ascii_=False):
    """Pick the glyph set (--ascii)."""
    global ASCII, BOX, FULL, EMPTY, DIAMOND, LED, SOCKET, LIVE_G, SPARK, PARTIAL, VBAR, DOT, ARROW
    global G_OK, G_BAD, G_WARN, G_ON, G_OFF, G_NEXT, G_SEL, G_HEAVY, G_MARK, G_NOSUM, ELLIP
    ASCII = ascii_
    ELLIP = "crop" if ASCII else "ellipsis"        # Rich's ellipsis is a Unicode character
    BOX = box.ASCII if ASCII else box.ROUNDED
    FULL, EMPTY, DIAMOND = ("#", ".", "*") if ASCII else ("█", "░", "◆")
    LED = "#" if ASCII else "▊"
    SOCKET = "." if ASCII else "·"
    LIVE_G = "@" if ASCII else "◐"
    SPARK = " .:-=+*#%@" if ASCII else "▁▂▃▄▅▆▇█"
    PARTIAL = "" if ASCII else "▏▎▍▌▋▊▉"
    VBAR, DOT, ARROW = ("|", "-", "->") if ASCII else ("│", "·", "→")
    G_OK, G_BAD, G_WARN, G_ON, G_OFF, G_NEXT, G_SEL = (("+", "x", "!", "*", "o", ":", ">") if ASCII else
                                                       ("✓", "✗", "▲", "●", "○", "◌", "▶"))
    G_HEAVY = "o" if ASCII else "•"                # a waiting dive predicted at >= 2x its league's median
    G_MARK = "*" if ASCII else "◆"                 # a dive marked with x (table, LED strip)
    G_NOSUM = "?" if ASCII else "░"                # LED strip in a gap mode: finished, no chart summary yet (a light
                                                   # shade in the league's dim tint; --ascii '?': ':' is the next dive)


configure(False)


@lru_cache(maxsize=4096)
def mix(a, b, t):
    """The colour t of the way from a to b, as hex."""
    c = blend_rgb(Color.parse(a).get_truecolor(), Color.parse(b).get_truecolor(), max(0.0, min(1.0, t)))
    return f"#{int(c[0]):02x}{int(c[1]):02x}{int(c[2]):02x}"


def _lab(rgb):
    r, g, b = (c / 255 for c in rgb)
    r, g, b = (((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in (r, g, b))
    xyz = ((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.9505, 0.2126 * r + 0.7152 * g + 0.0722 * b,
           (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.089)
    x, y, z = (c ** (1 / 3) if c > 0.008856 else 7.787 * c + 16 / 116 for c in xyz)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


_LEVELS = (0, 95, 135, 175, 215, 255)              # xterm's 6x6x6 cube (16-231), then its 24 greys (232-255)
_CUBE = [(16 + 36 * r + 6 * g + b, _lab((_LEVELS[r], _LEVELS[g], _LEVELS[b]))) for r in range(6) for g in range(6) for b in range(6)] \
    + [(232 + i, _lab((8 + 10 * i,) * 3)) for i in range(24)]      # not 0-15: a terminal theme redefines those
_rich_downgrade = Color.downgrade


@lru_cache(maxsize=4096)
def _downgrade(self, system):
    """In a 256-colour terminal (tmux without COLORTERM=truecolor) Rich rounds each channel onto
    the 6x6x6 cube, whose first step above black is 95, so dark tints came out mid-grey. Take the
    nearest of the 240 fixed colours by CIELAB distance instead (from the DNA dashboard)."""
    if system == ColorSystem.EIGHT_BIT and self.type == ColorType.TRUECOLOR:
        lab = _lab(tuple(self.triplet))
        return Color.from_ansi(min(_CUBE, key=lambda c: sum((u - v) ** 2 for u, v in zip(lab, c[1])))[0])
    return _rich_downgrade(self, system)


Color.downgrade = _downgrade

LANE = mix(BG, "#ffffff", 0.045)
LIVE_TRACK = mix(TROUGH, "#ffffff", 0.16)
DONE_DARK, DONE_BRIGHT = mix(BG, OK, 0.66), mix(OK, "#ffffff", 0.40)   # dark end >= 3.5:1 on BG


def _rel_lum(hexc):
    """WCAG relative luminance of a hex colour."""
    r, g, b = (int(hexc.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two hex colours (1 .. 21)."""
    la, lb = sorted((_rel_lum(a), _rel_lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def shade_to(hue, target, bg=BG):
    """The colour on the line bg -> hue -> white (in 1 % steps) nearest the hue whose contrast
    against bg reaches `target`: a tint when the hue is darker than that, a shade when brighter."""
    if contrast(hue, bg) < target:
        for i in range(101):
            c = mix(hue, "#ffffff", i / 100)
            if contrast(c, bg) >= target:
                return c
        return "#ffffff"
    best = hue
    for i in range(100, -1, -1):
        c = mix(bg, hue, i / 100)
        if contrast(c, bg) < target:
            return best
        best = c
    return best


# text: >= 4.5:1 on the page (tests assert it); LEDs: a done dive fades dim (fast) -> bright (slow)
# inside its league's hue, the dim end the exact hue where that is readable as a filled cell
def ansi_hex(c):
    """The colour a 256-colour terminal shows for c (our CIELAB downgrade), as hex."""
    t = Color.parse(c).downgrade(ColorSystem.EIGHT_BIT).get_truecolor()
    return f"#{t.red:02x}{t.green:02x}{t.blue:02x}"


def text_tint(h, target=4.5):
    """h if it reads at `target`:1 on the page, else the nearest tint that does, in truecolour AND
    after the 256-colour downgrade (Great's 4.5:1 tint #699cd6 drops to 3.5:1 there as 67)."""
    t = target
    while True:
        c = h if contrast(h, BG) >= t else shade_to(h, t)
        if (contrast(ansi_hex(c), ansi_hex(BG)) >= target and contrast(c, BG) >= target) or t > 12:
            return c
        t += 0.1


LEAGUE_TEXT = {lg: text_tint(h) for lg, h in LEAGUE_HUE.items()}
# (the bright ends stop at ~7.5:1 so that a 256-colour terminal keeps them apart: Great 153, Ultra
# 179, Master 182; brighter, Master's lands on 189, a blue-lavender next to Great's)
LEAGUE_LED = {lg: (h if 2.0 <= contrast(h, BG) <= 3.0 else shade_to(h, 2.4), shade_to(h, max(7.5, contrast(h, BG) + 1.5)))
              for lg, h in LEAGUE_HUE.items()}


SEL_ROW_BG = mix(BG, ACCENT, 0.35)     # the selected table row (its league tag is drawn in INK there)


def league_text(lg):
    return LEAGUE_TEXT.get(lg, ACCENT)


def breathe(period=4):
    """0..1..0 over `period` seconds in whole-second steps (watch mode redraws once a second)."""
    x = (int(time.time()) % period) / period
    return 1 - abs(2 * x - 1)


EIGHTHS = " ▁▂▃▄▅▆▇█"
G_GRID = "·"                     # a chart gridline dot (colour only; never drawn under --ascii / MONO)


_TRANS = {"×": "x", "→": ">", "←": "<", "…": ".", "–": "-", "—": "-", "≥": ">", "≤": "<", "µ": "u", "·": ".",
          "‘": "'", "’": "'", "“": '"', "”": '"', "°": "o", "±": "+", "≈": "~"}


def asciify(text):
    """text with every non-ASCII character replaced by ASCII of the same cell width: raw log text
    (a "×" in "4096 IVs × 68 opponents") and Rich's own ellipsis reach the screen in --ascii too."""
    if text.isascii():
        return text
    from rich.cells import cell_len
    out = []
    for ch in text:
        if ch.isascii():
            out.append(ch)
            continue
        w = cell_len(ch)
        r = _TRANS.get(ch) or unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()[:1] or "?"
        out.append((r * w)[:w])
    return "".join(out)


class Asciify:
    """--ascii: the renderable's output passed through asciify(), segment by segment."""

    def __init__(self, renderable):
        self.r = renderable

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for seg in console.render(self.r, options):
            yield seg if seg.control or seg.text.isascii() else Segment(asciify(seg.text), seg.style)


def bucket_colours(parts):
    """{bucket: (fill, ink)} for the buckets with time: one accent ramp (visual system: no rainbow
    bucket bars), ACC_DARK -> ACC_BRIGHT ranked by seconds, the largest brightest; html and other
    in BORDER. Ink: BAR_BG on the bright half, INK on the dark half. The letters still name them."""
    ks = sorted((k for k, _ in logparse.BUCKETS if parts.get(k) and k not in logparse.BUCKET_QUIET), key=lambda k: parts[k])
    out = {k: (BORDER, INK) for k in logparse.BUCKET_QUIET if parts.get(k)}
    for i, k in enumerate(ks):
        f = i / (len(ks) - 1) if len(ks) > 1 else 1.0
        out[k] = (mix(ACC_DARK, ACC_BRIGHT, f), BAR_BG if f >= 0.5 else INK)
    return out
