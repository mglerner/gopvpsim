"""The scatter chart of a dive (avg score / matchups won against SP rank), its legend, key and title."""
import math
import textwrap
import time

from rich.cells import cell_len
from rich.panel import Panel
from rich.style import Style
from rich.text import Text

from . import theme, hitmap, widgets, pokedata, summary, spgap


def nice_ticks(lo, hi, n=4, integer=False):
    """About n round tick values inside [lo, hi]; integer: whole-number steps only (a count axis)."""
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / max(1, n)
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    if integer:
        step = max(1, round(step)) if step >= 1 else 1
    t = math.ceil(lo / step) * step
    out = []
    while t <= hi + 1e-9:
        out.append(round(t, 10) + 0.0)               # + 0.0: no "-0" label
        t += step
    return out


class Marks(set):
    """scatter_rows' second value: the highlight keys moved one cell aside (a set, as before), plus
    slayer_cells, how many cells were drawn as slayer cells (the legend names the mark only then)."""
    slayer_cells = 0


HL = (("sp1", "SP rank 1"), ("best", "best avg"), ("most", "most won"))


def _ramp(above=None):
    """Density colours, few -> many spreads in one cell. above=True / False: the two halves of the
    accent ramp the plot uses on either side of SP rank 1's value (a cell whose spreads all beat it
    is lifted: ACCENT -> ACC_BRIGHT; at or below: ACC_DARK -> ACCENT at 55 %). No new hue."""
    if above is None:
        return [theme.mix(theme.BG, theme.ACCENT, 0.42), theme.mix(theme.BG, theme.ACCENT, 0.68), theme.ACCENT, theme.mix(theme.ACCENT, "#ffffff", 0.35), theme.mix(theme.ACCENT, "#ffffff", 0.75)]
    lo, hi = (theme.ACCENT, theme.ACC_BRIGHT) if above else (theme.ACC_DARK, theme.mix(theme.BG, theme.ACCENT, 0.55))
    return [theme.mix(lo, hi, i / 4) for i in range(5)]


def _hl_style():
    """(glyph, colour) per highlight; ascii / no colour get letters."""
    if theme.ASCII:
        return {"sp1": ("1", theme.INK), "best": ("A", theme.OK), "most": ("W", theme.ACC_BRIGHT), "slayer": ("s", "#e5c07b")}
    # (most won was ▲ in violet: ▲ also means "warned" and violet sits on Master and Poison)
    return {"sp1": ("◆", theme.INK), "best": ("●", theme.OK), "most": ("★", theme.ACC_BRIGHT), "slayer": ("×" if theme.MONO else "", "#e5c07b")}


