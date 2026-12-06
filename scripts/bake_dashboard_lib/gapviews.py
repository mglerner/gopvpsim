"""The SP gap on screen: the details card, the gap board, table cells and tints."""
import math

from rich.cells import cell_len
from rich.console import Group
from rich.panel import Panel
from rich.style import Style
from rich.text import Text

from . import textfmt, theme, hitmap, widgets, uistate, summary, spgap, ordering, plots, ledstrip


def sort_header(name, key, order, rev, hover=None):
    """A table header as a hit target ('sort', key): the sorted column gets an arrow (down: the
    column's default direction, up: reversed); the hovered header lights up."""
    if key is None:
        return Text(name)
    arrow = ""
    if key == order:
        arrow = ("^" if rev else "v") if theme.ASCII else ("▴" if rev else "▾")
    st = f"bold {theme.ACCENT}" if key == order else f"bold {theme.FAINT}"
    if hover == ("sort", key) and not theme.MONO:
        st = f"bold {theme.INK} on {theme.HEAD_BG}"
    return Text(name + arrow, hitmap.hot(st, "sort", key))


def gap_rows(s, d, width, ivs=True):
    """The details column's SP-gap rows of a finished dive (primary moveset, said so). ivs=False:
    without the best-avg / SP#1 IVs rows (the chart's legend beside them already has both)."""
    if d is None or d.state != "done":
        return []
    g = spgap.dive_gap(s, d)
    # one heading grammar (a section rule) with the card and the other sections; pre-fix a bold
    # ACCENT sentence 'SP gap, moveset 1 (primary)   SP = stat product' while a summary was missing
    head = widgets.section_rule_fit("SP gap", width, f"moveset 1 (primary) {theme.DOT} SP = stat product", "moveset 1 (primary)")
    if g is None:
        return [head, Text(f"avg {spgap.NO_GAP}  won {spgap.NO_GAP}  (summary not built yet)", theme.FAINT)]
    r = g["rows"]
    nb = g.get("n_beat_avg")
    nw = g.get("n_beat_wins")

    def fit(*forms):                                 # the first form that fits; a narrow column (120 x 40)
        return next((t for t in forms if t.cell_len <= width), forms[-1])   # shortens, the counts never cut

    def gap_line(kind, label, mid, beat, beat_st):
        lead = ((f"{label} ", theme.DIM), (f"{spgap.fmt_gap(g, kind):<5}", f"bold {theme.ACC_BRIGHT}"))
        return [Text.assemble(*lead, *(((m, theme.DIM),) if m else ()), (b if nb is not None else "", beat_st))
                for m, b in zip(mid, beat)]

    out = [head,
           fit(*gap_line("avg", "avg", (f" best {r['best'][2]:.1f}, SP#1 {r['sp1'][2]:.1f}",
                                        f" {r['best'][2]:.1f} vs SP#1 {r['sp1'][2]:.1f}", ""),
                         (f"   {nb} of {g['n_spreads']} beat SP#1", f"  {nb}/{g['n_spreads']} beat",
                          f" {nb}/{g['n_spreads']} beat SP#1"), theme.VALUE if nb else theme.FAINT)),
           fit(*gap_line("wins", "won", (f" most {r['most'][3]}, SP#1 {r['sp1'][3]} of {g['n_cells']}",
                                         f" {r['most'][3]} vs SP#1 {r['sp1'][3]}/{g['n_cells']}", ""),
                         (f"   {nw} beat SP#1", f"  {nw} beat", f" {nw} beat SP#1"), theme.VALUE if nw else theme.FAINT)),
           top_row(g), fit_row(g, width)]
    if ivs:
        out += [Text.assemble(("best avg IVs ", theme.DIM), (r["best"][0], theme.VALUE), (f", SP rank {r['best'][1]}", theme.DIM)),
                Text.assemble(("SP#1 IVs ", theme.DIM), (r["sp1"][0], theme.VALUE))]
    for x in out:
        x.no_wrap, x.overflow = True, theme.ELLIP
    return out


CARD_MIN = (60, 30)              # the SP gap card needs this width x the details' rows; else gap_rows' text lines
CARD_BAR = 24                    # the gap card's meter cells


