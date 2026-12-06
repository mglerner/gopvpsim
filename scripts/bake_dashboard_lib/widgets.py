"""Small renderables every panel uses: badges, chips, keycaps, meters, sparklines, the braille canvas,
block digits, section rules, text fitting."""
from rich.cells import cell_len
from rich.padding import Padding
from rich.panel import Panel
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import theme, hitmap


def gradient(frac, width, dark, bright, track=theme.TROUGH, glint=None):
    """A meter on a solid track whose filled cells fade dark -> bright, ending on an eighth of a cell.
    glint: a step count; the filled cell at that step (mod the filled length) is lit (the live bar's
    shimmer: one cell a second)."""
    frac = max(0.0, min(1.0, frac))
    width = max(0, width)
    n = int(round(frac * width)) if theme.ASCII else int(frac * width + 1e-9)
    eighths = 0 if theme.ASCII or n >= width else int((frac * width - n) * 8)
    t = Text()
    g = glint % n if glint is not None and n else None
    for i in range(n):
        c = theme.mix(dark, bright, i / max(1, width - 1))
        t.append(theme.FULL, Style(color=theme.mix(c, "#ffffff", 0.55) if i == g else c, bgcolor=None if theme.MONO else track))
    if eighths:
        t.append(theme.PARTIAL[eighths - 1], Style(color=theme.mix(dark, bright, n / max(1, width - 1)), bgcolor=None if theme.MONO else track))
    t.append((theme.EMPTY if theme.ASCII or theme.MONO else " ") * (width - n - bool(eighths)), Style(color=theme.BORDER, bgcolor=None if theme.MONO else track))
    return t


def sparkline(values, lo=None, hi=None, body=None, cap=theme.ACC_BRIGHT):
    """A strip chart: one dim column per value on a lane, the latest one bright."""
    t = Text()
    if not values:
        return t
    body = body or theme.mix(theme.BG, theme.ACCENT, 0.55)
    lo = min(values) if lo is None else lo
    hi = max(values) if hi is None else hi
    span = (hi - lo) or 1.0
    for i, v in enumerate(values):
        x = max(0.0, min(1.0, (v - lo) / span))
        t.append(theme.SPARK[min(len(theme.SPARK) - 1, int(x * (len(theme.SPARK) - 1) + 0.5))],
                 Style(color=cap if i == len(values) - 1 else body, bgcolor=None if theme.MONO or theme.ASCII else theme.LANE))
    return t


def badge(title, note="", accent=theme.ACCENT, solid=False):
    t = Text()
    t.append(f" {title} ", hitmap.hot(f"bold {theme.BAR_BG} on {accent}" if solid else f"bold {theme.mix(accent, '#ffffff', 0.15)} on {theme.mix(theme.BG, accent, 0.20)}",
                               "panel", str(title)))
    if note:
        t.append_text(note if isinstance(note, Text) else Text(" " + note.strip() + " ", f"italic {theme.FAINT}"))
    return t


def panel(title, body, note="", accent=theme.ACCENT, solid=False, **kw):
    return Panel(body, title=badge(title, note, accent, solid), title_align="left", box=theme.BOX,
                 border_style=theme.BORDER, padding=(0, 1), **kw)


def keycap(key, solid=True):
    return Text(f" {key} ", f"bold {theme.BAR_BG} on {theme.ACCENT}" if solid else f"bold {theme.mix(theme.ACCENT, '#ffffff', 0.2)} on {theme.mix(theme.BAR_BG, theme.ACCENT, 0.22)}")


def kv(pairs, key_w=None):
    g = Table.grid(padding=(0, 2))
    g.add_column(style=theme.FAINT, justify="right", no_wrap=True, min_width=key_w or max((len(k) for k, _ in pairs), default=1))
    g.add_column(no_wrap=True, overflow=theme.ELLIP)
    for k, v in pairs:
        g.add_row(k, v)
    return g


def band(left, right=None):
    """One full-width line on the darker band (header, footer)."""
    if right is None:
        return Padding(left, 0, style=f"on {theme.BAR_BG}", expand=True)
    g = Table.grid(expand=True)
    g.add_column(justify="left", no_wrap=True, overflow=theme.ELLIP)
    g.add_column(justify="right", no_wrap=True, min_width=len(right.plain))
    g.add_row(left, right)
    return Padding(g, 0, style=f"on {theme.BAR_BG}", expand=True)


