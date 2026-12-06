"""The finish banner over the screen when the chain ends."""
import statistics

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import textfmt, theme, widgets, snapshot, spgap, panels, gapviews


FIN_MAX = 40                     # the tall finish banner's slowest / SP-gap-leader columns list at most this many
def finish_info(s):
    """What the finish banner says, from the snapshot: the end state, totals, the pace against the
    last cold bake (with its n and what was left out), the slowest dives, the SP-gap leaders."""
    ch, t = s["chain"], s["thr"]
    took = (ch["end"] - ch["start"]).total_seconds() if ch["end"] and ch["start"] else None
    done = [d for d in s["dives"] if d.state == "done"]
    ml = s.get("ml") or {}
    pairs = [(d, snapshot.speedup(d, s)) for d in done]
    gaps = [(d, spgap.dive_gap(s, d)) for d in done]
    gaps = [(d, g) for d, g in gaps if g]
    p = s.get("parser")
    # the machine's sleep inside the run (the keeper's clock jumps, else the log's > 15 min gaps): the
    # wall-clock total includes it, said beside it
    asleep = (sum(w[1] for w in p.clock_warns) or sum(g[2] for g in p.gaps)) if p is not None else 0
    return {"result": ch["result"], "why": ch.get("why") or "", "took": took, "asleep": asleep, "end": ch["end"],
            "n_done": len(done),
            "n_total": s["n_total"], "n_failed": s["n_failed"], "ml_done": ml.get("done", 0), "ml_n": ml.get("n"),
            "pages": t.get("pages", 0), "mb": t.get("html_mb", 0.0), "vs": snapshot.vs_last(s),
            "slept": panels.slept_out(pairs), "nohist": sum(1 for _, sp in pairs if not sp),
            "slowest": sorted((d for d in done if d.minutes is not None and not d.slept), key=lambda d: -d.minutes)[:FIN_MAX],
            "avg_lead": sorted(gaps, key=lambda x: -x[1]["avg_gap"])[:FIN_MAX],
            "won_lead": sorted(gaps, key=lambda x: -x[1]["wins_gap"])[:FIN_MAX],
            "n_gap": len(gaps), "failed": [d for d in s["dives"] if d.state == "failed"],
            "fail_step": next((st for st in s["steps"] if st.state == "failed"), None)}


def finish_leagues_rows(s, f, short=False):
    """The finish banner's 'by league' column: each league's finished dives, their median (the dives
    that did not sleep, as the folded LED row says it) and total; the Master guides and their step.
    short (a narrow column): 'med' / 'tot', so no figure is cut."""
    out = []
    for lg in ("Great", "Ultra", "Master"):
        group = [d for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes]
        if not group:
            continue
        secs = sorted(snapshot.dive_secs(d) for d in group if not d.slept)
        t = Text(f"{lg:<6} ", f"bold {theme.league_text(lg)}").append(f"{len(group)} dives", theme.VALUE)
        if secs:
            t.append("  med " if short else "  median ", theme.FAINT).append(textfmt.fmt_secs(statistics.median(secs)), theme.VALUE)
        t.append("  tot " if short else "  total ", theme.FAINT).append(textfmt.fmt_dur(sum(snapshot.dive_secs(d) for d in group)), theme.VALUE)
        out.append(t)
        n_sl = len(group) - len(secs)
        if n_sl:
            out.append(Text(f"       {n_sl} slept: left out of the median", f"italic {theme.DIM}"))
    st = next((x for x in s["steps"] if x.short == "ML IV guides"), None)
    if f["ml_n"]:
        t = Text("Master ", f"bold {theme.league_text('Master')}").append(f"{f['ml_done']}/{f['ml_n']} guides", theme.VALUE)
        if st is not None and st.secs is not None:
            t.append("  step ", theme.FAINT).append(textfmt.fmt_dur(st.secs), theme.VALUE)
        out.append(t)
    return out


