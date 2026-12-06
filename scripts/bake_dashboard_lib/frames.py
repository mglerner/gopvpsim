"""Renderables that join panels: side by side with fused borders (Fused), stacked (VStack), cropped."""
from rich.style import Style
from rich.table import Table

from . import theme


class Inert:
    """A renderable drawn without its hit targets (an older bake's chart: nothing on it is clickable)."""

    def __init__(self, r):
        self.r = r

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for seg in console.render(self.r, options):
            yield Segment(seg.text, seg.style.clear_meta_and_links() if seg.style else None, seg.control)


class Beside:
    """left (a renderable) at width lw, then a gap, then the right column's lines at rw, cropped to
    the left's height: the right column never adds a row (it gives rows back first when the left
    sheds). right(n, console) returns at most n rendered lines (lists of Segments)."""

    def __init__(self, left, lw, right, rw, gap=2):
        self.left, self.lw, self.right, self.rw, self.gap = left, lw, right, rw, gap

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        L = console.render_lines(self.left, options.update(width=self.lw, height=None))
        R = self.right(len(L), console)
        for i, line in enumerate(L):
            yield from line
            yield Segment(" " * self.gap)
            if i < len(R):
                yield from R[i]
            else:
                yield Segment(" " * self.rw)
            yield Segment.line()

    def __rich_measure__(self, console, options):
        from rich.measure import Measurement
        return Measurement(self.lw + self.gap + self.rw, self.lw + self.gap + self.rw)


class Crop:
    """A renderable cut to its first `height` lines: the last resort when even the most compact
    level is taller than the screen (the header and the attention line survive, the bottom goes)."""

    def __init__(self, renderable, height):
        self.r, self.h = renderable, max(1, height)

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for line in console.render_lines(self.r, options.update(height=None), pad=False)[:self.h]:
            yield from line
            yield Segment.line()


def _pair(console, left, right, right_w):
    """Two panels side by side with one height."""
    W = console.width
    hl = len(console.render_lines(left, console.options.update_width(W - right_w)))
    hr = len(console.render_lines(right, console.options.update_width(right_w)))
    left.height = right.height = max(hl, hr)
    g = Table.grid(expand=True, padding=0)
    g.add_column(ratio=1)
    g.add_column(width=right_w)
    g.add_row(left, right)
    f = Fused(g, [W - right_w - 1])
    f._h = max(hl, hr)                               # known height: render() need not render it again
    return f


# One frame per row band: two abutting panels' borders (x, x + 1) become one divider at x + 1.
# A box character's arms (up, down, left, right); the divider's character is the union of both sides'.
_ARMS = {"╭": (0, 1, 0, 1), "╮": (0, 1, 1, 0), "╰": (1, 0, 0, 1), "╯": (1, 0, 1, 0), "│": (1, 1, 0, 0),
         "─": (0, 0, 1, 1), "├": (1, 1, 0, 1), "┤": (1, 1, 1, 0), "┬": (0, 1, 1, 1), "┴": (1, 0, 1, 1), "┼": (1, 1, 1, 1)}
_JOIN = {v: k for k, v in _ARMS.items()}


def _fuse_pair(lc, rc):
    """(left, right) characters for two abutting border cells, or None (not both borders)."""
    if lc in "+|" and rc in "+|" and lc and rc:      # box.ASCII: '++' -> '-+', '||' -> ' |'
        return ("-" if lc == "+" else " "), ("|" if lc == rc == "|" else "+")
    a, b = _ARMS.get(lc), _ARMS.get(rc)
    if a is None or b is None or lc == "─" or rc == "─":
        return None
    arms = (a[0] or b[0], a[1] or b[1], a[2], b[3])
    j = _JOIN.get(arms)
    return None if j is None else ("─" if a[2] else " ", j)


def fuse_seams(lines, xs):
    """Rendered lines of side-by-side panels with each seam (the left panel's right border at x,
    the right one's left border at x + 1) drawn as one divider: top '╮╭' -> '─┬', body '││' -> ' │'
    (the '│' in TROUGH), bottom '╯╰' -> '─┴'. Widths, heights and every hit target stay put."""
    from rich.segment import Segment
    out = []
    for line in lines:
        for x in xs:
            n = Segment.get_line_length(line)
            if x < 0 or n < x + 2:
                continue
            a, lseg, rseg, b = Segment.divide(line, [x, x + 1, x + 2, n])
            lt, rt = "".join(g.text for g in lseg), "".join(g.text for g in rseg)
            got = _fuse_pair(lt, rt) if len(lt) == len(rt) == 1 else None
            if got is None:
                continue
            ls = lseg[-1].style
            rs = rseg[-1].style
            if got[1] in ("│", "|"):                 # a body row: the quiet divider
                rs = (rs or Style()) + Style(color=theme.TROUGH)
            line = list(a) + [Segment(got[0], ls), Segment(got[1], rs)] + list(b)
        out.append(line)
    return out


class Fused:
    """A row band (a grid of panels side by side) drawn as one frame (fuse_seams at xs)."""

    def __init__(self, r, xs):
        self.r, self.xs = r, xs

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        for line in fuse_seams(console.render_lines(self.r, options.update(height=None)), self.xs):
            yield from line
            yield Segment.line()


def _set_cell(line, x, ch):
    """A rendered line (segments) with the cell at x replaced by ch, in that cell's style."""
    from rich.segment import Segment
    n = Segment.get_line_length(line)
    if not 0 <= x < n:
        return line
    a, mid, b = Segment.divide(line, [x, x + 1, n])
    st = mid[-1].style if mid else None
    return list(a) + [Segment(ch, st)] + list(b)


_PLAIN_BOTTOM = set("╰─╯+- ")
_TEE = {"╭": "├", "╮": "┤"}


class VStack:
    """Panels stacked in one column, drawn as one frame: a panel's plain bottom border (no note in
    it) and the next panel's top border become one rule, its ends '├' / '┤' (ASCII: '+'). The
    stack is one row shorter per join (vstack_joins)."""

    def __init__(self, parts):
        self.parts = parts

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        out = []
        for p in self.parts:
            lines = console.render_lines(p, options.update(height=None))
            if out and lines and set("".join(g.text for g in out[-1])) <= _PLAIN_BOTTOM:
                out.pop()
                top = lines[0]
                n = Segment.get_line_length(top)
                text = "".join(g.text for g in top)
                for x in (0, n - 1):
                    if text[x:x + 1] in _TEE:
                        top = _set_cell(top, x, _TEE[text[x]])
                lines = [top] + lines[1:]
            out.extend(lines)
        for line in out:
            yield from line
            yield Segment.line()


def vstack_joins(console, parts, w):
    """The rows VStack saves for these panels at width w (a join per plain bottom border)."""
    n = 0
    for p in parts[:-1]:
        last = console.render_lines(p, console.options.update(width=w, height=None))[-1]
        n += set("".join(g.text for g in last)) <= _PLAIN_BOTTOM
    return n