def card_meter(label, frac, text, notes=(), width=999):
    """One meter row of the gap card: label, a CARD_BAR-cell gradient on TROUGH (an empty track when
    frac is None: no figure), the figure, then the longest of `notes` (FAINT) that fits in width
    (none when none does: a note is never cut)."""
    t = Text(no_wrap=True, overflow=theme.ELLIP)
    t.append(f"{label:<12}", theme.FAINT)
    if frac is None:
        t.append(" " * CARD_BAR, None if theme.MONO else Style(bgcolor=theme.TROUGH))
    else:
        t.append_text(widgets.gradient(frac, CARD_BAR, theme.ACC_DARK, theme.ACC_BRIGHT))
    t.append("  ").append(text, theme.VALUE if frac is not None else theme.FAINT)
    for note in ((notes,) if isinstance(notes, str) else notes):
        if note and t.cell_len + 2 + cell_len(note) <= width:
            t.append(f"  {note}", theme.FAINT)
            break
    return t


def gap_card(s, d, width, room):
    """The details column's SP gap card (primary moveset): a section rule, the avg gap as the one
    hero number (big digits, ACC_BRIGHT; plain INK when it is +0.0) with the wins gap beside it,
    the three highlights' IVs with the chart's marker glyphs and colours (so the card is the chart's
    key), then three meters: how many spreads beat SP rank 1, how many of the TOP_N best averages
    SP's top TOP_N holds, SP fit. None when the column is narrower or shorter than CARD_MIN (the
    caller keeps gap_rows' text lines) or the dive has no summary yet."""
    if d is None or d.state != "done" or width < CARD_MIN[0] or room < CARD_MIN[1]:
        return None
    g = spgap.dive_gap(s, d)
    if g is None:
        return None
    r = g["rows"]
    gap = g["avg_gap"]
    num = f"+{gap:.1f}"
    hero_st = ("bold" if theme.MONO else f"bold {theme.ACC_BRIGHT}") if gap > 0 else (None if theme.MONO else theme.INK)
    big = [Text(f"{num}", hero_st), Text(""), Text("")] if theme.ASCII else [Text(x, hero_st) for x in widgets.big_text(num)]
    hw = max(x.cell_len for x in big)
    side = [Text.assemble(("pts avg", theme.DIM)), Text.assemble((spgap.fmt_gap(g, "wins"), theme.VALUE), (" won", theme.DIM)), Text("")]
    sw = max(x.cell_len for x in side) + 3
    style = plots._hl_style()
    out = [widgets.section_rule("SP gap", width, "moveset 1 (primary)")]
    for i, (key, name) in enumerate((("best", "best"), ("sp1", "SP#1"), ("most", "most"))):
        glyph, col = style[key]
        ivs, rank, avg, won = r[key]
        iv, _, lvl = ivs.partition("@")
        t = Text(no_wrap=True, overflow=theme.ELLIP)
        t.append(" ").append_text(big[i]).append(" " * (hw - big[i].cell_len + 2))
        t.append_text(side[i]).append(" " * (sw - side[i].cell_len))
        t.append(f"{glyph} ", None if theme.MONO else col).append(f"{name:<6}", theme.DIM)    # (the chart's marker colours: no bold)
        t.append(f"{iv:<9}", theme.VALUE).append(f"{'@' + lvl if lvl else '':<7}", theme.DIM)
        t.append(f"SP#{rank:<6}", theme.DIM)
        t.append(f"{won} won" if key == "most" else f"{avg:.1f}", theme.VALUE)
        out.append(widgets.fit_spans(t, width))
    nb, n = g.get("n_beat_avg"), g.get("n_spreads")
    if nb is not None and n:
        out.append(card_meter("beat SP#1", nb / n, f"{nb} of {n} ({plots.share(nb, n)})", ("higher average",), width))
    if g.get("top_n") is None:
        out.append(card_meter(f"SP top {spgap.TOP_N}", None, spgap.NO_GAP, (f"(under {2 * spgap.TOP_N} spreads)",), width))
    else:
        h, tn = g["top_hit"], g["top_n"]
        out.append(card_meter(f"SP top {tn}", h / tn, f"{h} of the {tn} best averages", (), width))
    f = g.get("fit")
    if f is None:
        why = f"under {spgap.FIT_MIN_N} spreads" if (g.get("n_spreads") or 0) < spgap.FIT_MIN_N else "no spread differs"
        out.append(card_meter("SP fit", None, spgap.NO_GAP, (f"({why})",), width))
    else:                                            # (a negative fit: an empty bar, the number says it)
        out.append(card_meter("SP fit", max(0.0, f), f"{f:.2f}", ("1.00 = SP order is score order", "1.00 = SP order"),
                              width))
    for x in out:
        x.no_wrap, x.overflow = True, theme.ELLIP
    return [widgets.fit_spans(x, width) for x in out]


