"""The help overlay."""
from rich.console import Group
from rich.table import Table
from rich.text import Text

from . import textfmt, keymap, theme, hitmap, widgets, snapshot, uistate, summary, spgap, plots, ledstrip, panels


# Mouse (--watch, mode u on): click an LED, a ribbon name or a table row to select it, double-click
# for the focus view; the wheel over the strip, the ribbon or the chart steps through the dives (over
# the table: its order); a table header sorts (again: reversed); a histogram bar lists its dives
# (click again: the next of them); a chart cell lists its spreads, a drag across the plot zooms (esc
# or the note resets); a legend entry flashes its marker, a double-click (or a click on the marker)
# opens the comparison popup; a footer key does what the key does; a chain step shows its log lines;
# an attention chip jumps to its dive.
MODES_HELP = ("modes: --watch [N] live screen, re-read every N s  --oneline tmux line  --html [FILE] page  "
              "--focus SLUG one dive  --select SLUG --chart [1|2] --moveset K  --browse [--replay-dir DIR] by SP gap  "
              "--ascii  --root DIR  --log FILE  (--help for all)")
MOUSE_HELP = ("click: select (LED, ribbon name, table row); double-click: focus view   wheel: previous / next dive "
              "(over the table / the SP gap board: its order)   header: sort, again reverses   histogram bar: its dives   chart cell: "
              "its spreads; drag: zoom   legend: flash; double-click or a marker: compare popup   a moveset's gap "
              "(identity card) or a gap's * (board, tables): show it   footer keys, chain steps (their log), chips: clickable")


def recent_exceptions(s, n=5):
    """The newest n exceptional events (failures, warnings, sleep gaps), newest first."""
    return [e for e in s["events"] if e[1] in ("fail", "warn", "sleep")][:n]


