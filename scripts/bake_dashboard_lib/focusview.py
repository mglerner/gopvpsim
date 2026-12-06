"""The focus view (Enter): everything about one dive."""
import dataclasses
import re
import statistics

from rich.console import Group
from rich.table import Table
from rich.text import Text

from . import textfmt, logparse, theme, hitmap, widgets, frames, snapshot, uistate, summary, compare, panels, gapviews, details


FOCUS_SPLIT_W = 170             # the focus view's details get a gameplay column on a screen this wide
_FOCUS_R = {}                   # the gameplay column's rendered lines, across frames (see focus_right)


def focus_right(s, d, ui, rw):
    """The focus view's gameplay column for a finished dive (right of the logistics): its identity
    card (sprite, name, chips, moves), the SP-gap rows, then the gained / lost matchups of the
    best-avg spread (or the + key's choice) against SP rank 1, always on here. A function of the
    rows it gets (n), rendered once per (dive, moveset, gains, summary, width, n) across frames."""
    def build(n, console):
        st, sm = summary.chart_state(s, d)
        key = (d.slug, ui.ms if ui else 0, (ui.gains if ui else None) or "best", st, id(sm), rw, n, theme.ASCII, theme.MONO,
               details.SCREEN["tc"], details.SCREEN["w"], hitmap._GEN[0])
        got = _FOCUS_R.get(key)
        if got is None:
            u = dataclasses.replace(ui or uistate.UI(), gains=(ui.gains if ui else None) or "best")
            rows = details.ident_rows(s, d, rw, n, u)
            rows += ([Text("")] if rows else []) + gapviews.gap_rows(s, d, rw)
            if n - len(rows) - 1 >= 4:
                rows += [Text("")] + compare.gains_rows(s, d, u, rw, n - len(rows) - 1)
            got = console.render_lines(Group(*rows[:n]), console.options.update(width=rw, height=None))[:n]
            if len(_FOCUS_R) > 16:
                _FOCUS_R.clear()
            _FOCUS_R[key] = got
        return got
    return build