def finish_columns(s, f, n, width):
    """The finish banner's three columns (by league, slowest, SP-gap leaders), n rows each at most;
    the leaders column only when some dive has a chart summary. A narrow column (under 44 cells, 120
    columns): 5-cell bars and the short league rows, so the figures and names fit."""
    cw = (width - 4 - 4) // 3
    bw, narrow = (8, False) if cw >= 44 else (5, True)
    lead = []
    if f["avg_lead"]:
        lead.append(Text("SP gap leaders", f"bold {theme.ACCENT}").append(f"  avg, won (of the {f['n_gap']} summarised)"
                                                                     if f["n_gap"] < f["n_done"] else "  avg, won", theme.FAINT))
        top = f["avg_lead"][0][1]["avg_gap"]
        for d, x in f["avg_lead"][:n]:
            lead.append(gapviews.gap_bar(x["avg_gap"], top, bw, d.league).append(f" +{x['avg_gap']:.1f}", f"bold {theme.VALUE}")
                        .append(f" +{x['wins_gap']:<3} ", theme.DIM).append(textfmt.short_slug(d.slug), theme.league_text(d.league)))
    slow = []
    if f["slowest"]:
        slow.append(Text("slowest", f"bold {theme.ACCENT}").append("  (slept dives left out)" if f["slept"] else "", theme.FAINT))
        top = snapshot.dive_secs(f["slowest"][0])
        for d in f["slowest"][:n]:
            slow.append(Text(f"{textfmt.fmt_secs(snapshot.dive_secs(d)):>7} ", theme.VALUE).append_text(gapviews.gap_bar(snapshot.dive_secs(d), top, bw, d.league))
                        .append(" " + textfmt.short_slug(d.slug), theme.league_text(d.league)))
    cols = [[Text("by league", f"bold {theme.ACCENT}")] + finish_leagues_rows(s, f, narrow)[:n], slow]
    if lead:
        cols.append(lead)
    g = Table.grid(padding=(0, 4))
    for _ in cols:
        g.add_column(width=cw, no_wrap=True, overflow=theme.ELLIP)
    for c in cols:
        for x in c:
            x.no_wrap, x.overflow = True, theme.ELLIP
    g.add_row(*(Group(*c) for c in cols))
    return g


_FIN = {}                        # (snapshot, width, height, watch, glyphs) -> the finish banner (redrawn every tick)


def finish_panel(s, width, watch=False, height=None):
    """The finish banner (memoised per snapshot and size: it is redrawn on every tick while up)."""
    k = (s.get("at"), id(s["dives"]), width, height, watch, theme.ASCII, theme.MONO)
    if k not in _FIN:
        if len(_FIN) > 8:
            _FIN.clear()
        _FIN[k] = _finish_panel(s, width, watch, height)
    p = _FIN[k]
    p.height = height
    return p


