"""The dive table (d)."""
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import textfmt, logparse, theme, hitmap, widgets, snapshot, spgap, ordering, gapviews


def table_cols(dives):
    """The dive table's columns (name, width, justify), all of them (dive_table drops from the right)."""
    slug_w = min(32, max(len(textfmt.short_slug(d.slug)) for d in dives))
    return [("#", 5, "right"), ("lg", 2, "left"), ("dive", slug_w, "left"), ("state", 6, "left"), ("time", 7, "right"),
            ("avg+", 6, "right"), ("won+", 4, "right"), ("last", 7, "right"), ("x", 5, "right"), ("sets", 4, "right"),
            ("pages", 5, "right"), ("MB", 5, "right"), ("peak/s", 6, "right")]


def table_width(s):
    """The dive table's full width (every column, its border): wider screens put the throughput
    beside it rather than blank columns."""
    cols = table_cols(s["dives"]) if s["dives"] else []
    return sum(c[1] for c in cols) + len(cols) - 1 + 4


_TABLE_WIN = {}                  # (table, order, reversed, rows, dives) -> the window's first row last drawn


def table_start(key, anchor, n_rows, n):
    """A table window's first row: where it was while the anchor (the selection) is still inside
    it, so a clicked row stays under the pointer (a second click on the same cell is the same dive);
    a step past an edge scrolls by that step, a jump re-centres. A first draw centres."""
    hi = max(0, n - n_rows)
    prev = _TABLE_WIN.get(key)
    if prev is None or prev > hi:
        start = anchor - n_rows // 2
    elif prev <= anchor < prev + n_rows:
        start = prev
    elif prev - n_rows // 2 <= anchor < prev:
        start = anchor
    elif prev + n_rows <= anchor < prev + n_rows + n_rows // 2:
        start = anchor - n_rows + 1
    else:
        start = anchor - n_rows // 2
    start = max(0, min(start, hi))
    if len(_TABLE_WIN) > 32:
        _TABLE_WIN.clear()
    _TABLE_WIN[key] = start
    return start