def scatter_rows(sm, mi, kind, w, h, opts=None):
    """The plot: h rows of exactly w cells. Braille dots (2 x 4 per cell), each cell coloured by how
    many spreads fall in it; slayer cells gold; SP1 / best avg / most won as glyphs on top. y tick
    labels on the left, x ticks (SP rank, 1 at the right) on the last row. --ascii: one point per
    cell, a character per density step. Returns (rows, the highlight keys moved one cell aside
    because another highlight's spread holds their cell).
    opts (--watch): zoom (rank lo, rank hi): only those spreads, x over that span and y over their
    values; cell: spread indices whose cell is marked (a clicked cell); flash: a highlight key drawn
    reversed (its legend entry was clicked); cross: (row, col) of a light crosshair; drag: (col a,
    col b) shaded (a zoom being dragged). Each plot row's cells are one hit target ('plot', scatter
    id, row): the column is the click's offset into it; the geometry goes to _FRAME["scatter"]."""
    import numpy as np
    opts = opts or {}
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    rank_all = A[f"rank{mi}"].astype(float)
    n_all = len(rank_all)
    zoom = opts.get("zoom")
    sub = np.arange(n_all)
    if zoom:
        sub = np.nonzero((rank_all >= zoom[0]) & (rank_all <= zoom[1]))[0]
        if len(sub) < 2:
            sub, zoom = np.arange(n_all), None
    rlo, rhi = (float(zoom[0]), float(zoom[1])) if zoom else (1.0, float(n_all))
    rank = rank_all[sub]
    y = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"]).astype(float)[sub]
    n = len(rank)
    ph = h - 1
    ylo, yhi = float(y.min()), float(y.max())
    pad = max(0.5, (yhi - ylo) * 0.03)
    lo, hi = ylo - pad, yhi + pad
    sx, sy = (1, 1) if theme.ASCII else (2, 4)
    PY = ph * sy
    if kind == 2:
        # wins are whole numbers: a whole number of dot rows per value (or of values per dot row),
        # else some dot rows get two values and some none, and the cloud shows false stripes
        yl, yh = int(round(ylo)), int(round(yhi))
        R = yh - yl + 1
        per = PY // R if PY >= R else 0              # dot rows per value
        vpr = 0 if per else -(-R // PY)              # values per dot row
        used = R * per if per else -(-R // vpr)
        off = (PY - used) // 2

        def ymap(v):
            v = np.asarray(v, dtype=float)
            return ((yh - v) * per + (per - 1) // 2 if per else (yh - v) // vpr) + off
        a_, b_ = yl, yh
    else:
        def ymap(v):
            return np.rint((hi - np.asarray(v, dtype=float)) / (hi - lo) * (PY - 1))
        a_, b_ = ylo, yhi
    ticks = []
    for a, b, k in ((a_, b_, max(2, ph // 4)), (lo, hi, max(2, ph // 4)), (lo, hi, max(3, ph // 2)), (lo, hi, ph)):
        ticks = [t for t in nice_ticks(a, b, k, integer=kind == 2) if kind != 2 or a_ <= t <= b_]
        if len(ticks) >= 2:                          # at least two labels, or the axis has no scale
            break
    if len(ticks) < 2:
        ticks = sorted({a_, b_}) if kind == 2 else [lo, hi]
    fmt = (lambda v: f"{v:.0f}") if kind == 2 or (yhi - ylo) >= 20 else (lambda v: f"{v:g}")
    # the top of the cloud gets a label when the highest tick is well below it
    if int(ymap(max(ticks))) // sy - int(ymap(yhi)) // sy >= 3:
        ticks.append(int(yhi) if kind == 2 else yhi)
    # the gap ruler: the y axis from SP rank 1's row up to the best spread's (chart 2: the most won),
    # heavy and bright, the gap's value on its middle row (the free row nearest it: a tick label is
    # kept when it can be, never SP rank 1's row); none with no gap or both on one row
    yall = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"])
    y_sp1 = float(yall[ms["sp1"]])
    ruler = None
    gv = spgap.ms_gaps(sm, mi)[kind - 1]
    if gv and gv > 0:
        r_top = int(ymap(float(yall[ms["best" if kind == 1 else "most"]]))) // sy
        r_bot = int(ymap(y_sp1)) // sy
        if 0 <= r_top < r_bot < ph:
            ruler = (r_top, r_bot, (r_top + r_bot) // 2, f"+{gv:.1f}" if kind == 1 else f"+{gv}")
    lab_w = max([len(fmt(t)) for t in ticks] + ([len(ruler[3])] if ruler else []))
    cw = max(4, w - lab_w - 1)
    PX = cw * sx
    span = max(1.0, rhi - rlo)
    px = np.rint((rhi - rank) / span * (PX - 1)).astype(int)
    py = np.clip(ymap(y).astype(int), 0, PY - 1)
    r_, c_ = py // sy, px // sx
    counts = np.zeros((ph, cw), dtype=int)
    np.add.at(counts, (r_, c_), 1)
    lowest = np.full((ph, cw), np.inf)                # each cell's lowest value: above SP rank 1's when all its spreads are
    np.minimum.at(lowest, (r_, c_), y)
    bits = np.zeros((ph, cw), dtype=int)
    dots = np.array(widgets.Canvas._DOT)
    np.bitwise_or.at(bits, (r_, c_), dots[py % 4, px % 2])
    style = _hl_style()
    over = {}
    nudged = Marks()
    pos = np.full(n_all, -1)
    pos[sub] = np.arange(n)                          # spread index -> its place in the plotted subset
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        sl = pos[sl.astype(int)]
        sl = sl[sl >= 0]
    if sl is not None and len(sl):
        # a cell is drawn as slayer only when at least half its spreads are slayer IVs: a slayer
        # union can be half the cloud, and colouring every cell it touches would hide the density
        sc = np.zeros((ph, cw), dtype=int)
        np.add.at(sc, (r_[sl.astype(int)], c_[sl.astype(int)]), 1)
        for r, c in zip(*np.nonzero((sc > 0) & (sc * 2 >= counts))):
            over[(int(r), int(c))] = "slayer"
    placed = {}
    for key, _ in HL:                                # coinciding spreads share one glyph (the legend merges them);
        k = int(pos[ms[key]])                        # a different spread in an occupied cell moves to a free neighbour
        if k < 0:                                    # (zoomed past it)
            continue
        cell = (int(r_[k]), int(c_[k]))
        if k in placed.values():
            continue
        if cell in placed:
            free = [(cell[0] + dr, cell[1] + dc) for dr, dc in ((0, -1), (-1, 0), (1, 0), (0, -2), (-1, -1), (1, -1))
                    if 0 <= cell[0] + dr < ph and 0 <= cell[1] + dc < cw and (cell[0] + dr, cell[1] + dc) not in placed]
            if free:
                cell = free[0]
                nudged.add(key)
        placed[cell] = k
        over[cell] = key
    nudged.slayer_cells = sum(1 for v in over.values() if v == "slayer")
    sid = next(hitmap._SID)
    hitmap._FRAME["scatter"][sid] = ({"sub": sub, "r": r_, "c": c_, "cw": cw, "ph": ph, "rlo": rlo, "rhi": rhi, "PX": PX, "sx": sx,
                              "over": {k_: v for k_, v in over.items()}, "placed": {k_: int(sub[v]) for k_, v in placed.items()},
                              "mi": mi, "kind": kind, "src": sm.get("src"), "zoom": opts.get("zoom")})
    marked = None
    if opts.get("cell"):
        k0 = int(pos[opts["cell"][0]]) if 0 <= opts["cell"][0] < n_all else -1
        marked = (int(r_[k0]), int(c_[k0])) if k0 >= 0 else None
    cross = opts.get("cross")
    drag = opts.get("drag")
    dlo, dhi = (min(drag), max(drag)) if drag else (None, None)
    flash = opts.get("flash")
    tick_rows = {}
    for t in sorted(ticks, key=lambda v: -v):
        r = int(ymap(t)) // sy
        if 0 <= r < ph and not any(abs(r - x) < 2 for x in tick_rows):   # labels a row apart at least
            tick_rows[r] = fmt(t)
    if ruler:
        mid = min(range(ruler[0], ruler[1]), key=lambda x: (x in tick_rows, abs(x - ruler[2]), x))
        ruler = (ruler[0], ruler[1], mid, ruler[3])
    nz = counts[counts > 0]
    top = max(1, int(np.percentile(nz, 95))) if nz.size else 1
    # SP rank 1's reference rule: a faint dashed line across its row's EMPTY cells, left of its marker
    # (everything above it beats the textbook spread); never over a dot or a marker
    k1 = int(pos[ms["sp1"]])
    rule = (int(r_[k1]), int(c_[k1])) if k1 >= 0 and ph >= summary.CHART_MIN[1] - 1 else None
    # (a light dashed box line, not braille: the data are braille dots and a reference line must not
    # read as one of them)
    rule_ch, rule_c = ("-", theme.FAINT) if theme.ASCII or theme.MONO else ("┄", theme.mix(theme.BG, theme.INK, 0.3))
    ramps = (_ramp(False), _ramp(True))
    dens_ch = ".:+*#"
    grid = theme.mix(theme.BG, theme.FAINT, 0.22)                      # well below the first density step
    xticks = nice_ticks(rlo, rhi, max(2, cw // 14))
    xt_cols = [round((rhi - r) / span * (PX - 1)) // sx for r in xticks]
    rows = []
    mark_bg = theme.mix(theme.BG, theme.ACC_BRIGHT, 0.32)
    for r in range(ph):
        if ruler and ruler[0] <= r <= ruler[1]:     # the gap ruler (its label wins the middle row's tick)
            rst = "bold" if theme.MONO else f"bold {theme.ACC_BRIGHT}"
            tick = r in tick_rows and r != ruler[2]   # (a tick row in the span keeps its mark: ┫)
            t = (Text(f"{ruler[3]:>{lab_w}}", rst, no_wrap=True) if r == ruler[2] else
                 Text(f"{tick_rows.get(r, ''):>{lab_w}}", theme.FAINT, no_wrap=True)).append(
                     ("+" if tick else "|") if theme.ASCII else "┫" if tick else "┃", rst)
        else:
            t = Text(f"{tick_rows.get(r, ''):>{lab_w}}", theme.FAINT, no_wrap=True).append("┤" if r in tick_rows and not theme.ASCII else
                                                                                    ("+" if r in tick_rows else theme.VBAR), theme.FAINT)
        row = Text(no_wrap=True)
        for c in range(cw):
            k = over.get((r, c))
            cnt = counts[r, c]
            ramp = ramps[int(bool(cnt) and lowest[r, c] > y_sp1)]
            lvl = min(len(ramp) - 1, int(math.log1p(cnt - 1) / math.log1p(top - 1) * (len(ramp) - 1) + 0.5)) if cnt and top > 1 else 0
            bg = mark_bg if (r, c) == marked or (dlo is not None and dlo <= c <= dhi) else None
            if k is not None and (k != "slayer" or theme.ASCII or theme.MONO):
                g, col = style[k]
                st = None if theme.MONO else f"bold {col}"
                if flash == k or (r, c) == marked:
                    st = Style(reverse=True, bold=True) if theme.MONO else Style(color=theme.BAR_BG, bgcolor=col, bold=True)
                row.append(g, st)
            elif cnt:
                ch = dens_ch[min(len(dens_ch) - 1, lvl)] if theme.ASCII else chr(0x2800 + int(bits[r, c]))
                colr = style["slayer"][1] if k == "slayer" else ramp[lvl]
                if k == "slayer" and flash == "slayer":   # its legend entry was clicked: the slayer cells flash
                    row.append(ch, Style(reverse=True) if theme.MONO else Style(color=theme.BAR_BG, bgcolor=colr, bold=True))
                    continue
                row.append(ch, (Style(underline=True) if (r, c) == marked else None) if theme.MONO else
                           Style(color=colr, bgcolor=bg) if bg else colr)
            elif cross and not theme.MONO and (c == cross[1] or r == cross[0]):
                row.append(chr(0x2800 + (0x40 if c == cross[1] else 0x08)) if not theme.ASCII else ".", Style(color=theme.mix(theme.BG, theme.FAINT, 0.6), bgcolor=bg))
            elif rule and r == rule[0] and c < rule[1]:
                row.append(rule_ch, None if theme.MONO else Style(color=rule_c, bgcolor=bg) if bg else rule_c)
            elif not (theme.ASCII or theme.MONO) and (c in xt_cols or (r in tick_rows and c % 2 == 0)):
                # light dotted gridlines, colour only (without colour a lone dot reads as a spread):
                # one dot per row on a vertical line, every other cell on a horizontal one. A middle
                # dot, not braille: the data are braille dots, and a gridline must not be one of them
                row.append(theme.G_GRID, Style(color=grid, bgcolor=bg) if bg else grid)
            else:
                row.append(" ", Style(bgcolor=bg) if bg and not theme.MONO else None)
        row.stylize(Style(meta={"hit": ("plot", sid, r)}))
        rows.append(t.append_text(row))
    ax = [" "] * cw
    for r in xticks + [rhi if zoom else 1]:
        lab = str(int(round(r)))
        c = round((rhi - r) / span * (PX - 1)) // sx
        c0 = min(cw - len(lab), max(0, c - len(lab) // 2))
        if all(x == " " for x in ax[max(0, c0 - 1):c0 + len(lab) + 1]):
            ax[c0:c0 + len(lab)] = list(lab)
    rows.append(Text(" " * (lab_w + 1) + "".join(ax), theme.FAINT, no_wrap=True))
    return rows, nudged


def chart_legend(sm, mi, width, full=True, nudged=(), kind=None, zoom=False):
    """One line per highlight (coinciding ones merged), the slayer line and the density ramp; or,
    full=False, all of it on one line. nudged: highlights drawn one cell aside (said so). kind (the
    chart on screen): SP rank 1's line ends with how many spreads beat it on that chart's measure
    (whole moveset, also under a zoom: then 'of N')."""
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    style = _hl_style()
    tot = sm["n_scen"] * sm["n_opp"]
    groups = {}
    for key, name in HL:
        groups.setdefault(ms[key], []).append((key, name))
    lines = []
    for k, members in groups.items():
        key = members[0][0]
        g, col = style[key]
        name = " = ".join(nm for _, nm in members)
        tied = [f"+{ms[x + '_tied']} tied" for x, _ in members if ms.get(x + "_tied")]
        rk, av, wn = int(A[f'rank{mi}'][k]), float(A[f'avg{mi}'][k]), int(A[f'wins{mi}'][k])
        # narrow: the figures shorten before a note ("(+1 tied)") is dropped; then the rank-free
        # figures without it (never cut to an ellipsis beside blank cells)
        short = f"  avg {av:.1f}  won {wn}"
        for stats, with_tie in ((f"  rank {rk}  avg {av:.1f}  won {wn}/{tot}", True), (f"  rank {rk}  avg {av:.1f}  won {wn}", True),
                                (short, True), (short, False), (f"  won {wn}" if key == "most" else f"  avg {av:.1f}", False)):
            t = Text(no_wrap=True, overflow=theme.ELLIP)
            t.append(g + " ", None if theme.MONO else f"bold {col}").append(name, f"bold {theme.VALUE}")
            t.append(f"  {ms['labels'][str(k)]}", f"bold {theme.INK}")
            t.append(stats, theme.DIM)
            if tied and with_tie:
                t.append(f"  ({', '.join(tied)})", theme.FAINT)
            if key in nudged and with_tie:           # (the notes go together, the tie last)
                t.append("  (nudged 1 cell: shares a cell)", theme.FAINT)
            if cell_len(t.plain) <= width:
                break
        if kind in (1, 2) and any(x == "sp1" for x, _ in members):
            nb = spgap.beat_counts(sm, mi)
            b, n = nb[kind - 1], nb[2]
            what = "a higher average" if kind == 1 else "more matchups won"
            sp_ = f"spread{'s' if b != 1 else ''} {'have' if b != 1 else 'has'}"
            for piece in ((f"   {b} of {n} spreads have {what}" if zoom else
                           f"   {b} {sp_} {what} ({share(b, n)})") if b else "   nothing beats it",
                          f"   {b} of {n} beat it" if b else "   nothing beats it"):
                if cell_len(t.plain) + len(piece) <= width:
                    t.append(piece, f"bold {theme.VALUE}" if b else theme.FAINT)
                    break
        lines.append(hitmap.tag(t, "legend", key))
    sl = A.get(f"slayer{mi}")
    # nudged comes from scatter_rows (a Marks); without it (a legend measured before the plot is
    # drawn) the slayer mark is assumed drawn
    drawn = getattr(nudged, "slayer_cells", None)
    leg = Text(no_wrap=True, overflow=theme.ELLIP)
    if sl is not None and len(sl):
        cats = ", ".join(f"{c.replace(' Slayer', '')} {n}" for c, n in sm["slayer_cats"].items() if n)
        leg.append(("s" if theme.ASCII else "×" if theme.MONO else "⣿") + " ", None if theme.MONO else style["slayer"][1])
        leg.append(f"slayer IVs: {len(sl)} spread{'s' if len(sl) != 1 else ''}", theme.VALUE)
        notes = ["; none marked: no cell is half slayer at this size", "; none marked at this size"] if drawn == 0 else \
            ["; marks cells at least half slayer", ""]
        # whole notes only (pre-fix cut at 120 x 40: '... CMP-First 20)…'): the category counts, then the
        # longest mark note that fits; else the shorter forms
        for c, n in ((f" ({cats})" if cats else "", notes[0]), (f" ({cats})" if cats else "", notes[1]), ("", notes[1]), ("", "")):
            if cell_len(leg.plain) + len(c) + len(n) <= width:
                break
        leg.append(c, theme.FAINT).append(n, theme.FAINT)
        lines.append(hitmap.tag(leg, "legend", "slayer"))  # (click: its cells flash; double-click: the list)
        leg = Text(no_wrap=True, overflow=theme.ELLIP)
    leg.append("density ", theme.FAINT)
    if theme.ASCII:
        leg.append("few .:+*# many", theme.FAINT)
    else:
        for lab, above in (("above SP#1 ", True), ("  at or below ", False)):   # (few -> many, left to right)
            leg.append(lab, theme.FAINT)
            for c in _ramp(above):
                leg.append("⣿", None if theme.MONO else c)
        leg.append("  few -> many", theme.FAINT)
    lines.append(leg)
    if full:                                         # a narrow chart drops whole pieces ("(+2 tied)"), never "(+2 tie…"
        return [widgets.fit_spans(x, width) for x in lines]
    # one line: highlights on the same spread share one glyph (only the first is drawn), so they
    # share one entry; "~" marks a glyph drawn one cell aside; ties are counted
    one = Text(no_wrap=True, overflow=theme.ELLIP)
    short = {"sp1": "SP1", "best": "avg", "most": "won"}
    for k, members in groups.items():
        key = members[0][0]
        g, col = style[key]
        piece = Text(g, None if theme.MONO else f"bold {col}").append(" " + "=".join(short[x] for x, _ in members) + " ", theme.FAINT)
        piece.append(ms["labels"][str(k)], theme.VALUE)
        for x, _ in members:
            if ms.get(x + "_tied"):
                piece.append(f" (+{ms[x + '_tied']} tied" + (f" {short[x]})" if len(members) > 1 else ")"), theme.FAINT)
        if key in nudged:
            piece.append(" (1 cell off)", f"italic {theme.FAINT}")
        one.append_text(hitmap.tag(piece, "legend", key)).append("  ")
    if sl is not None and len(sl):
        if drawn == 0:
            one.append("no slayer cell", theme.FAINT)
        else:
            one.append_text(hitmap.tag(Text("s" if theme.ASCII else "×" if theme.MONO else "⣿", None if theme.MONO else style["slayer"][1])
                                .append(" slayer", theme.FAINT), "legend", "slayer"))
    return [one]


def share(b, n):
    """b of n as an integer percent that never reads wrong: '0%' only for none, '<1%' for a few
    (2 of 4096 printed '0%'), '>99%' short of all, '100%' for all."""
    if not n or not b:
        return "0%"
    f = b / n
    return "<1%" if f < 0.01 else "100%" if b >= n else ">99%" if f > 0.99 else f"{f:.0%}"


def chart_key(sm, mi, width, nudged=(), kind=None, zoom=False):
    """The chart's one-line key while the SP gap card (this moveset's IVs, ranks and scores) is beside
    it: each marker's glyph and name (coinciding ones merged, ties counted, one drawn a cell aside
    said so), on the wins chart how many spreads win more matchups than SP rank 1 (the card counts
    the averages), the slayer mark and the density ramp. No IVs or scores: the card has them."""
    ms = sm["movesets"][mi]
    style = _hl_style()
    names = {"sp1": "SP#1", "best": "best", "most": "most"}       # (the card's names for the same markers)
    groups = {}
    for key, _ in HL:
        groups.setdefault(ms[key], []).append(key)
    t = Text(no_wrap=True, overflow=theme.ELLIP)
    for j, (k, keys) in enumerate(groups.items()):
        g, col = style[keys[0]]
        p = Text(g + " ", None if theme.MONO else f"bold {col}").append(" = ".join(names[x] for x in keys), theme.VALUE)
        ties = [f"+{ms[x + '_tied']} tied" for x in keys if ms.get(x + "_tied")]
        if ties:
            p.append(f" ({', '.join(ties)})", theme.FAINT)
        if keys[0] in nudged:
            p.append(" 1 cell off", f"italic {theme.FAINT}")
        if kind == 2 and "sp1" in keys:
            _, b, n = spgap.beat_counts(sm, mi)
            p.append(f"  {b} of {n} win more" if b else "  nothing wins more", f"bold {theme.VALUE}" if b else theme.FAINT)
        t.append("   " if j else "").append_text(hitmap.tag(p, "legend", keys[0]))
    sl = sm["arrays"].get(f"slayer{mi}")
    drawn = getattr(nudged, "slayer_cells", None)
    if sl is not None and len(sl):
        p = hitmap.tag(Text(("s" if theme.ASCII else "×" if theme.MONO else "⣿") + " ", None if theme.MONO else style["slayer"][1])
                .append(f"slayer ({len(sl)})", theme.VALUE)
                .append(", none drawn" if drawn == 0 else "", f"italic {theme.FAINT}"), "legend", "slayer")
        if t.cell_len + 3 + p.cell_len <= width:
            t.append("   ").append_text(p)
    for lab in ((("above SP#1 ", "  at or below "), "  few -> many"), (("above ", "  at or below "), "")):
        d = Text("density  ", theme.FAINT)
        if theme.ASCII:
            d.append("few .:+*# many", theme.FAINT)
        else:
            for x, above in zip(lab[0], (True, False)):
                d.append(x, theme.FAINT)
                for c in _ramp(above):
                    d.append("⣿", None if theme.MONO else c)
            d.append(lab[1], theme.FAINT)
        if t.cell_len + 4 + d.cell_len <= width:
            t.append("    ").append_text(d)
            break
    return [widgets.fit_spans(t, width)]


def chart_subtitles(sm, mi, kind, w=None, lines=2):
    """The axis definitions: one line when it fits in w, else (lines=2) the y definition and the x
    one (with any NOTE) on two; each in the longest wording that fits, cut only as a last resort.
    The NOTE (a definition the page could not be matched on) is never the part that is dropped."""
    ms = sm["movesets"][mi]
    tot = sm["n_scen"] * sm["n_opp"]
    ns, no = sm["n_scen"], sm["n_opp"]
    if kind == 1:
        mode = summary.MODE_TEXT.get(ms["mode_avg"], ms["mode_avg"])
        ys = [f"y mean score, {ns} shields x {no} opp, {mode}, L50", f"y mean score, {ns}x{no}, {mode}, L50",
              f"y mean of {ns}x{no}, {mode.replace(' opp IVs', ' IVs')}, L50"]
    else:
        mode = summary.MODE_TEXT.get(ms["mode_wins"], ms["mode_wins"])
        ys = [f"y won (>500) of {tot}, all {ns} shields, {mode}, L50", f"y won (>500) of {tot}, {mode}, L50",
              f"y won of {tot}, {mode.replace(' opp IVs', ' IVs')}, L50"]
    xs = [f"x SP rank (1 best) {theme.ARROW}", f"x SP rank {theme.ARROW}"]
    note = ("NOTE: " + "; ".join(sm["notes"])) if sm.get("notes") else ""
    if w is None:
        return [Text("   ".join(x for x in (ys[0], xs[0], note) if x), theme.FAINT, no_wrap=True, overflow=theme.ELLIP)]
    for y_ in ys:
        for x_ in xs:
            one = "   ".join(x for x in (y_, x_, note) if x)
            if len(one) <= w:
                return [Text(one, theme.FAINT, no_wrap=True, overflow=theme.ELLIP)]
    if lines < 2:                                    # the x part goes before anything is cut; the NOTE stays first
        cands = ["   ".join(x for x in (note, ys[-1], xs[-1]) if x), "   ".join(x for x in (note, ys[-1]) if x)]
        one = next((c for c in cands if len(c) <= w), cands[-1])
        return [Text(one, theme.FAINT, no_wrap=True, overflow=theme.ELLIP)]
    y_ = next((y_ for y_ in ys if len(y_) <= w), ys[-1])
    x_ = next((x_ + ("   " + note if note else "") for x_ in xs if len(x_ + ("   " + note if note else "")) <= w),
              ((note + "   " + xs[-1]) if note else xs[-1]))
    return [Text(y_, theme.FAINT, no_wrap=True, overflow=theme.ELLIP), Text(x_, theme.FAINT, no_wrap=True, overflow=theme.ELLIP)]


def chart_subtitle(sm, mi, kind):
    return chart_subtitles(sm, mi, kind)[0]


def compact_numbers(sm, mi):
    """Below CHART_MIN: one short line per highlight ('SP1 0/14/14@33.5 r1 495.8 281w'), coinciding
    ones merged, then the slayer count; the numbers survive a 40-column slot."""
    ms = sm["movesets"][mi]
    A = sm["arrays"]
    style = _hl_style()
    short = {"sp1": "SP1", "best": "avg", "most": "won"}
    groups = {}
    for key, _ in HL:
        groups.setdefault(ms[key], []).append(key)
    out = [Text("SP rank r, avg score, matchups won w", theme.FAINT, no_wrap=True, overflow=theme.ELLIP)]
    for k, keys in groups.items():
        g, col = style[keys[0]]
        t = Text(no_wrap=True, overflow=theme.ELLIP)
        t.append(g + " ", None if theme.MONO else f"bold {col}").append("=".join(short[x] for x in keys) + " ", f"bold {theme.VALUE}")
        t.append(ms["labels"][str(k)], f"bold {theme.INK}")
        t.append(f" r{int(A[f'rank{mi}'][k])} {float(A[f'avg{mi}'][k]):.1f} {int(A[f'wins{mi}'][k])}w", theme.DIM)
        ties = [ms.get(x + "_tied", 0) for x in keys]
        if any(ties):                                # merged highlights: each one's tie, in the name's order
            t.append(f" +{ties[0]} tied" if len(ties) == 1 else " " + "/".join(f"+{n}" for n in ties) + " tied", theme.FAINT)
        out.append(t)
    sl = A.get(f"slayer{mi}")
    if sl is not None and len(sl):
        out.append(Text(f"slayer IVs: {len(sl)} spread{'s' if len(sl) != 1 else ''}", theme.FAINT, no_wrap=True, overflow=theme.ELLIP))
    return out


def chart_body(sm, mi, kind, w, h, opts=None, card=False):
    """Exactly h rows of at most w cells: subtitle, plot, legend (one line below 18 rows); below
    CHART_MIN the numbers only. opts: scatter_rows' (--watch: zoom, a marked cell, ...); a zoom
    replaces the first subtitle line with its note (a hit target: a click resets it). card: the SP
    gap card for this moveset is on screen beside the chart, so one subtitle line and the one-line
    chart_key (the card has the IVs and scores): the rows go to the plot."""
    mi %= len(sm["movesets"])
    summary.tie_safe(sm)
    if w < summary.CHART_MIN[0] or h < summary.CHART_MIN[1]:
        rows = (chart_subtitles(sm, mi, kind, w, 1) + compact_numbers(sm, mi) + [Text("")] * h)[:h]
    else:
        full = h >= 18
        # two subtitle lines only when the plot keeps its minimum height
        sub = chart_subtitles(sm, mi, kind, w, 2 if h > summary.CHART_MIN[1] and not card else 1)
        z = (opts or {}).get("zoom")
        if z:
            sub[0] = hitmap.tag(Text(f"zoom: SP ranks {int(z[0])}-{int(z[1])}", f"bold {theme.ACC_BRIGHT}").append(
                "  esc or click here resets", theme.FAINT), "zoomnote")
        rd = (opts or {}).get("readout")
        if rd is not None:                           # the pointer's readout: on the x-definition line; with one
            if z and len(sub) == 1:                  # subtitle line and a zoom, after the zoom note (never over it)
                sub[0] = sub[0].append("   ").append_text(rd)
            else:
                sub[-1] = rd
        plot_h = h - len(sub) - (1 if card else len(chart_legend(sm, mi, w, full)))
        plot, nudged = scatter_rows(sm, mi, kind, w, plot_h, opts)
        rows = sub + plot + (chart_key(sm, mi, w, nudged, kind, bool(z)) if card else
                             chart_legend(sm, mi, w, full, nudged, kind, bool(z)))
    for r in rows:
        r.truncate(w, overflow=theme.ELLIP)
    return rows


def chart_title(sm, mi, kind, width=None, bare=False):
    """The chart's first line: species, league, its type chips, the moveset with each move in its
    type's colour. Wider than `width`: without the chips (they go first, never the moves). bare:
    the moveset only (the identity card beside the chart names the species and its types)."""
    mi %= len(sm["movesets"])
    ms = sm["movesets"][mi]
    sp = ("Shadow " if sm.get("shadow") else "") + str(sm.get("species", "?"))
    n = len(sm["movesets"])
    types = pokedata.species_types(str(sm.get("species", "")))

    def build(chips):
        t = Text(no_wrap=True, overflow=theme.ELLIP)
        if bare:
            chips = False
        else:
            t.append(f"{sp} {str(sm.get('league', '')).title()}  ", f"bold {theme.INK}")
        if chips and types:                          # the species' type chips (from the gamemaster on disk)
            for ty in types:
                t.append_text(pokedata.type_chip(ty)).append(" ")
            t.append(" ")
        t.append(f"moveset {mi + 1}/{n} ", f"bold {theme.ACC_BRIGHT}")
        return t.append_text(pokedata.moves_text(ms["pretty"]))     # each move in its type's colour
    t = build(True)
    return t if width is None or cell_len(t.plain) <= width else build(False)


def chart_opts(ui, d, sm, mi, kind):
    """scatter_rows' opts for the dive's chart from the UI state (--watch), else None."""
    if ui is None or d is None:
        return None
    mi %= len(sm["movesets"])
    o = {}
    if ui.zoom and ui.zoom[:3] == (d.slug, mi, kind):
        o["zoom"] = ui.zoom[3:]
    if ui.cell and ui.cell[:3] == (d.slug, mi, kind) and ui.cell[5] and ui.cell[3] != -1:   # (-1: the slayer list,
        o["cell"] = ui.cell[5]                                                               # not one cell)
    if ui.flash and ui.flash[1] > time.time():
        o["flash"] = ui.flash[0]
    if ui.drag and ui.drag[0] == (d.slug, mi, kind):
        o["drag"] = ui.drag[1:]
    h = ui.hover
    prev = hitmap._FRAME.get("prev_scatter") or {}
    if h and h[0] == "plot" and len(h) > 3 and h[1] in prev and prev[h[1]]["src"] == sm.get("src") and \
            (prev[h[1]]["mi"], prev[h[1]]["kind"], prev[h[1]].get("zoom")) == (mi, kind, o.get("zoom")):
        # (the geometry the pointer was over is the one drawn now: not a frame of another zoom / moveset)
        o["cross"] = (h[2], h[3])
        o["readout"] = cell_readout(sm, prev[h[1]], h[2], h[3])
    return o or None


def cell_readout(sm, geo, r, c):
    """The line under a hovered / dragged-over plot cell: its SP rank span and the score span of the
    spreads in it (exact, from the summary), or the rank there when it is empty."""
    import numpy as np
    mi, kind = geo["mi"], geo["kind"]
    A = sm["arrays"]
    k = np.nonzero((geo["r"] == r) & (geo["c"] == c))[0]
    t = Text(no_wrap=True, overflow=theme.ELLIP)
    lo_px, hi_px = c * geo["sx"], c * geo["sx"] + geo["sx"] - 1
    span = max(1.0, geo["rhi"] - geo["rlo"])
    r_hi = geo["rhi"] - lo_px / max(1, geo["PX"] - 1) * span
    r_lo = geo["rhi"] - hi_px / max(1, geo["PX"] - 1) * span
    if not len(k):
        return t.append(f"pointer: SP rank ~{r_lo:.0f}-{r_hi:.0f}, no spread here", theme.FAINT)
    idx = geo["sub"][k]
    rk = A[f"rank{mi}"][idx]
    v = (A[f"avg{mi}"] if kind == 1 else A[f"wins{mi}"])[idx]
    fmt = (lambda x: f"{x:.1f}") if kind == 1 else (lambda x: f"{int(x)}")
    t.append(f"pointer: {len(idx)} spread{'s' if len(idx) != 1 else ''}", f"bold {theme.VALUE}")
    t.append(f", SP rank {int(rk.min())}-{int(rk.max())}" if len(idx) > 1 else f", SP rank {int(rk[0])}", theme.DIM)
    t.append(f", {summary.CHART_NAMES[kind]} {fmt(v.min())}-{fmt(v.max())}" if len(idx) > 1 else f", {summary.CHART_NAMES[kind]} {fmt(v[0])}", theme.DIM)
    return t.append("   click: list them", theme.FAINT)


def key_hint(*pairs):
    """Key hints for the right end of a panel's top border: (key, what) pairs as keycaps, each a
    click target that acts as the key does (the footer's grammar)."""
    t = Text()
    for i in range(0, len(pairs), 2):
        k, what = pairs[i], pairs[i + 1]
        t.append("   " if i else "").append_text(hitmap.tag(widgets.keycap(k, solid=False), "key", k)).append(f" {what}", theme.FAINT)
    return t


def chart_keys(kind):
    """The chart's key hints, as keycaps for the right end of its top border."""
    return key_hint("c", "wins" if kind == 1 else "avg", "m", "moveset")


def keyed_panel(title, body, width, keys, note="", **kw):
    """panel() with `keys` (keycaps) at the right end of the top border when they fit (border_title)."""
    return Panel(body, title=widgets.border_title(title, width, keys, note), title_align="left", box=theme.BOX,
                 border_style=theme.BORDER, padding=(0, 1), **kw)


def chart_skeleton(w, h, msg, hint="", pulse=True):
    """h rows of w cells: an empty plot frame (the y axis rule, the dotted grid in its usual faint
    colour, the x axis's fixed labels: 'SP rank', 1 at the right) with the message centred in it,
    pulsing (breathe) while it loads. Plain Texts: no hit targets."""
    lab_w = 4
    cw = w - lab_w - 1
    ph = h - 2
    grid = theme.mix(theme.BG, theme.FAINT, 0.22)
    xt = {round(cw * k / 4) for k in range(1, 4)}            # three vertical grid lines
    yt = {r for r in range(ph) if r % 5 == 2}                # a horizontal one every 5 rows
    dots = not (theme.ASCII or theme.MONO)                               # (the grid is colour only, as in scatter_rows)
    rows = [Text(" " * (lab_w + 1) + f"x SP rank (1 best) {theme.ARROW}", theme.FAINT)]
    # (word-wrapped to the frame: never cut mid-word; the message's lines bold)
    lines = [(x, True) for x in textwrap.wrap(msg, max(8, cw - 2))] + \
        [(x, False) for x in (textwrap.wrap(hint, max(8, cw - 2)) if hint else [])]
    mid = ph // 2 - len(lines) // 2
    col = theme.mix(theme.FAINT, theme.ACC_BRIGHT, 0.25 + 0.5 * theme.breathe()) if pulse and not theme.MONO else theme.FAINT
    for r in range(ph):
        t = Text(" " * lab_w + theme.VBAR, theme.FAINT, no_wrap=True)              # (no tick marks: no scale yet)
        row = Text(no_wrap=True)
        for c in range(cw):
            if dots and (c in xt or (r in yt and c % 2 == 0)):
                row.append(theme.G_GRID, grid)             # (a middle dot, as the plot's grid: never braille, the data's glyph)
            else:
                row.append(" ")
        k = r - mid
        if 0 <= k < len(lines):
            m = lines[k][0][:cw - 2]
            a = (cw - len(m)) // 2
            row = row[:a] + Text(m, f"bold {col}" if lines[k][1] else theme.FAINT) + row[a + len(m):]
        rows.append(t.append_text(row))
    ax = Text(" " * (lab_w + 1), theme.FAINT, no_wrap=True)
    lab = "SP rank"
    ax.append(lab + " " * max(1, cw - len(lab) - 1) + "1", theme.FAINT)
    rows.append(ax)
    return rows[:h]


def chart_width(W):
    """The chart's width in the selected-dive block: ~60 % of the screen (at least a plot's,
    CHART_MIN + its border), leaving >= 40 columns for the details beside it; else all of it."""
    cw = max(summary.CHART_MIN[0] + 4, min(W - 40, round(W * 0.6)))
    return W if W - cw < 40 else cw