def chip(msg, glyph, color, solid=False, tight=False):
    tint = f"bold {color} on {theme.mix(theme.BAR_BG, color, 0.22)}"
    head, sep, rest = msg.partition(": ")
    pad = "" if tight else " "
    if not solid:
        return Text(f"{pad}{glyph} {msg}{pad}", tint)
    fill = theme.RED_FILL if color == theme.RED else color
    return Text(f"{pad}{glyph} {head} ", f"bold {theme.BAR_BG} on {fill}").append(f" {rest}{pad}" if sep else "", tint)


def section_rule(label, width, right=""):
    """A section's heading inside a panel (visual system section 2): a FAINT label, a TROUGH rule to
    the edge, `right` (FAINT; a Text keeps its own styles) at its end. A `right` that does not fit
    beside the label goes whole (never cut)."""
    t = Text(no_wrap=True, overflow="crop")
    t.append(label + " ", theme.FAINT)
    rt = right if isinstance(right, Text) else Text(right, theme.FAINT)
    if rt.plain and cell_len(t.plain) + 3 + rt.cell_len + 2 > width:
        rt = Text("")
    n = max(1, width - cell_len(t.plain) - (rt.cell_len + 3 if rt.plain else 0))
    t.append(("-" if theme.ASCII else "─") * n, None if theme.MONO else theme.TROUGH)
    if rt.plain:
        t.append(" ").append_text(rt).append(" ").append("-" if theme.ASCII else "─", None if theme.MONO else theme.TROUGH)
    return t


def section_rule_fit(label, width, *rights):
    """section_rule with the first of `rights` (longest first) that fits beside the label; none
    fitting: the bare rule."""
    for right in rights:
        r = section_rule(label, width, right)
        if right and right in r.plain:
            return r
    return section_rule(label, width)


def border_title(title, width, right=None, note=""):
    """A panel title (badge) with `right` (keycaps) pushed to the top border's right end when the
    border has room for both, else the badge alone (Rich pads a title with a space either side)."""
    t = badge(title, note)
    if right is None:
        return t
    fill = width - 6 - cell_len(t.plain) - cell_len(right.plain)
    if fill < 3:
        return t
    return t.append(theme.BOX.top * fill, theme.BORDER).append_text(right)


def border_note(pieces, width):
    """A bottom-border note: the pieces joined by ' · ' while they fit (whole pieces, in order of
    priority; the first always), as an italic FAINT Text."""
    out = ""
    for p in pieces:
        if not p:
            continue
        nxt = p if not out else f"{out} {theme.DOT} {p}"
        if not out or cell_len(nxt) + 2 <= width - 4:
            out = nxt
    return Text(f" {out} ", f"italic {theme.FAINT}")



class Canvas:
    """w x h character cells of braille dots (2 x 4 per cell; one colour per cell); --ascii: one
    point per cell, drawn with the glyph passed to dot()."""
    _DOT = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.sx, self.sy = (1, 1) if theme.ASCII else (2, 4)
        self.bits = [[0] * w for _ in range(h)]
        self.ch = [[" "] * w for _ in range(h)]
        self.color = [[theme.FAINT] * w for _ in range(h)]

    def dot(self, px, py, color, glyph="*"):
        if 0 <= px < self.sx * self.w and 0 <= py < self.sy * self.h:
            r, c = py // self.sy, px // self.sx
            if theme.ASCII:
                if self.ch[r][c] == " " or glyph == "*":
                    self.ch[r][c] = glyph
            else:
                self.bits[r][c] |= self._DOT[py % 4][px % 2]
            self.color[r][c] = color

    def line(self, x0, y0, x1, y1, color, glyph="*", every=1):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy, err, i = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1), dx + dy, 0
        while True:
            if i % every == 0:
                self.dot(x0, y0, color, glyph)
            i += 1
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err, x0 = err + dy, x0 + sx
            if e2 <= dx:
                err, y0 = err + dx, y0 + sy

    def row(self, r):
        t = Text(no_wrap=True)
        for c in range(self.w):
            ch = self.ch[r][c] if theme.ASCII else (chr(0x2800 + self.bits[r][c]) if self.bits[r][c] else " ")
            t.append(ch, None if theme.MONO else self.color[r][c])
        return t