def _finish_panel(s, width, watch=False, height=None):
    """The finish banner: SUCCESS (green) or FAILED (red) with the totals, the pace against the last
    cold bake, the slowest dives and the SP-gap leaders; a failure names its step / dive and shows the
    last log lines. --watch: any key dismisses it (said so). height (the rows it covers on the
    --watch screen): with >= 14 rows to spare on a screen >= 150 wide (and colour), the run time in
    big digits beside the end state and totals, and three columns (by league, slowest, SP-gap
    leaders) in place of the one-line slowest / leaders rows."""
    f = finish_info(s)
    ok = f["result"] == "success"
    dot = f"  {theme.DOT}  "
    rows = []
    tall_drop = set()
    c = g = None                                     # the one-line slowest / leaders rows
    a = Text()
    a.append(f"{f['n_done']}", f"bold {theme.INK}").append(f"/{f['n_total']} dives", theme.DIM)
    if f["ml_n"]:
        a.append(dot, theme.FAINT).append(f"{f['ml_done']}", f"bold {theme.INK}").append(f"/{f['ml_n']} guides", theme.DIM)
    if f["took"] is not None:
        a.append(dot, theme.FAINT).append(textfmt.fmt_dur(f["took"]), f"bold {theme.INK}").append(" in all", theme.DIM)
        if f["asleep"]:
            a.append(f" incl. ~{textfmt.fmt_dur(f['asleep'])} asleep", theme.WARN)
    if f["end"]:
        a.append(dot, theme.FAINT).append("ended ", theme.FAINT).append(textfmt.fmt_when(f["end"], s["now"]), theme.VALUE)
    a.append(dot, theme.FAINT).append(f"{f['pages']:,} pages", theme.VALUE).append(f", {f['mb'] / 1000:,.1f} GB HTML written", theme.DIM)
    if f["n_failed"]:
        a.append(dot, theme.FAINT).append(f"{theme.G_BAD} {f['n_failed']} failed", f"bold {theme.RED}")
    rows.append(a)
    tall_drop.add(id(a))                             # (the tall banner: in its big block)
    v = f["vs"]
    if v and v[0]:
        b = Text("vs the last cold bake  ", theme.FAINT).append(textfmt.x_faster(v[0]) + (" faster" if v[0] <= 1 else ""),
                                                           f"bold {theme.OK if v[0] <= 1 else theme.WARN}")
        b.append(f"  {'saved' if v[2] >= v[3] else 'lost'} {textfmt.fmt_min(abs(v[2] - v[3]))}", theme.VALUE)
        left = [x.replace(", left out", "") for x in f["slept"]] + ([f"{f['nohist']} with no history"] if f["nohist"] else [])
        b.append(f"   (n={v[1]} dives with a last cold time{'; ' + ', '.join(left) + ', left out' if left else ''})", theme.FAINT)
        rows.append(b)
        if s["thr"].get("warm") is not None:         # the vs-last panel's caveat (it may be shed: said here too),
            rows.append(Text(f"WARM bake ({s['thr']['warm']:.0%} cache hits): speed-up mostly cache, not engine",   # a row of
                             f"bold {theme.WARN}"))         # its own, one piece: never wrapped mid-phrase
    if f["slowest"]:
        c = Text("slowest  ", theme.FAINT)
        for i, d in enumerate(f["slowest"][:3]):
            c.append("   " if i else "").append(f"{textfmt.fmt_secs(snapshot.dive_secs(d))} {textfmt.short_slug(d.slug)}", theme.VALUE)   # (one phrase: wraps whole)
        rows.append(c)
        tall_drop.add(id(c))                         # (the tall banner: in its columns)
    if f["avg_lead"]:
        g = Text("SP-gap leaders  ", theme.FAINT).append("avg ", theme.FAINT)
        for i, (d, x) in enumerate(f["avg_lead"][:3]):
            g.append("  " if i else "").append(f"+{x['avg_gap']:.1f}", f"bold {theme.OK}").append(f" {textfmt.short_slug(d.slug)}", theme.DIM)
        g.append("    won ", theme.FAINT)
        for i, (d, x) in enumerate(f["won_lead"][:3]):
            g.append("  " if i else "").append(f"+{x['wins_gap']}", f"bold {theme.OK}").append(f" {textfmt.short_slug(d.slug)}", theme.DIM)
        if f["n_gap"] < f["n_done"]:
            g.append(f"   (of the {f['n_gap']} with a chart summary)", theme.FAINT)
        rows.append(g)
        tall_drop.add(id(g))
    elif f["n_done"]:                                # no summary cached for any of them (print-once never builds
        g = Text("SP-gap leaders  ", theme.FAINT).append(  # one): said, not a missing row
            "none yet: no chart summary cached for this bake's dives" +
            (" (being built in the background)" if watch else " (--watch builds them; --select SLUG --chart one)"), theme.FAINT)
        rows.append(g)
        tall_drop.add(id(g))
    if not ok:
        why = Text(f"{theme.G_BAD} ", f"bold {theme.RED}").append(f["why"] or "the chain failed", f"bold {theme.RED}")
        fs = f["fail_step"]
        if fs is not None and fs.rc is not None and f"{fs.short} (rc={fs.rc})" not in f["why"]:
            why.append(f"   step: {fs.short}, rc={fs.rc}", theme.VALUE)    # (only what the header's words do not say)
        if fs is not None and fs.secs is not None:
            why.append(f"   after {textfmt.fmt_dur(fs.secs)}", theme.VALUE)
        rows.insert(0, why)
        if fs is not None and fs.rc is not None:
            tall_drop.add(id(why))                   # (the tall banner: its big block names the step and rc)
        for d in f["failed"][:4]:
            rows.append(Text(f"{theme.G_BAD} {textfmt.short_slug(d.slug)}", f"bold {theme.RED}").append(f"  exit {d.exit_code}", theme.DIM))
        p = s["parser"]
        if p is not None:
            rows.append(Text("last lines of the log", f"bold {theme.ACCENT}"))
            rows += [Text(x, theme.DIM) for x in panels.quiet(list(p.tail))[-5:]]
    if watch:
        rows.append(Text("any key: back to the dashboard", f"italic {theme.FAINT}"))
    rows_src = rows
    wrapped = [(x, id(r) in tall_drop) for r in rows for x in widgets.wrap_spans(r, width - 4)]
    rows = [x for x, _ in wrapped]                   # whole phrases wrap, never an ellipsis
    spare = (height or 0) - len(rows) - 2
    if spare >= 14 and width >= 150 and not theme.MONO and f["took"] is not None:
        rows = big_finish(s, f, [x for x, drop in wrapped if not drop], height, width, ok, watch)
    elif spare >= 4 and width >= 100 and (f["slowest"] or f["avg_lead"]):
        # rows to spare (120 x 40): the three columns in place of the one-line slowest / leaders rows
        cut = {id(x) for x in (c, g) if x is not None}
        keep = [x for r in [r for r in rows_src if id(r) not in cut] for x in widgets.wrap_spans(r, width - 4)]
        tail = [x for x in keep if x.plain == "any key: back to the dashboard"]
        keep = [x for x in keep if x.plain != "any key: back to the dashboard"]
        n = max(1, min(FIN_MAX, height - 2 - len(keep) - 2 - (1 + len(tail) if tail else 0)))
        rows = keep + [Text(""), finish_columns(s, f, n, width)] + ([Text("")] + tail if tail else [])
    title = Text(f" {theme.G_OK if ok else theme.G_BAD}  BAKE {'COMPLETE' if ok else 'FAILED'} ", f"bold {theme.BAR_BG} on {theme.OK if ok else theme.RED_FILL}")
    return Panel(Group(*rows), title=title, title_align="left", box=theme.BOX, border_style=theme.OK if ok else theme.RED,
                 style="none" if theme.MONO else f"on {theme.mix(theme.BG, theme.OK if ok else theme.RED_FILL, 0.07)}", width=width, padding=(0, 1))