def top_row(g):
    """The details' SP top-100 row: how many of the TOP_N best averages SP's top TOP_N holds (bold
    under half, faint at 90 % or more); NO_GAP with fewer than 2 x TOP_N spreads."""
    if g.get("top_n") is None:
        return Text.assemble((f"SP top {spgap.TOP_N} ", theme.DIM), (spgap.NO_GAP, theme.FAINT), (f"  (under {2 * spgap.TOP_N} spreads)", theme.FAINT))
    h, n = g["top_hit"], g["top_n"]
    st = f"bold {theme.ACC_BRIGHT}" if h < n / 2 else theme.FAINT if h >= 0.9 * n else theme.VALUE
    return Text.assemble((f"SP top {n} holds ", theme.DIM), (f"{h}", st), (f" of the {n} best averages", theme.DIM))


def fit_row(g, width=99):
    """The details' SP fit row: bold under 0.6, faint at 0.95 or more (as top_row); NO_GAP under
    FIT_MIN_N spreads."""
    f = g.get("fit")
    if f is None:
        why = f"under {spgap.FIT_MIN_N} spreads" if (g.get("n_spreads") or 0) < spgap.FIT_MIN_N else "no spread differs"
        return Text.assemble(("SP fit ", theme.DIM), (spgap.NO_GAP, theme.FAINT), (f"  ({why})", theme.FAINT))
    st = f"bold {theme.ACC_BRIGHT}" if f < 0.6 else theme.FAINT if f >= 0.95 else theme.VALUE
    note = "  (rank corr.; 1.00 = SP order is the score order)" if width >= 62 else "  (rank corr.; 1 = SP order)"
    return Text.assemble(("SP fit ", theme.DIM), (f"{f:.2f}", st), (note, theme.FAINT))