def focus_panel(s, slug, width, shed=0, brief=False, note=None, ui=None):
    """Everything about one dive. shed: lines to give back, in this order: the last log lines,
    the page list (to one line), the command (to one line), the traceback (to its last 4 lines),
    then the older milestones (down to 3). brief: only the key rows (dive, state, times, replay),
    for a short screen where the chart comes first. note: a row saying why the chart is not shown.
    A finished dive on a screen >= FOCUS_SPLIT_W wide: the logistics on the left, the gameplay
    (focus_right) beside them, cropped to the left's height (so it gives its rows back first)."""
    d = next((x for x in s["dives"] if x.slug == slug), None)
    if d is None:
        return widgets.panel(f"dive {slug}", Text("no such dive in this bake", theme.FAINT), solid=True)
    now = s["now"]
    inner = width - 4
    gw = min(74, inner * 2 // 5) if width >= FOCUS_SPLIT_W and not brief and d.state == "done" else 0
    inner -= gw + 2 if gw else 0                      # the logistics column (the command wraps inside it)
    val_w = inner - 10                                # kv: an 8-wide key column + 2 of padding
    budget = shed
    n_log = 10
    if budget >= n_log + 2:
        budget -= n_log + 2
        n_log = 0
    elif budget:
        n_log, budget = max(1, n_log - budget), 0
    show_pages = True
    if budget > 0 and len(d.pages) > 0:
        show_pages, budget = False, budget - len(d.pages)
    cmd_lines = 3
    if budget > 0:
        cmd_lines, budget = 1, budget - 2
    tb_n = 12
    if budget > 0 and d.traceback:
        cut = min(budget, max(0, min(tb_n, len(d.traceback)) - 4))
        tb_n, budget = tb_n - cut, budget - cut

    rows = [("dive", Text.assemble((d.slug, f"bold {theme.INK}"), (f"  [{d.idx}/{s['n_total']}]  {d.league} League", theme.DIM)))]
    stt = {"failed": Text(f"{theme.G_BAD} FAILED (exit {d.exit_code})", f"bold {theme.RED}"),
           "done": Text(f"{theme.G_OK} done", theme.OK), "running": Text(f"{theme.G_ON} running", f"bold {theme.RUN_BRIGHT}")}.get(d.state, Text(f"{theme.SOCKET} waiting", theme.FAINT))
    rows.append(("state", stt))
    if d.start:
        if d.minutes is not None:                    # the one figure every panel prints for the dive (dive_secs)
            took = f"  took {textfmt.fmt_secs(snapshot.dive_secs(d))}"
        else:
            took = f"  {'running' if d.state == 'running' else 'ran'} {textfmt.fmt_secs(((d.end or now) - d.start).total_seconds())}"
        tt = Text(f"{d.start:%a %H:%M:%S}", theme.VALUE).append(took, theme.DIM)
        if d.slept:
            tt.append(f"  {theme.G_WARN} includes a sleep gap", theme.WARN)
        rows.append(("started", tt))
    if note:
        rows.append(("chart", Text(note, theme.WARN)))
    if brief:
        if d.replay:
            rows.append(("replay", Text(d.replay, theme.DIM, no_wrap=True, overflow=theme.ELLIP)))
        g = widgets.kv(rows, 8)
        return widgets.panel(f"dive: {d.slug}", g, solid=True, note="esc / q: back")
    cmd = d.cmd.replace(s["root"] + "/", "")
    cmd = re.sub(r"^\S*/python\S* ", "", cmd)
    if cmd:
        rows.append(("command", Text(textfmt.chunk(cmd, val_w, cmd_lines), theme.DIM)))
    if d.log_file:
        rows.append(("log file", Text(d.log_file.replace(s["root"] + "/", ""), theme.DIM)))
    if d.cache_tot:
        rows.append(("cache", Text(f"{d.cache_hit}/{d.cache_tot} opponent columns hit ({textfmt.fmt_pct(d.cache_hit, d.cache_tot)}) over {d.sweeps} sweeps", theme.VALUE)))
    if d.rates:
        rows.append(("sims/s", Text(f"last {d.rates[-1]:,}  median {int(statistics.median(d.rates)):,}  max {max(d.rates):,}  ({len(d.rates)} sim rounds)", theme.VALUE)))
    if d.replay:
        rows.append(("replay", Text(d.replay, theme.DIM)))
    rw = snapshot.real_warnings(d)
    rows.append(("warnings", Text(textfmt.chunk("; ".join(rw), val_w, 2), theme.WARN) if rw else Text("none", theme.FAINT)))
    if snapshot.warn_notes(d):
        rows.append(("note", Text("; ".join(snapshot.warn_notes(d)), theme.DIM)))
    info = widgets.kv(rows, 8)
    info.columns[1].no_wrap = False
    info.columns[1].overflow = "fold"
    body = [info]
    if d.traceback:
        tb = Text(no_wrap=True, overflow=theme.ELLIP)
        lines = d.traceback[-tb_n:]
        for i, x in enumerate(lines):
            if i:
                tb.append("\n")
            err = i == len(lines) - 1 and logparse.ERROR_LINE.match(x)
            tb.append(x[:inner + 1], f"bold {theme.RED}" if err else theme.FAINT)
        more = len(d.traceback) - len(lines)
        body += [Text(""), Text.assemble(("traceback", f"bold {theme.RED}"), (f"   last {len(lines)} of {len(d.traceback)} lines" if more else "", theme.FAINT)), tb]
    mil = panels.milestone_rows(d, now)
    if mil:
        keep = max(3, len(mil) - max(0, budget))
        g = Table.grid(padding=(0, 2))
        g.add_column(no_wrap=True, style=theme.FAINT)
        g.add_column(no_wrap=True, justify="right")
        g.add_column(no_wrap=True, overflow=theme.ELLIP)
        shown = mil
        if keep < len(mil):
            # keep where the time went: the longest stretches, plus the newest row, in order
            longest = sorted(range(len(mil) - 1), key=lambda i: -(mil[i][1] or 0))[:keep - 2]
            shown = [mil[i] for i in sorted(longest)] + [mil[-1]]
            g.add_row("", "", Text(f"... {len(mil) - len(shown)} short milestones left out", theme.FAINT))
        for ts, dur, label, cur in shown:
            g.add_row(f"{ts:%H:%M:%S}", Text(textfmt.fmt_dur(dur) if dur is not None else "", f"bold {theme.RUN_BRIGHT}" if cur else theme.DIM),
                      Text(label, theme.OK if label == "done" else theme.RUN_BRIGHT if cur else theme.VALUE))
        body += [Text(""), widgets.section_rule_fit("milestones", inner, "start, time until the next milestone",
                                            "start, time to the next"), g]
    if d.pages and show_pages:
        pg = Text(no_wrap=True, overflow=theme.ELLIP)
        tot = sum(p[1] for p in d.pages)
        pg.append(f"pages written: {len(d.pages)}, {tot:.1f} MB", f"bold {theme.ACCENT}")
        for p in d.pages:
            pg.append("\n").append(f"  {p[1]:5.1f} MB ", theme.VALUE).append(p[0].replace(s["root"] + "/", ""), theme.DIM)
        body += [Text(""), pg]
    elif d.pages:
        body += [Text(f"pages written: {len(d.pages)}, {sum(p[1] for p in d.pages):.1f} MB", theme.ACCENT)]
    if gw:                                           # (the log lines under both columns, at the panel's width:
        logs = [Text(""), Text("last log lines", f"bold {theme.ACCENT}"), panels.log_lines(list(d.tail), n_log, width - 4)] \
            if n_log else []                         # not cut beside the gameplay column's blank rows)
        return widgets.panel(f"dive: {d.slug}", Group(frames.Beside(Group(*body), inner, focus_right(s, d, ui, gw), gw), *logs),
                     solid=True, note="esc / q: back")
    if n_log:
        body += [Text(""), Text("last log lines", f"bold {theme.ACCENT}"), panels.log_lines(list(d.tail), n_log, inner)]
    return widgets.panel(f"dive: {d.slug}", Group(*body), solid=True, note="esc / q: back")