def help_panel(ui, s=None, width=100, level=0, page=None):
    """The keys (two columns on a wide screen), the LED legend, the mouse, the current alerts and
    the most recent exceptions, the command-line modes, the last frame times. level sheds: 0
    spaced, 1 unspaced, 2 without the exceptions and modes; every key is always listed: when even
    level 2 does not fit, page = (first key, keys per page) shows them a page at a time (space /
    down: the next page; ui.help_page)."""
    now = {"chart": summary.CHART_NAMES[ui.chart], "bins": "log" if ui.hist_log else "even",
           "table": "on" if ui.table else "off", "small": uistate.LOG_SMALL,
           "log": {"small": f"{uistate.LOG_SMALL} lines", "large": "large", "off": "hidden"}.get(ui.log_mode, ui.log_mode),
           "thr": "on" if ui.show_thr else "off", "sort": spgap.SORT_NAMES.get(ui.sort, ui.sort),
           "strip": spgap.STRIP_NAMES.get(ui.strip, ui.strip), "marks": len(ui.marks),
           "swap": "on" if ui.swap else "off", "burn": "on" if ui.burn else "off", "mouse": "on" if ui.mouse else "off",
           "gains": dict(plots.HL).get(ui.gains, "off"), "anim": "on" if ui.anim else "off"}
    keys = keymap.by_family(keymap.KEYS)
    if page is not None:                             # the last resort: every key, a page at a time,
        n_pages = -(-len(keymap.KEYS) // page[1]) + 1       # then a page with the LED legend and the mouse
        pg_note = Text(f"page {min(page[0], len(keymap.KEYS)) // page[1] + 1 if page[0] < len(keymap.KEYS) else n_pages}/{n_pages}: "
                       f"space or {'dn' if theme.ASCII else '↓'} next page, any other key closes", f"italic {theme.FAINT}")
        if page[0] >= len(keymap.KEYS):
            lg = Text.assemble(("LEDs  ", f"bold {theme.ACCENT}"), ledstrip.legend_row())
            lg.no_wrap, lg.overflow = False, "fold"
            ms = Text.assemble(("mouse  ", f"bold {theme.ACCENT}"), (MOUSE_HELP, theme.DIM))
            return widgets.panel("keys", Group(lg, Text(""), ms, Text(""), Text(MODES_HELP, f"italic {theme.FAINT}"), pg_note),
                         solid=True, note="space: more")
        keys = keys[page[0]:page[0] + page[1]]
    two = width >= 130 and page is None
    g = Table.grid(padding=(0, 2))
    for _ in range(2 if two else 1):
        g.add_column(no_wrap=True, justify="right")
        g.add_column(overflow="fold")

    def cell(k):
        uni, asc, _, what = k
        what = what.format(**now)
        what, _, nowv = what.partition("; now ")
        t = Text(what, theme.DIM)
        if nowv:
            t.append("; now ", theme.FAINT).append(nowv, f"bold {theme.ACC_BRIGHT}")
        return Text(" ").join(widgets.keycap(x) for x in (asc if theme.ASCII else uni).split()), t
    if page is not None:                             # (a page: the keys in family order, no headings)
        for k in keys:
            g.add_row(*cell(k))
    else:                                            # the keys under their family's heading (FAMILIES), the
        groups = []                                  # families split across two columns at a family boundary
        for k in keys:
            fam = keymap.FAMILY_OF.get(k[0], (len(keymap.FAMILIES), 0, "other"))[2]
            if not groups or groups[-1][0] != fam:
                groups.append((fam, []))
            groups[-1][1].append(k)
        blocks = []
        for i, (fam, ks) in enumerate(groups):
            b = ([(Text(""), Text(""))] if i and level == 0 else []) + [(Text(fam, f"bold {theme.ACCENT}"), Text(""))]
            blocks.append(b + [cell(k) for k in ks])
        cols = [[r for b in blocks for r in b]]
        if two:                                      # the split that best balances the two columns
            n = [len(b) for b in blocks]
            tot = sum(n)
            cut = min(range(1, len(blocks)), key=lambda j: abs(2 * sum(n[:j]) - tot)) if len(blocks) > 1 else 1
            cols = [[r for b in blocks[:cut] for r in b], [r for b in blocks[cut:] for r in b]]
            if cols[1] and cols[1][0][0].plain == "":
                cols[1] = cols[1][1:]                # (no blank row at the top of the right column)
        # each column its own grid, side by side: a wrapped description on one side no longer opens
        # blank rows inside a family on the other (the two used to be zipped row by row)
        grids = []
        for c in cols:
            cg = Table.grid(padding=(0, 2))
            cg.add_column(no_wrap=True, justify="right")
            cg.add_column(overflow="fold")
            for r in c:
                cg.add_row(*r)
            grids.append(cg)
        if len(grids) == 1:
            g = grids[0]
        else:
            g = Table.grid(expand=True, padding=(0, 0, 0, 4))
            for _ in grids:
                g.add_column(ratio=1)
            g.add_row(*grids)
    if page is not None:
        note = Text(f"keys {page[0] + 1}-{min(len(keymap.KEYS), page[0] + page[1])} of {len(keymap.KEYS)}, ", f"italic {theme.FAINT}").append_text(pg_note)
        return widgets.panel("keys", Group(g, note), solid=True, note="space: more")
    lg = Text.assemble(("LEDs  ", f"bold {theme.ACCENT}"), ledstrip.legend_row())
    lg.no_wrap, lg.overflow = False, "fold"
    ms = Text.assemble(("mouse  ", f"bold {theme.ACCENT}"), (MOUSE_HELP, theme.DIM))
    parts = [g, Text(""), lg, ms]
    if s is not None and level < 2:
        ex = [Text("alerts and recent exceptions", f"bold {theme.ACCENT}")]
        for sev, msg in s["alerts"]:
            ex.append(Text(f"{theme.G_BAD if sev == 'red' else theme.G_WARN} {widgets.fit_units(msg, width - 8)}", f"bold {theme.RED}" if sev == "red" else theme.WARN))
        for x in (s.get("probes") or {}).get("sprite_stubs") or ():
            ex.append(Text(f"  stub sprite: {widgets.fit_units(x, width - 22)}", theme.WARN))
        cmds = {d.slug: d.cmd for d in s["dives"]}
        for ts, kind, text in recent_exceptions(s):
            gl, c = panels.ev_glyph(kind)
            slug, _, msg = text.partition(": ")
            note = snapshot.benign_note(msg, slug, cmds.get(slug)) if kind == "warn" and slug in cmds else None
            if note:                                 # a known-benign warning: a note, as on the LED and in the details
                ex.append(Text(f"{textfmt.fmt_when(ts, s['now']):>9} ", theme.FAINT).append(
                    f"note: {widgets.fit_units(f'{textfmt.short_slug(slug)}: {note}', width - 26)}", f"italic {theme.DIM}"))
                continue
            ex.append(Text(f"{textfmt.fmt_when(ts, s['now']):>9} ", theme.FAINT).append(f"{gl} {widgets.fit_units(text, width - 20)}", c))
        if len(ex) == 1:
            ex.append(Text("none", theme.FAINT))
        parts += [Text("")] + ex
    if hitmap._PERF and level < 2:
        rs = sorted(r for r, _ in hitmap._PERF)
        ev = sorted(e for _, e in hitmap._PERF if e is not None)
        t = Text(f"frames: render median {rs[len(rs) // 2]:.0f} ms, max {rs[-1]:.0f} ms (last {len(rs)})", theme.FAINT)
        if ev:
            t.append(f"; input -> screen median {ev[len(ev) // 2]:.0f} ms, max {ev[-1]:.0f} ms", theme.FAINT)
        parts.append(t)
    if level < 2:
        parts.append(Text(MODES_HELP, f"italic {theme.FAINT}"))
    return widgets.panel("keys", Group(*parts), solid=True, note="any key to go back")
