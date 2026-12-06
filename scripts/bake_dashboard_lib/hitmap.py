"""Hit targets: styles that carry what a screen cell is (hot / tag), the map read off a rendered frame,
and the per-frame state the event handlers read (_FRAME)."""
import itertools
from collections import deque

from rich.style import Style

from . import theme, motion


# A clickable piece carries its target in its Style's meta ({"hit": target}: hot() below), so the
# hit map is read off the very segments the frame draws (frame()), never from a second layout that
# could drift from the first. Targets (a tuple, its kind first):
#   ("led", id) an LED cell (a dive slug or "ml:i")     ("rib", slug) a ribbon name
#   ("board", slug) an SP gap board row                 ("ms", i) a moveset in the identity card's gap strip
#   ("row", slug) a dive table / browse row             ("sort", key) a table header (SORT_COLS)
#   ("bin", league, i, nb) a histogram bar's column     ("item", slug) a name in a bin's list
#   ("cell", scatter id, row, col) a chart plot cell    ("legend", key) a chart legend entry
#   ("spread", index) a spread in a clicked cell's list ("zoomnote",) the chart's zoom note
#   ("charttitle", slug) the chart's title              ("key", key) a footer key hint
#   ("step", label) a chain step                        ("chip", text) an attention chip
#   ("panel", title) a panel's title badge              ("pop", ...) the comparison popup's own
# _FRAME: the side tables a frame's targets point into (each bin's members, each plot's geometry).
# It is the collector the renderers write into: frame() installs a fresh one per frame (new_tables)
# and returns it, so the event handlers are given the tables of the frame on screen; a render
# outside frame() (print once, a test of one panel) only adds to the one in place.
def new_tables(prev=None):
    """Empty frame tables; prev_scatter: the plots of `prev` (the hover's geometry: the frame it was on)."""
    return {"bins": {}, "scatter": {}, "prev_scatter": prev["scatter"] if prev else {}, "popup": None}


_FRAME = new_tables()
_SID = itertools.count()                             # plot ids: never reused, so a cached block's ids stay valid
_META = {}                                           # a style's marshalled meta -> its hit target (cache)


def hot(style, *target):
    """style (a style string, a Style or None) carrying a hit target."""
    if motion._FX:                                          # click feedback: the clicked thing flashes (motion)
        f = motion.fx("click")
        if f is not None and f[1] == target:
            st = Style.parse(style) if isinstance(style, str) else (style or Style())
            return st + Style(bgcolor=theme.mix(theme.ACC_BRIGHT, theme.BG, motion.ease_out(f[0]))) + Style(meta={"hit": target})
    k = (style, target)
    try:
        return _HOT[k]
    except (KeyError, TypeError):                    # (a Style is hashable too; anything else: built each time)
        pass
    st = Style.parse(style) if isinstance(style, str) else (style or Style())
    st = st + Style(meta={"hit": target})
    try:
        if len(_HOT) > 20000:
            _HOT.clear()
        _HOT[k] = st
    except TypeError:
        pass
    return st


_HOT = {}                                            # (style, target) -> the Style hot() made (thousands a frame)


def tag(text, *target):
    """text (a Text) with a hit target over all of it; returns it."""
    text.stylize(Style(meta={"hit": target}))
    return text


def hit_map(lines):
    """{row: [(x0, x1, target)]} of rendered lines (lists of Segments): runs of cells whose style
    carries a hit target, adjacent runs of one target merged."""
    out = {}
    for y, line in enumerate(lines):
        x, spans = 0, []
        for seg in line:
            n = seg.cell_length
            st = seg.style
            m = st._meta if st is not None else None
            if m and n:
                t = _META.get(m)
                if t is None:
                    t = _META[m] = tuple((st.meta or {}).get("hit") or ())
                if t:
                    if spans and spans[-1][1] == x and spans[-1][2] == t:
                        spans[-1][1] = x + n
                    else:
                        spans.append([x, x + n, t])
            x += n
        if spans:
            out[y] = [tuple(sp) for sp in spans]
    return out


def hit_at(hits, x, y):
    """The target at cell (x, y) of a hit map, or None."""
    for x0, x1, t in (hits or {}).get(y, ()):
        if x0 <= x < x1:
            return t
    return None


def hit_cells(hits, target):
    """[(x, y)] of every cell a target covers (tests, the LED check)."""
    return [(x, y) for y, spans in (hits or {}).items() for x0, x1, t in spans if t == target for x in range(x0, x1)]


class Lines:
    """Pre-rendered lines (frame()) as a renderable: Live draws them as they are."""

    def __init__(self, lines):
        self.lines = lines

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for i, line in enumerate(self.lines):
            yield from line
            if i < len(self.lines) - 1:
                yield Segment.line()


def overlay(base, top, x0, y0):
    """base lines with the lines of `top` laid over them from cell (x0, y0) (the popup)."""
    from rich.segment import Segment
    out = list(base)
    for i, row in enumerate(top):
        y = y0 + i
        if not 0 <= y < len(out):
            continue
        w = Segment.get_line_length(row)
        line = list(out[y])
        n = Segment.get_line_length(line)
        if n < x0 + w:
            line.append(Segment(" " * (x0 + w - n)))
            n = x0 + w
        left, _, right = Segment.divide(line, [x0, x0 + w, n])
        out[y] = list(left) + list(row) + list(right)
    return out


_PERF = deque(maxlen=60)                             # (render ms, event -> frame ms or None) of the last frames
_GEN = [0]                                           # bumped when something off-screen changes a block (a sprite decoded)