def fit_spans(t, width, free_tail=False):
    """A Text cut to `width` cells at a boundary between its styled pieces (each a number with its
    unit, a label), never inside one: whole pieces drop from the right and "…" ("..." in --ascii)
    marks the cut. free_tail: the last piece is free text (a milestone's label), cut inside it
    instead when what is before it fits with a few of its characters (a bare time and "…" says
    nothing)."""
    from rich.cells import cell_len
    if cell_len(t.plain) <= width:
        return t
    mark = "..." if theme.ASCII else "…"                    # (--ascii would turn "…" into a period)
    last = max((sp.start for sp in t.spans), default=0)
    if free_tail and cell_len(t.plain[:last]) + 4 + len(mark) <= width:
        out = t[:width - len(mark)]
        out.rstrip()
        return out.append(mark, theme.FAINT)
    cuts = sorted({sp.end for sp in t.spans} | {sp.start for sp in t.spans})
    k = max((c for c in cuts if cell_len(t.plain[:c].rstrip()) + len(mark) <= width), default=0)
    out = t[:k]
    out.rstrip()
    return out.append(mark, theme.FAINT)


def fit_units(text, width):
    """text cut to `width` at a unit boundary (', ', '; ', ' (' first, else a space), never inside
    a number and its unit; '...' marks the cut."""
    if len(text) <= width:
        return text
    cut = text[:max(0, width - 3)]
    for sep in (", ", "; ", " ("):
        k = cut.rfind(sep)
        if k > width // 3:
            return cut[:k] + "..."
    k = cut.rfind(" ")
    return (cut[:k] if k > 0 else cut) + "..."
BIG = {"0": ("█▀█", "█ █", "▀▀▀"), "1": ("▀█ ", " █ ", "▀▀▀"), "2": ("▀▀█", "█▀▀", "▀▀▀"), "3": ("▀▀█", " ▀█", "▀▀▀"),
       "4": ("█ █", "▀▀█", "  ▀"), "5": ("█▀▀", "▀▀█", "▀▀▀"), "6": ("█▀▀", "█▀█", "▀▀▀"), "7": ("▀▀█", "  █", "  ▀"),
       "8": ("█▀█", "█▀█", "▀▀▀"), "9": ("█▀█", "▀▀█", "▀▀▀"), "h": ("█  ", "█▀█", "▀ ▀"), "m": ("     ", "█▀█▀█", "▀ ▀ ▀"),
       "s": ("   ", "█▀▀", "▄▄█"), "d": ("  █", "█▀█", "▀▀▀"), ":": (" ", "▀", "▀"), " ": ("  ", "  ", "  "),
       "~": ("    ", "▄▀▄▀", "    "), "?": ("▀▀█", " █▀", " ▀ "), "+": (" ▄ ", "▀█▀", " ▀ "), ".": (" ", " ", "▀"),
       "-": ("   ", "▀▀▀", "   ")}


def big_text(s_):
    """Three Texts: s_ in the 3-row block digits (characters outside BIG are skipped)."""
    rows = ["", "", ""]
    for ch in s_:
        g = BIG.get(ch)
        if g is None:
            continue
        for i in range(3):
            rows[i] += g[i] + " "
    return [r.rstrip() for r in rows]


def wrap_spans(t, width):
    """A Text broken into lines of at most `width` cells between its styled pieces (each a phrase:
    a number with its unit, a note in parentheses), never inside one. A line that would end less
    than half full breaks after the last '; ' or ', ' instead, else the last space (a long piece of
    prose). [t] when it fits."""
    if cell_len(t.plain) <= width or width < 8:
        return [t]
    P = t.plain
    cuts = sorted({sp.start for sp in t.spans} | {sp.end for sp in t.spans} | {0, len(P)})
    out, a = [], 0
    while a < len(P):
        fits = [c for c in cuts if a < c and cell_len(P[a:c].rstrip()) <= width]
        k = max(fits, default=None)
        if k is None or (k - a < width // 2 and cell_len(P[a:].rstrip()) > width):
            seg = P[a:a + width + 1]
            alt = max((seg.rfind(x) + len(x) for x in ("; ", ", ") if seg.rfind(x) > 0), default=-1)
            if alt <= width // 3:
                alt = seg.rfind(" ") + 1
            if alt > 0 and seg[:alt].count("(") > seg[:alt].count(")") and seg.rfind(" (", 0, alt) > 0:
                alt = seg.rfind(" (", 0, alt) + 1    # never inside a parenthesis ("(30" / "sweeps)"): before it
            if alt > 0 and (k is None or a + alt > k):
                k = a + alt
        if k is None:
            out.append(fit_spans(t[a:], width))
            break
        if P[k:k + 2] in ("; ", ", ") and cell_len(P[a:k + 1]) <= width:
            k += 1                                   # the separator stays at the end of its line
        piece = t[a:k]
        piece.rstrip()
        out.append(piece)
        a = k
        while a < len(t.plain) and t.plain[a] == " ":
            a += 1
    return out