def dive_table(s, width, n_rows, sel, order="bake", marks=frozenset(), rev=False, hover=None):
    """One row per dive in table order (s: bake order, duration, avg gap, wins gap; a click on a
    header: that column, again: reversed; a window holding the selection, else the live dive, that
    stays put while it does: table_start),
    the selected row highlighted, marked dives with G_MARK. avg+ / won+ are the stat-product gaps
    ('-' until the summary is built). Columns drop from the right when narrow. Headers are hit
    targets ('sort', key), rows ('row', slug)."""
    dives = ordering.sort_dives(s, order, rev)
    t_ = s["thr"]
    if not dives:
        return widgets.panel("dive table", Text("no dives listed yet", theme.FAINT))
    anchor = next((i for i, d in enumerate(dives) if d.slug == sel), None)
    if anchor is None:
        anchor = next((i for i, d in enumerate(dives) if d.state == "running"), None)
    if anchor is None:
        anchor = max((i for i, d in enumerate(dives) if d.state != "waiting"), default=0)
    n_rows = max(1, min(n_rows, len(dives)))
    start = table_start(("dive", order, rev, n_rows, len(dives)), anchor, n_rows, len(dives))
    shown = dives[start:start + n_rows]
    cols = table_cols(dives)
    by_rank = order == "rank"                        # sorted by the best spread's SP rank: its column in won+'s place
    if by_rank:
        cols[6] = ("SP#", 4, "right")
    # the sorted column's header carries an arrow: its column one cell wider when the name fills it
    # (pre-fix 'l…', 'page…', 'won…': the arrow pushed the name into an ellipsis)
    cols = [(n, max(w, len(n) + 1) if ordering.SORT_COLS.get(n) == order else w, j) for n, w, j in cols]

    def over():
        return sum(c[1] for c in cols) + len(cols) - 1 - (width - 4)
    while len(cols) > 9 and over() > 0:                               # the extras go first,
        cols.pop()
    if over() > 0:                                                    # then long names are cut to 20,
        w0 = cols[2][1]
        cols[2] = ("dive", max(min(20, w0), w0 - over()), "left")
    while len(cols) > 7 and over() > 0:                               # then "x" and "last" go
        cols.pop()
    while len(cols) > 5 and over() > 0:                               # then the gaps
        cols.pop()
    if over() > 0:                                                    # very narrow: shrink the slug
        cols[2] = ("dive", max(8, cols[2][1] - over()), "left")
    tb = Table(box=None, padding=(0, 1, 0, 0), show_edge=False, pad_edge=False, header_style=f"bold {theme.FAINT}")
    for name, w, just in cols:
        tb.add_column(gapviews.sort_header(name, ordering.SORT_COLS.get(name), order, rev, hover), width=w, justify=just, no_wrap=True,
                      overflow=theme.ELLIP)
    nxt = next((d for d in dives if d.state == "waiting"), None) if s["chain"]["result"] in ("running", "stalled") else None
    sc_a, sc_w, sc_r = gapviews.gap_scale(s, "avg"), gapviews.gap_scale(s, "wins"), gapviews.gap_scale(s, "rank")
    for d in shown:
        pm = t_.get("pred", {}).get(d.slug, (None, None))[0]
        h = s["history"].get("slugs", {}).get(d.slug)
        if d.state == "done":
            stt, sc = (theme.G_WARN + " warn", theme.WARN) if snapshot.real_warnings(d) else (theme.G_OK + " done", theme.OK)
            tm = Text(textfmt.fmt_min(d.minutes), theme.VALUE)
        elif d.state == "failed":
            stt, sc, tm = theme.G_BAD + " FAIL", f"bold {theme.RED}", Text("-", theme.FAINT)
        elif d.state == "running":
            stt, sc = theme.LIVE_G + " live", f"bold {theme.RUN_BRIGHT}"
            tm = Text(textfmt.fmt_dur((s["now"] - d.start).total_seconds()) if d.start else "", theme.RUN_BRIGHT)
        else:
            stt, sc = (theme.G_NEXT + " next", theme.NEXT_C) if d is nxt else (theme.SOCKET + " wait", theme.FAINT)
            tm = Text(f"~{textfmt.fmt_min(pm)}" if pm is not None else "?", theme.FAINT)
        sp = snapshot.speedup(d, s)
        # a last cold run that slept has an inflated time: marked whatever this dive's state
        last = (Text(theme.G_WARN + textfmt.fmt_min(h[0]), theme.WARN) if h and h[2] else
                Text(textfmt.fmt_min(h[0]) if h else "-", theme.DIM if h else theme.FAINT))
        xf = Text(textfmt.x_faster(sp[3]) if sp else "", theme.OK if sp and sp[3] <= 1 else theme.WARN) if sp else Text("")
        if sp and sp[3] > 1:
            xf = Text(f"/{sp[3]:.1f}", theme.WARN)                         # slower: "/1.3" keeps the column narrow
        if sp and (sp[2] or d.slept):
            xf = Text("slept", theme.WARN)                                 # one side includes a sleep: no ratio
        mb = sum(p[1] for p in d.pages)
        g = spgap.dive_gap(s, d)
        tag = (theme.G_SEL if d.slug == sel else "") + (theme.G_MARK if d.slug in marks else "")
        vals = [Text(tag + str(d.idx), f"bold {theme.ACC_BRIGHT}" if d.slug == sel or d.slug in marks else theme.FAINT),
                Text(d.league[:1], f"bold {theme.INK if d.slug == sel else theme.league_text(d.league)}"),   # (INK: the teal row)
                Text(textfmt.short_slug(d.slug), f"bold {theme.INK}" if d.state == "running" else theme.VALUE if d.state != "waiting" else theme.DIM),
                Text(stt, sc), tm,
                Text(spgap.fmt_gap(g, "avg"), gapviews.gap_tint(g and g["avg_gap"], sc_a)).append_text(spgap.alt_mark(g, "avg", d.slug, "row")),
                (Text(spgap.fmt_gap(g, "rank"), theme.FAINT if g is None or spgap.rank_noisy(g) else gapviews.gap_tint(spgap.gap_val(g, "rank"), sc_r, floor=100))
                 if by_rank else
                 Text(spgap.fmt_gap(g, "wins"), gapviews.gap_tint(g and g["wins_gap"], sc_w)).append_text(spgap.alt_mark(g, "wins", d.slug, "row"))),
                last, xf,
                Text(str(d.phase2[1]) if d.phase2 else "", theme.DIM), Text(str(len(d.pages)) if d.pages else "", theme.DIM),
                Text(f"{mb:.0f}" if mb else "", theme.DIM), Text(textfmt.fmt_rate(max(d.rates)) if d.rates else "", theme.DIM)]
        style = None
        if d.slug == sel:
            style = Style(reverse=True) if theme.MONO else Style(bgcolor=theme.SEL_ROW_BG)
        elif hover == ("row", d.slug) and not theme.MONO:
            style = Style(bgcolor=theme.BAND)
        tb.add_row(*vals[:len(cols)], style=hitmap.hot(style, "row", d.slug))
    note = f"{start + 1}-{start + len(shown)} of {len(dives)}" + (" (s: order)" if order != "bake" else "")
    names = {c[0] for c in cols}
    if "avg+" in names and any(spgap.alt_of(spgap.dive_gap(s, d), k) for d in shown for k in ("avg", "wins")):
        k = "   * = a later moveset gaps more"
        if len(" dive table ") + len(note + k) + 2 + 4 <= width:
            note += k
    if "x" in names or "last" in names:              # the longest key that fits beside the title, with the date of
        hs = (s["history"].get("slugs") or {})       # the cold bake(s) the 'last' column's times come from
        days = sorted({logparse.stamp_label(hs[d.slug][1]) for d in dives if hs.get(d.slug) and hs[d.slug][0]})
        when = days[0] if len(days) == 1 else f"{days[0]} to {days[-1]}" if days else "none in the history"
        for k in (f"   last = last cold bake ({when}), x = times faster (/ = slower)",
                  f"   last: cold bake {when}, x: vs it (/ = slower)", f"   last: cold {when}", f"   last {when}"):
            if len(" dive table ") + len(note + k) + 2 + 4 <= width:
                note += k
                break
    return widgets.panel("dive table" + (f": {spgap.SORT_NAMES[order]}" if order != "bake" else "") + (" (reversed)" if rev else ""), tb, note=note)