def gap_scale(s, kind):
    """(median, 90th percentile, max) of the summarised dives' `kind` gaps ('avg' / 'wins'; 'rank':
    the SP rank of the best-average spread), for gap_tint; None when no dive has a summary."""
    key = {"avg": "avg_gap", "wins": "wins_gap"}.get(kind)
    if kind == "fit":                                # 1 - fit (gap_val), dives under FIT_MIN_N spreads left out
        vals = sorted(v for d in s["dives"] if (v := spgap.gap_val(spgap.dive_gap(s, d), "fit")) is not None)
    else:
        vals = sorted(v for d in s["dives"] if (g := spgap.dive_gap(s, d)) and (v := g[key] if key else spgap.best_row(g)[1]) is not None)
    if not vals:
        return None
    return vals[len(vals) // 2], vals[min(len(vals) - 1, int(len(vals) * 0.9))], vals[-1]


def gap_tint(v, scale, floor=0):
    """The style of one gap cell, so outliers pop in a column of equal-weight numbers: at or below
    `floor` (no gap; SP#: rank <= 100) FAINT, up to the bake's median VALUE, above it a ramp to bold
    ACC_BRIGHT, the top decile bold on a HEAD_BG chip. The number itself still carries the value
    (no colour: plain)."""
    if v is None or scale is None or v <= floor:
        return theme.FAINT
    med, p90, top = scale
    med = max(med, floor)
    if v <= med or top <= med:
        return theme.VALUE
    if v >= p90 and p90 > med:
        return f"bold {theme.ACC_BRIGHT} on {theme.HEAD_BG}"
    return f"bold {theme.mix(theme.VALUE, theme.ACC_BRIGHT, (v - med) / (top - med))}"


BOARD_MIN_W = 170                # the SP gap board (bottom row, third column) only on a screen this wide


def n_summarised(s):
    """The finished dives with a chart summary (the SP gap board's rows)."""
    return sum(1 for d in s["dives"] if d.state == "done" and spgap.dive_gap(s, d) is not None)


def board_order(s, kind):
    """The finished dives with a chart summary, largest `kind` gap ('avg' / 'wins') first (the dive
    table's sort_dives order): the SP gap board's rows and the [ / ] keys' order. Reads this tick's
    stat results (the event path does no fresh file work once a frame has drawn)."""
    on = summary._STAT["on"]
    summary._STAT["on"] = True
    try:
        return [d for d in ordering.sort_dives(s, kind) if spgap.dive_gap(s, d) is not None]
    finally:
        summary._STAT["on"] = on


def board_kind(strip):
    """The board's order follows the strip's mode: wins gap / best spread's SP rank / SP top-100
    misses / SP fit when v shows them, else avg gap."""
    return strip if strip in ("wins", "rank", "miss", "fit") else "avg"


def board_pick(n_rows, k, n_all):
    """The board's row indices (None: a rule) for n_rows rows of n_all, the selection at rank index k
    (or None). Inside the first screenful: the top n_rows. Below it, with 8 rows or more: the top 3
    as anchors, a rule, then a window centred on the selection (clamped at the list's end), so the
    rows either side of it show; fewer rows: the top, a rule and the selection's own row."""
    n = max(1, n_rows)
    pick = list(range(min(n, n_all)))
    if k is None or k < n or n < 3:
        return pick
    if n < 8:
        return pick[:n - 2] + [None, k]
    w = n - 4                                        # 3 anchors + the rule
    lo = max(3, min(k - w // 2, n_all - w))
    return [0, 1, 2, None] + list(range(lo, min(n_all, lo + w)))


BOARD_LAB = {"avg": "avg+", "wins": "won+", "rank": "SP#", "miss": "miss", "fit": "fit"}
BOARD_BY = {"avg": "avg gap", "wins": "wins gap", "rank": "best spread's SP rank", "miss": spgap.STRIP_NAMES["miss"],
            "fit": "SP fit (lowest first)"}


def gap_board(s, width, n_rows, sel, strip="time"):
    """The SP gap board: one row per summarised dive, largest gap first: rank, an 8-cell bar in the
    dive's league hue scaled to the top value (log-scaled for the SP rank: rank 1 empty), the
    order's figure in bold, the other figures (avg+ / won+ / SP#) dim, the best spread's IVs, the
    short slug in the league tint; columns drop (IVs, then the extra figures) to fit. n_rows: the
    body's rows (a column-label row, then the dives). The dive the details column shows is drawn as
    the ribbon's chip and, when it ranks below the fold, the window follows it (board_pick). v picks
    the order. 'rank': a best spread under RANK_NOISE pts above SP rank 1 sorts after the rest and is
    drawn FAINT (noise, never hidden; the bottom border says so). Rows are ('board', slug) hit
    targets: click selects, double-click focuses, the wheel steps in this order. Moveset 1
    (primary) only; the bottom border says how many finished dives are summarised, so the board
    never implies completeness; the step keys sit in the top border."""
    kind = board_kind(strip)
    order = board_order(s, kind)
    n_done = sum(1 for d in s["dives"] if d.state == "done")
    shown = getattr(uistate.block_pick(s, sel), "slug", None)
    inner = width - 4
    title = f"SP gap board  by {BOARD_BY[kind]}" + ("  moveset 1" if width >= 50 and kind != "fit" else "")
    count = f"{len(order)} of {n_done} summarised"
    keys = Text(" ").join([widgets.keycap("[ ]", solid=False), Text("step", theme.FAINT)])
    if not order:
        body = Text("no chart summaries yet" if n_done else "no finished dive yet", theme.FAINT)
        return Panel(body, title=widgets.border_title(title, width), title_align="left", box=theme.BOX, border_style=theme.BORDER,
                     padding=(0, 1), subtitle=widgets.border_note([count], width), subtitle_align="left")
    figs = [kind] + [k for k in ("avg", "wins", "rank") if k != kind]
    k = next((i for i, d in enumerate(order) if d.slug == shown), None)
    head = n_rows >= 3 or n_rows > len(order)        # a column-label row (from the rows: the board keeps its height)
    pick = board_pick(n_rows - head, k, len(order))
    gaps = {i: spgap.dive_gap(s, order[i]) for i in pick if i is not None}
    log = kind == "rank"

    def scaled(v):
        return math.log(v) if log and v and v > 0 else (v or 0.0)
    top = max(0.0, scaled(max((spgap.gap_val(g, kind) or 0 for g in gaps.values()), default=0)) if log else
              spgap.gap_val(spgap.dive_gap(s, order[0]), kind) or 0.0)
    if log:                                          # (the deepest rank anywhere on the board, not just the shown rows)
        top = max(0.0, scaled(max((spgap.gap_val(spgap.dive_gap(s, d), kind) or 1) for d in order)))
    rw = max(2, len(str(max(gaps) + 1)))
    fw = {f: max([len(spgap.fmt_gap(g, f)) for g in gaps.values()] + [len(BOARD_LAB[f])]) for f in figs}
    iw = max([len(spgap.best_row(g)[0] or spgap.NO_GAP) for g in gaps.values()] + [len("best IVs")])
    star = any(spgap.alt_of(g, kind) for g in gaps.values())   # a star column only while a shown row has one
    names = [min(12, len(ledstrip.rib_name(order[i]))) for i in gaps]       # (the league word goes first: the bar's hue says it)
    # the richest layout whose every row keeps 12 cells of its name (a figure is on every row or none)
    for n_f, ivs in ((3, True), (3, False), (2, False), (1, False)):
        lead = rw + 1 + 8 + 1 + sum(fw[f] + 2 for f in figs[:n_f]) - 2 + star + (iw + 2 if ivs else 0) + 2
        if all(lead + n <= inner for n in names) or n_f == 1:
            break
    use = figs[:n_f]
    rows = []
    if head:
        h = Text(f"{'#':>{rw}} {'':8} ", theme.FAINT, no_wrap=True, overflow=theme.ELLIP)
        for j, f in enumerate(use):
            h.append(("  " if j else "") + f"{BOARD_LAB[f]:>{fw[f]}}" + (" " if j == 0 and star else ""))
        h.append(f"  {'best IVs':<{iw}}" if ivs else "").append("  dive")
        rows.append(h)
    noisy_shown = False
    for i in pick:
        if i is None:
            rows.append(Text(("-" if theme.ASCII else "┄") * inner, theme.FAINT, no_wrap=True))
            continue
        d = order[i]
        g = gaps[i]
        v = spgap.gap_val(g, kind)
        me = d.slug == shown
        quiet = log and spgap.rank_noisy(g)
        noisy_shown |= quiet
        t = Text(no_wrap=True, overflow=theme.ELLIP)
        t.append(f"{i + 1:>{rw}} ", theme.FAINT)
        bar = gap_bar(scaled(v), top, 8, d.league)
        if quiet and not theme.MONO:
            bar.stylize(theme.FAINT)
        t.append_text(bar).append(" ")
        a0 = None
        for j, f in enumerate(use):
            if j:
                t.append("  ")
            if j == 0:
                t.append(f"{spgap.fmt_gap(g, f):>{fw[f]}}", "bold" if theme.MONO and not quiet else
                         theme.FAINT if quiet or not v or (log and v == 1) else f"bold {theme.VALUE}")
                if star:
                    a0 = len(t.plain)
                    t.append_text(spgap.alt_mark(g, kind, d.slug, "board") if spgap.alt_of(g, kind) else Text(" "))
            else:
                t.append(f"{spgap.fmt_gap(g, f):>{fw[f]}}", theme.FAINT if quiet else theme.DIM)
        if ivs:
            t.append(f"  {spgap.best_row(g)[0] or spgap.NO_GAP:<{iw}}", theme.FAINT if quiet else theme.DIM)
        t.append("  ")
        # one name form on every row: the ribbon's (no league word: the bar's hue and the name's tint
        # say it); too long: cut at a hyphen, never mid-word, never with an ellipsis
        name = textfmt.cut_at_hyphen(ledstrip.rib_name(d), inner - cell_len(t.plain))
        t.append(name, "bold" if theme.MONO else theme.FAINT if quiet else theme.league_text(d.league))
        st = (Style(reverse=True) if theme.MONO else Style.parse(f"bold {theme.BAR_BG} on {theme.ACC_BRIGHT}")) if me else None
        if st is not None:
            t.stylize(st)
            t.append(" " * max(0, inner - cell_len(t.plain)), st)
        hitmap.tag(t, "board", d.slug)
        if a0 is not None and spgap.alt_of(g, kind):       # the star keeps its own target over the row's
            t.stylize(Style(meta={"hit": ("alt", d.slug, spgap.alt_of(g, kind)[0], "board")}), a0, a0 + 1)
        rows.append(t)
    old_iv = ivs and any(spgap.best_row(g)[0] == "?" for g in gaps.values())   # (tie_safe on a summary without the IVs)
    sub = widgets.border_note([count, "* a later moveset gaps more" if star else "",
                       f"dim: gap under {spgap.RANK_NOISE:.1f} pt" if noisy_shown else "",
                       "? IVs: older summary" if old_iv else ""], width)
    return Panel(Group(*rows), title=widgets.border_title(title, width, keys), title_align="left", box=theme.BOX,
                 border_style=theme.BORDER, padding=(0, 1), subtitle=sub, subtitle_align="left")


def gap_bar(v, top, width, league=None):
    """A `width`-cell bar of v / top in the league's hue, ending on an eighth of a cell ('#' in
    --ascii); empty when top is 0."""
    frac = max(0.0, min(1.0, v / top)) if top else 0.0
    n = frac * width
    full = int(n + 1e-9)
    part = "" if theme.ASCII or full >= width else theme.PARTIAL[int((n - full) * 8) - 1] if int((n - full) * 8) else ""
    col = None if theme.MONO else theme.LEAGUE_HUE.get(league, theme.ACCENT)
    return Text(theme.FULL * full + part + " " * (width - full - len(part)), col, no_wrap=True)