def big_finish(s, f, rows, height, width, ok, watch):
    """The tall finish banner's rows (see _finish_panel): the big run time and the three columns
    replace the totals line and the one-line slowest / leaders rows; everything else stays as it was."""
    big = widgets.big_text(textfmt.fmt_dur(f["took"]))
    hue = theme.OK if ok else theme.RED
    cols = [theme.mix(hue, "#ffffff", 0.35), hue, theme.mix(theme.BG, hue, 0.6)]
    fs = f["fail_step"]
    side = [Text("BAKE COMPLETE" if ok else (f"FAILED at {fs.short} (rc={fs.rc})" if fs is not None and fs.rc is not None
                                             else "FAILED"), f"bold {hue}")]
    if not ok and fs is not None and fs.secs is not None:
        side[0].append(f"  after {textfmt.fmt_dur(fs.secs)}", theme.VALUE)
    a = Text().append(f"{f['n_done']}", f"bold {theme.INK}").append(f"/{f['n_total']} dives", theme.DIM)
    if f["ml_n"]:
        a.append(f"  {theme.DOT}  ", theme.FAINT).append(f"{f['ml_done']}", f"bold {theme.INK}").append(f"/{f['ml_n']} guides", theme.DIM)
    if f["end"]:
        a.append(f"  {theme.DOT}  ", theme.FAINT).append("ended ", theme.FAINT).append(textfmt.fmt_when(f["end"], s["now"]), theme.VALUE)
    if f["n_failed"]:
        a.append(f"  {theme.DOT}  ", theme.FAINT).append(f"{theme.G_BAD} {f['n_failed']} failed", f"bold {theme.RED}")
    side.append(a)
    side.append(Text(f"{f['pages']:,} pages", theme.VALUE).append(f", {f['mb'] / 1000:,.1f} GB HTML written", theme.DIM))
    if f["asleep"]:                                  # (the big digits are wall clock: the sleep is in them)
        side[-1].append(f"  {theme.DOT}  ", theme.FAINT).append(f"run time incl. ~{textfmt.fmt_dur(f['asleep'])} asleep", theme.WARN)
    w = max(len(r) for r in big)
    top = [Text(" ").append(b.ljust(w), f"bold {c}").append("    ").append_text(x) for b, c, x in zip(big, cols, side)]
    # rows: the rest as before, minus the totals line (the block above has it) and the one-line slowest
    # / leaders rows (the columns have them)
    keep = [r for r in rows if r.plain != "any key: back to the dashboard"]
    # the columns fill the rows left (their heading row, and the key line with a blank above it, aside)
    mid = [Text("")] + keep if keep else []
    n = max(1, min(FIN_MAX, height - 2 - (len(top) + len(mid) + 1) - 1 - (2 if watch else 0)))
    out = top + mid + [Text(""), finish_columns(s, f, n, width)]
    if watch:
        out.append(Text(""))
        out.append(Text("any key: back to the dashboard", f"italic {theme.FAINT}"))
    return out


def finish_up(s, ui):
    """The finish banner is over the --watch screen (until a key dismisses it)."""
    return bool(ui and ui.fin_up and s["chain"]["result"] in ("success", "failed"))


def finish_render(s, console, ui, height=None):
    """(lines, x0, y0) of the finish banner over the --watch screen, under the header; height: drawn
    that tall (frame() makes it cover whole panels, never half of one)."""
    W = console.width
    p = finish_panel(s, W, watch=True, height=height)   # full width
    r = theme.Asciify(p) if theme.ASCII else p
    lines = console.render_lines(r, console.options.update(width=W, height=None))
    return lines, 0, 3
