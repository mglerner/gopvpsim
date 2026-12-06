"""--browse: the replay blobs as a table with the selected dive's chart."""
import os
import time
from datetime import datetime
from pathlib import Path

from rich.console import Group
from rich.panel import Panel
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import config, textfmt, logparse, machine, theme, motion, hitmap, widgets, frames, pokedata, summary, spgap, sitepages, ordering, plots, panels, gapviews, details, divetable, layout


# Blob file names, as scripts/deep_dive.py dump_replay_state writes them:
#   <YYYYmmdd>_<HHMMSS>_<species>_<league>[_shadow].replay.pkl.gz
# where <species> is the species name with spaces -> '_' and '(' ')' removed (so it may itself hold
# underscores: 'Muk_Alolan', 'Zygarde_Complete_Forme'), <league> is the lower-case league
# ('great' / 'ultra'; the LAST such token before the optional '_shadow'), and the stamp is when the
# blob was written. ASSUMED here: that format. The newest stamp per (species, league, shadow) is
# that key's latest dive, which is NOT always the current bake's: a key the current bake has not
# reached (or dropped from the site) keeps an older bake's blob, from an older engine. So each row
# is flagged (browse_flag): "old" when its blob is older than the newest bake (BAKE_GAP_H below),
# "no page" when the site has no page for it (retired, or a slug this file name does not give).
# Anything else in the directory is skipped (and counted).
BAKE_GAP_H = 12                  # blob stamps more than this many hours apart belong to different bakes


def collect_browse(root=config.ROOT, replay_dir=None, now=None, probes=True):
    """The browse state: one finished 'dive' per (species, league, shadow), its newest blob under
    replay_dir (default <root>/userdata/replay), listed Great then Ultra, by species; no chain log
    needed. Master is never here: ML guides write no replay blob."""
    rd = Path(replay_dir) if replay_dir else Path(root) / "userdata" / "replay"
    newest, skipped = {}, 0
    try:
        names = sorted(os.listdir(rd))
    except OSError:
        names = []
    for name in names:
        m = pokedata.BLOB_NAME.match(name)
        if not m:
            skipped += 1
            continue
        key = (m[3], m[4], bool(m[5]))
        if key not in newest or f"{m[1]}_{m[2]}" > newest[key][0]:
            newest[key] = (f"{m[1]}_{m[2]}", name)
    order = {"great": 0, "ultra": 1, "master": 2}
    dives = []
    for (sp, lg, sh), (stamp, name) in sorted(newest.items(), key=lambda kv: (order[kv[0][1]], kv[0][0].lower(), kv[0][2])):
        d = logparse.Dive(pokedata.file_slug(sp, lg, sh), config.LEAGUES[lg], idx=len(dives) + 1, state="done", replay=str((rd / name).resolve()))
        d.end = logparse.stamp_dt(stamp)
        dives.append(d)
    # the newest bake starts after the last gap of more than BAKE_GAP_H between blob stamps (a bake
    # writes one every few minutes; between bakes there are days)
    ends = sorted(d.end for d in dives if d.end)
    bake_start = ends[0] if ends else None
    for a, b in zip(ends, ends[1:]):
        if (b - a).total_seconds() > BAKE_GAP_H * 3600:
            bake_start = b
    # a chain log, when there is one, says when the newest bake really started: a blob from a manual
    # run a few minutes before it (inside the gap rule's 12 h) predates it, so it is "old" too
    logs = logparse.chain_logs(Path(root) / "userdata" / "logs")
    cs = logparse.stamp_dt(logs[-1].name) if logs else None
    if cs and (bake_start is None or cs > bake_start):
        bake_start = cs
    # the machine probes (memory) gate the chart helper's pre-compute, as in the bake view
    pr = machine.run_probes(root) if probes else {}
    return {"browse": True, "root": str(Path(root).resolve()), "replay_dir": str(rd), "dives": dives,
            "n_total": len(dives), "skipped": skipped, "now": now or datetime.now(), "at": time.time(),
            "live": None, "probes": pr, "parser": None, "alerts": [], "n_done": len(dives),
            "chain": {"result": "browse"}, "bake_start": bake_start}


BROWSE_FIXED = [("", 3, "left"), ("lg", 2, "left"), None, ("avg+", 6, "right"), ("won+", 4, "right"), ("fit", 4, "right"),
                ("best avg IVs", 13, "left"), ("SP#", 4, "right"), ("SP1 IVs", 13, "left"), ("blob", 5, "left")]
NAME_MIN = 18                                        # the browse table's dive names are cut to this before a column drops


def browse_table_width(s):
    """The browse table's width with every column but the moveset (in watch mode the chart's
    title names the moveset): the screen's rest goes to the chart."""
    name_w = min(28, max((len(textfmt.short_slug(d.slug)) for d in s["dives"]), default=8))
    return sum(c[1] for c in BROWSE_FIXED if c) + name_w + len(BROWSE_FIXED) + 4 + 7   # (+ the 6-cell gap bar)


def browse_table(s, width, n_rows, sel, order, marks=frozenset(), window=True, hover=None):
    """The browse table: one row per dive in `order`, a window holding the selection (table_start; window=
    False: print-once, with a moveset column, every row or the first n_rows when that is set
    (--height); full screen the chart's title names the moveset). When narrow the dive names are cut (to NAME_MIN), then columns drop from the right.
    Rows are hit targets ('row', slug), the hovered one banded."""
    dives = ordering.sort_dives(s, order)
    if not dives:
        return widgets.panel("dives", Text(f"no replay blobs under {s['replay_dir']}", theme.FAINT))
    gaps = {d.slug: spgap.dive_gap(s, d) for d in dives}
    flags = {d.slug: sitepages.browse_flag(s, d) for d in dives}
    k = next((i for i, d in enumerate(dives) if d.slug == sel), 0)
    n = len(dives) if not window and not n_rows else max(1, min(n_rows, len(dives)))
    start = divetable.table_start(("browse", order, False, n, len(dives)), k, n, len(dives)) if n < len(dives) else 0
    shown = dives[start:start + n]
    # (the whole-table print uses the width it has: a name or moveset cut beside blank columns read
    # as missing; full screen the names keep browse_table_width's cap, the chart takes the rest)
    name_w = max(len(textfmt.short_slug(d.slug)) for d in dives) if not window else min(28, max(len(textfmt.short_slug(d.slug)) for d in dives))
    ms_w = max([len(g["moveset"]) for g in gaps.values() if g] + [8])
    # the blob's date (with its flag) ranks above the moveset: it is what says a row's numbers come
    # from an older bake's engine
    cols = [c or ("dive", name_w, "left") for c in BROWSE_FIXED]
    room = width - 4 - sum(c[1] for c in cols) - len(cols)        # left for the moveset
    bar = room >= (0 if window else 12) + 7                       # spare width: a 6-cell avg-gap bar after avg+
    if bar:
        cols.insert(4, ("", 6, "left"))
        room -= 7
    alt_w = max([len(spgap.fmt_alt(g)) for g in gaps.values() if g] + [0])
    best_set = alt_w and room >= 9 + (12 if not window else 0)      # spare width only (the chart keeps its share)
    if best_set:
        cols.append(("best set", 8, "left"))
        room -= 9
    if room >= 12 and not window:
        cols.append(("moveset (primary)", min(ms_w, room), "left"))
    over = sum(c[1] for c in cols) + len(cols) - 1 + 4 - width
    if over > 0:
        cols[2] = ("dive", max(min(NAME_MIN, name_w), name_w - over), "left")
    while len(cols) > 5 and sum(c[1] for c in cols) + len(cols) - 1 + 4 > width:
        cols.pop()
    tb = Table(box=None, padding=(0, 1, 0, 0), show_edge=False, pad_edge=False, header_style=f"bold {theme.FAINT}")
    for name, w, just in cols:
        tb.add_column(name, width=w, justify=just, no_wrap=True, overflow=theme.ELLIP)
    sc_a, sc_w, sc_r, sc_f = gapviews.gap_scale(s, "avg"), gapviews.gap_scale(s, "wins"), gapviews.gap_scale(s, "rank"), gapviews.gap_scale(s, "fit")
    for d in shown:
        g = gaps[d.slug]
        me = d.slug == sel
        r = g["rows"] if g else None
        fl = flags[d.slug]
        # the flag column holds the alarm only ("no page"); "old" is normal mid-bake (not re-dived
        # yet): the date's shade says it (DIM old, VALUE this bake) and the header counts them once
        fg = (theme.G_BAD, theme.RED) if fl == "no page" else (" ", theme.FAINT)
        num = theme.FAINT if fl == "no page" else None                    # out of the gap order: faint

        def tint(st):                                # the selection bar is one colour edge to edge: a
            return st.split(" on ")[0] if me and isinstance(st, str) else st   # top-decile chip loses its bg
        vals = [Text.assemble(((theme.G_SEL if me else " ") + (theme.G_MARK if d.slug in marks else " "), f"bold {theme.ACC_BRIGHT}"),
                              (fg[0], f"bold {fg[1]}")),
                Text(d.league[:1], f"bold {theme.INK if me else theme.league_text(d.league)}"),   # (INK: the teal row)
                # (cut at a hyphen, never to an ellipsis: on a 'not built' row the cells beside it are blank)
                Text(textfmt.cut_at_hyphen(textfmt.short_slug(d.slug), cols[2][1]), f"bold {theme.INK}" if me else theme.VALUE if g else theme.FAINT)]
        if g:
            vals += [Text(spgap.fmt_gap(g, "avg"), num or tint(gapviews.gap_tint(g["avg_gap"], sc_a))).append_text(spgap.alt_mark(g, "avg", d.slug, "row")),
                     Text(spgap.fmt_gap(g, "wins"), num or tint(gapviews.gap_tint(g["wins_gap"], sc_w))).append_text(spgap.alt_mark(g, "wins", d.slug, "row")),
                     Text(spgap.fmt_gap(g, "fit"), num or tint(gapviews.gap_tint(spgap.gap_val(g, "fit"), sc_f, floor=0.05))),   # (fit >= 0.95: faint)
                     Text(r["best"][0], num or theme.VALUE),
                     Text(str(r["best"][1]), num or (theme.FAINT if spgap.rank_noisy(g) else   # (noise: under RANK_NOISE pts)
                                                     tint(gapviews.gap_tint(r["best"][1], sc_r, floor=100)) if r["best"][1] > 100 else theme.DIM)),
                     Text(r["sp1"][0], num or theme.DIM)]
        else:                                        # no summary: one word where the numbers go, not a row of dashes
            vals += [Text("")] * 3 + [summary_word(s, d)] + [Text("")] * 2
        vals.append(Text(f"{d.end:%m-%d}" if d.end else "?", theme.DIM if fl == "old" else theme.VALUE if d.end else theme.FAINT))   # when the blob was written
        if best_set:                                 # the starred later moveset and its avg gap
            vals.append(Text(spgap.fmt_alt(g), f"bold {theme.ACC_BRIGHT}"))
        vals.append(Text(g["moveset"] if g else "", theme.DIM))
        if bar:                                      # (the number still carries the value: the bar is a glance)
            vals.insert(4, gapviews.gap_bar(g["avg_gap"], sc_a[2], 6, d.league) if g and sc_a else Text(""))
        style = (Style(reverse=True) if theme.MONO else Style(bgcolor=theme.SEL_ROW_BG)) if me else None
        if not me and hover == ("row", d.slug) and not theme.MONO:
            style = Style(bgcolor=theme.BAND)
        tb.add_row(*vals[:len(cols)], style=hitmap.hot(style, "row", d.slug))   # a click selects, a double-click focuses
    built = sum(1 for g in gaps.values() if g)
    rng = f"{start + 1}-{start + len(shown)} of {len(dives)}"
    todo = f", {len(dives) - built} summaries to build" if built < len(dives) else ""
    notes = [f"{rng}, sorted by {spgap.SORT_NAMES[order]}{todo}", f"{rng}, by {spgap.SORT_NAMES[order]}{todo}",
             f"{rng}, by {spgap.SORT_NAMES[order]}", rng]
    # whole pieces drop, never cut; the star's key (when a shown row has one) outranks the longer notes
    star = "   * a later moveset gaps more" if any(spgap.alt_of(gaps[d.slug], k) for d in shown for k in ("avg", "wins")) else ""
    note = next((x + star for x in notes if star and len(" dives ") + len(x + star) + 8 <= width), None) or \
        next((x for x in notes if len(" dives ") + len(x) + 8 <= width), rng)
    return widgets.panel("dives", tb, note=note)


def summary_word(s, d):
    """An unsummarised browse row's one word: the chart helper building its blob now (the live glyph),
    queued for the helper (--watch), else not built (print-once builds nothing)."""
    blob = summary.dive_blob(s, d)
    watch = motion.ANIM["watch"] and summary._JOBS["on"]
    if watch and summary._JOBS["cur"] is not None and blob and str(summary._JOBS["cur"]) == str(blob):
        return Text.assemble((f"{theme.LIVE_G} ", f"bold {theme.RUN_BRIGHT}"), ("building", theme.VALUE))
    return Text("queued" if watch else "not built", theme.FAINT)


def browse_header(s, width, ui, refresh_in=None):
    """One line: title, counts by league, summaries built, sort order, and the Great/Ultra note."""
    n_g = sum(d.league == "Great" for d in s["dives"])
    n_u = sum(d.league == "Ultra" for d in s["dives"])
    built = sum(1 for d in s["dives"] if spgap.dive_gap(s, d))
    left = Text(no_wrap=True, overflow=theme.ELLIP)
    left.append(f" {theme.DIAMOND} gopvpsim browse ", f"bold {theme.BAR_BG} on {theme.ACCENT}")
    left.append(f"  {len(s['dives'])} dives ", f"bold {theme.INK}").append("(", theme.FAINT)
    left.append(f"{n_g} Great", f"bold {theme.league_text('Great')}").append(" + ", theme.FAINT).append(f"{n_u} Ultra", f"bold {theme.league_text('Ultra')}")
    left.append(")", theme.FAINT)
    fl = [sitepages.browse_flag(s, d) for d in s["dives"]]
    n_old, n_np = fl.count("old"), fl.count("no page")
    # the rest in whole pieces, as many as fit (never cut inside one)
    stubs = (s.get("probes") or {}).get("sprite_stubs") or ()
    for txt, st in ((f"  {theme.G_WARN} sprite cache: {len(stubs)} stub file{'s' if len(stubs) != 1 else ''} "
                     f"({', '.join(Path(x).name for x in stubs[:2])}{', ...' if len(stubs) > 2 else ''})" if stubs else "", theme.WARN),
                    (f"  {theme.G_WARN} {n_old} from older bakes" if n_old else "", theme.WARN),
                    (f"  {theme.G_BAD} {n_np} with no page (last in the gap order)" if n_np else "", theme.RED),
                    (f"  summaries {built}/{len(s['dives'])}", theme.DIM), (f"  sorted by {spgap.SORT_NAMES[ui.sort]}", theme.DIM),
                    (f"  {theme.G_MARK} {len(ui.marks)} marked" if ui.marks else "", f"bold {theme.ACC_BRIGHT}"),
                    ("   newest blob per species/league/shadow; Great + Ultra only (Master guides write no replay blob)", theme.FAINT),
                    ("   Great + Ultra only (no Master blobs)", theme.FAINT)):
        if txt and len(left.plain) + len(txt) <= width - 1:
            left.append(txt, st)
            if txt.startswith("   newest"):
                break
    return widgets.band(left)


BROWSE_KEYS = [("↑ ↓", "up dn", "move", "previous / next dive in the list (← → and k j too)"),
               ("enter", "enter", "focus", "the chart full screen"),
               ("c", "c", "chart", "chart: avg battle score / matchups won; now {chart}"),
               ("m M", "m M", "moveset", "the chart's next / previous moveset (the gap columns stay on moveset 1)"),
               ("s", "s", "sort", "order: avg gap, wins gap, best spread's SP rank, SP fit, species; now {sort}"),
               ("o", "o", "open", "open the dive's local page (macOS open)"),
               ("x", "x", "mark", "mark / unmark the selected dive; {marks} marked"),
               ("w", "w", "write", "write the marked dives to userdata/dashboard/marks_<stamp>.md"),
               ("g G", "g G", "ends", "first / last row"),
               ("tab", "tab", "flip", "back to the dive you jumped from; again: forth"),
               ("?", "?", "help", "this help (h too); any key closes it"),
               ("q", "q", "quit", "quit (in the focus view: back); esc: back")]


def browse_footer(width, ui, refresh_in):
    """--browse's footer: footer_row's grammar (tight caps, families, hover, the mouse state and the
    refresh countdown on the right) over BROWSE_KEYS."""
    msg = ui.msg if ui.msg and time.time() - ui.msg_at < spgap.MSG_S else None
    return panels.footer_row(refresh_in, width, msg=msg, ui=ui, keys=BROWSE_KEYS, browse=True)


def browse_help(ui, width):
    now = {"chart": summary.CHART_NAMES[ui.chart], "sort": spgap.SORT_NAMES[ui.sort], "marks": len(ui.marks)}
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True, justify="right")
    g.add_column(overflow="fold")
    for uni, asc, _, what in BROWSE_KEYS:
        g.add_row(Text(" ").join(widgets.keycap(x) for x in (asc if theme.ASCII else uni).split()), Text(what.format(**now), theme.DIM))
    notes = Text("avg+ = best average battle score minus SP rank 1's; won+ = most matchups won minus SP rank 1's; "
                 "SP = stat product; moveset 1 (primary) only; queued / not built = no summary yet; "
                 "fit = SP fit (rank correlation of SP order with avg); SP# = the best-avg spread's SP rank (of tied "
                 "averages, the best rank; sorted by it, a gap under 1.0 pt goes last); * = a later moveset gaps more. "
                 "--browse alone prints the sorted table once; --select SLUG adds one chart.", f"italic {theme.FAINT}")
    return widgets.panel("keys (browse)", Group(g, Text(""), notes), solid=True, note="any key to go back")


BROWSE_CARD_H = 50                                   # --browse: the selected panel's SP gap card on a body this tall
BROWSE_IDENT_H = 36                                  # (and its identity card on one this tall; else their text lines)


def browse_selected(s, d, width, ui, body_h=99):
    """--browse's selected-dive panel, one frame: the identity card (sprite slot, name, marks, type
    and league chips, the blob's date, the moves, the avg-gap-by-moveset strip that explains the
    table's '*'; each moveset cell a click target) and the SP gap card (gap_card) under it; on a
    short body (or --ascii / narrow) the plain name line and gap_rows' text lines. The compare key
    sits in the top border; the panel title names the dive."""
    iw = width - 4
    ident = details.ident_rows(s, d, iw, 99, ui, browse=True) if body_h >= BROWSE_IDENT_H else []   # (else the title names it)
    card = gapviews.gap_card(s, d, iw, 99) if body_h >= BROWSE_CARD_H else None
    rows = ident + (card if card is not None else gapviews.gap_rows(s, d, iw))
    keys = Text.assemble(widgets.keycap("p", solid=False), (" compare", theme.FAINT))
    return Panel(Group(*rows), title=widgets.border_title(textfmt.short_slug(d.slug), width, keys), title_align="left", box=theme.BOX,
                 border_style=theme.BORDER, padding=(0, 1))


def top_spreads_rows(sm, mi, kind, width, n):
    """--browse's top-spreads table for moveset mi: a section rule, a header and n - 2 spreads, best
    first by the chart's measure (kind 1: avg battle score, 2: matchups won; ties broken by SP rank,
    as tie_safe does), each with its IVs, level, CP, SP rank, avg, its gap to SP rank 1 and matchups
    won. Tied rows share an '=k' place (never one of several tied spreads as "the" best); the three
    chart markers sit beside their rows. From the cached summary arrays only (no blob load). An
    older summary (no IVs array): the IVs / level / CP columns go and the rule says why. [] when
    n < 3."""
    import numpy as np
    A = sm["arrays"]
    ivs = A.get(f"ivs{mi}")
    if n < 3:
        return []
    summary.tie_safe(sm)
    ms = sm["movesets"][mi]
    avg, wins, rank = (np.asarray(A[f"{k}{mi}"]) for k in ("avg", "wins", "rank"))
    key = avg if kind == 1 else wins
    order = np.lexsort((rank, -avg, -key.astype(float)))[:n - 2]     # (the measure, then avg, then SP rank)
    sp1 = ms["sp1"]
    style = plots._hl_style()
    marks = {}
    for k_, _ in plots.HL:
        marks.setdefault(int(ms[k_]), style[k_])
    tot = sm["n_scen"] * sm["n_opp"]
    # narrow: whole columns go (CP, then the level, then the SP rank), never a row cut to an ellipsis
    full = 6 + (21 if ivs is not None else 0) + 6 + 8 + 9 + 7
    drop = set()
    for c, w in (("CP", 6), ("lvl", 6), ("SP#", 6)):
        if full <= width or (c != "SP#" and ivs is None):
            continue
        drop.add(c)
        full -= w
    head = Text(f"{'':>4} {'':1}" + (f" {'IVs':<8}" if ivs is not None else "") +
                (f"  {'lvl':>4}" if ivs is not None and "lvl" not in drop else "") +
                (f"  {'CP':>4}" if ivs is not None and "CP" not in drop else "") +
                (f"  {'SP#':>4}" if "SP#" not in drop else "") + f"  {'avg':>6}  {'vs SP#1':>7}  {'won':>5}",
                f"bold {theme.FAINT}", no_wrap=True)
    rows = []
    for k in order:
        k = int(k)
        place = int((key > key[k]).sum()) + 1                       # competition ranking: ties share a place
        tied = int((key == key[k]).sum()) > 1
        g, col = marks.get(k, (" ", None))
        # (of the printed averages: a row's gap is its printed avg less SP rank 1's, to the 0.1)
        dv = round(float(avg[k]), 1) - round(float(avg[sp1]), 1) if kind == 1 else int(wins[k]) - int(wins[sp1])
        r = Text(no_wrap=True, overflow="crop")
        r.append(f"{('=' if tied else '') + str(place):>4} ", theme.DIM if tied else theme.FAINT)
        r.append(g, None if theme.MONO or col is None else f"bold {col}")
        if ivs is not None:
            a_, d_, s_, lvl, cp = (float(x) for x in ivs[k][:5])
            r.append(f" {f'{a_:.0f}/{d_:.0f}/{s_:.0f}':<8}", f"bold {theme.INK}" if k == sp1 else theme.VALUE)
            if "lvl" not in drop:
                r.append(f"  {lvl:>4g}", theme.DIM)
            if "CP" not in drop:
                r.append(f"  {cp:>4.0f}", theme.DIM)
        if "SP#" not in drop:
            r.append(f"  {int(rank[k]):>4}", theme.DIM)
        r.append(f"  {float(avg[k]):>6.1f}", theme.VALUE if kind == 1 else theme.DIM)
        r.append(f"  {(f'{dv:+.1f}' if kind == 1 else f'{dv:+d}'):>7}", theme.OK if dv > 0 else theme.FAINT)
        r.append(f"  {int(wins[k]):>5}", theme.VALUE if kind == 2 else theme.DIM)
        rows.append(r)
    what = "avg" if kind == 1 else "matchups won"
    cnt = f"{len(rows)} of {len(key):,}"
    old = "IVs come with a newer summary   " if ivs is None else ""
    out = [widgets.section_rule_fit(f"top spreads by {what}", width, old + cnt + (f"   won of {tot}" if kind == 2 else ""),
                            old + cnt, cnt), head] + rows
    return [widgets.fit_spans(x, width) for x in out]


def browse_pane(s, d, width, height, ui):
    """--browse --watch's right pane, one frame exactly height x width, zones divided by section
    rules (no box in a box): the identity (the sprite only when cached, else its text lines), the
    chart (plot rows capped at about half its columns: the aspect the bake view draws it at), the SP
    gap card, and the top-spreads table taking the rows left (4096 spreads: it never runs short).
    The top border names the dive and carries the chart / moveset / compare keys."""
    iw, ih = width - 4, height - 2
    kind, mi = ui.chart, ui.ms
    keys = plots.chart_keys(kind).append(" ").append_text(Text.assemble(widgets.keycap("p", solid=False), (" compare", theme.FAINT)))
    stt, sm = summary.chart_state(s, d)
    ok = stt == "ok"
    if ok:
        mi %= len(sm["movesets"])
        summary.tie_safe(sm)
    chart_min = summary.CHART_MIN[1] + 3                                # (a plot, its rule and key lines)
    idn = details.ident_rows(s, d, iw, 99, ui, browse=True) if ih >= 24 else []
    card = gapviews.gap_card(s, d, iw, 99) if ok else None
    if card is not None and ih - len(idn) - 1 - len(card) < chart_min:   # (short: the plot before the card)
        card = None
    with_card = card is not None and mi == 0                    # (the card is the primary moveset's)
    rows = list(idn)
    nms = len(sm["movesets"]) if ok else 0
    rule = widgets.section_rule_fit(f"chart {kind}/2: {summary.CHART_NAMES[kind]}", iw, f"moveset {mi + 1}/{nms}" if ok else "")
    fixed = len(rows) + 1 + (len(card) if card else 0)
    room = ih - fixed                                           # the chart and the top spreads share it
    if ok:
        sub_n = 1 if with_card else 2
        leg_n = 1 if with_card else len(plots.chart_legend(sm, mi, iw, True))
        ph = max(summary.CHART_MIN[1], (iw - 8) // 2)                    # plot rows <= plot columns // 2 (y labels ~7)
        ch = min(room, ph + 1 + sub_n + leg_n)
        if room - ch < 3:                                       # too few rows for the table: the chart keeps them
            ch = room
        top = top_spreads_rows(sm, mi, kind, iw, room - ch)
        ch = room - len(top)                                    # (fewer spreads than rows: the chart takes the rest)
        n0 = set(hitmap._FRAME["scatter"])
        body = plots.chart_body(sm, mi, kind, iw, ch, plots.chart_opts(ui, d, sm, mi, kind), with_card)
        for k_, geo in hitmap._FRAME["scatter"].items():               # (the plot's dive, for a click / drag on it)
            if k_ not in n0:
                geo["slug"] = d.slug
        rows += [rule] + body + (card or []) + top
    else:                                                       # loading / missing / error: the empty plot, why
        msg, _, hint = (sm if isinstance(sm, str) else "no chart").partition("\n")
        rows += [rule] + plots.chart_skeleton(iw, room, msg, hint, pulse=stt == "loading")
    for r in rows:
        r.no_wrap, r.overflow = True, theme.ELLIP
    return Panel(Group(*rows[:ih]), title=widgets.border_title(textfmt.short_slug(d.slug), width, keys), title_align="left", box=theme.BOX,
                 border_style=theme.BORDER, padding=(0, 1), height=height)


def render_browse(s, console, ui, refresh_in=None, fit=None):
    """--browse: header, [table | the selected dive's chart], footer (watch). Print-once (fit off
    and not watching): the whole sorted table, then the selected dive's chart if any."""
    W, H = console.width, console.height
    watch = refresh_in is not None
    if fit is None:
        fit = console.is_terminal or bool(os.environ.get("LINES"))
    head = browse_header(s, W, ui, refresh_in)
    d = ordering.browse_shown(s, ui)
    sel = d.slug if d else None
    foot = [browse_footer(W, ui, refresh_in)] if watch else []
    if ui.helping:
        return Group(head, browse_help(ui, W))
    if not watch and not fit:
        parts = [head, browse_table(s, W, 0, sel, ui.sort, ui.marks, window=False)]
        if ui.sel and d is not None:
            parts.append(details.chart_panel(s, d, W, 30, ui.chart, ui.ms, times=False) or Text(""))
            parts.append(browse_selected(s, d, W, ui))
        return Group(*parts)
    if not watch:                                    # print-once at a forced height (--height): the same page,
        rest = []                                    # the table cut to the rows left over (its note says which)
        if ui.sel and d is not None:
            gr = browse_selected(s, d, W, ui, H)
            n_gr = len(console.render_lines(gr, console.options.update(height=None)))
            ch = min(30, H - 1 - n_gr - 4)           # (the table keeps its header and one row)
            if ch >= summary.CHART_MIN[1] + 3:
                rest = [details.chart_panel(s, d, W, ch, ui.chart, ui.ms, times=False) or Text(""), gr]
        used = len(console.render_lines(Group(head, *rest), console.options.update(height=None)))
        g = Group(head, browse_table(s, W, max(1, H - used - 3), sel, ui.sort, ui.marks, window=False), *rest)
        return g if layout._fits(console, g, H) else frames.Crop(g, H)
    body_h = max(8, H - 1 - len(foot))
    # --watch: the table and the chart are kept as rendered lines across frames (_xblock): a row
    # hover redraws the table only, a plot hover the chart only, a tick-less frame neither. Measured
    # at 190x88 on 151 blobs, load 15-18, key + frame, median ms: j 28 (was ~80), unchanged frame 7
    # (was 67), plot hover 21, row hover 26.
    xc = layout._xcache(s, console, ui, refresh_in, False, "browse", None)
    if ui.focus and d is not None:
        cp = layout._xblock(xc, console, "sel:browse", ui, lambda: details.chart_panel(s, d, W, body_h, ui.chart, ui.ms, times=False, ui=ui)
                     or Text(""))
        return Group(head, cp, *foot)
    # the table at its width (no moveset column: the chart's title has it), the chart the rest and
    # at least half the screen
    # (the right pane needs ~84 columns: the top-spreads table and a plot; the table keeps its gap bar)
    tw = min(browse_table_width(s), W - max(summary.CHART_MIN[0] + 4, min(84, W // 2), W * 2 // 5)) if W >= 110 else W
    row_hover = ui.hover if ui.hover and ui.hover[0] == "row" else None

    def build_left():
        if d is None or tw != W:                     # side by side: the table has the whole left column
            return browse_table(s, tw, max(1, body_h - 3), sel, ui.sort, ui.marks, hover=row_hover)
        det = browse_selected(s, d, tw, ui, body_h)
        det_h = len(console.render_lines(det, console.options.update(width=tw, height=None)))
        tbl = browse_table(s, tw, max(1, body_h - 3 - det_h), sel, ui.sort, ui.marks, hover=row_hover)
        return Group(tbl, det)
    left = layout._xblock(xc, console, "browse:table", ui, build_left, (sel, ui.sort, ui.marks, tw, body_h, row_hover, ui.ms, ui.chart),
                   width=tw)

    def n_left():
        return left._h if isinstance(left, layout.Pre) else len(console.render_lines(left, console.options.update(width=tw, height=None)))

    def aside():
        """chart_panel's bare / card for the selected panel on screen with it (browse_selected)."""
        st, sm = summary.chart_state(s, d)
        bare = body_h >= BROWSE_IDENT_H and bool(details.ident_rows(s, d, tw - 4, 99, ui, browse=True))
        card = st == "ok" and body_h >= BROWSE_CARD_H and ui.ms % len(sm["movesets"]) == 0 and \
            gapviews.gap_card(s, d, tw - 4, 99) is not None
        return {"bare": bare, "card": card}
    if tw == W:                                      # narrow: the table, then the chart under it if rows are left
        rows = [left]
        used = n_left()
        if d is not None and body_h - used >= summary.CHART_MIN[1] + 3:
            rows.append(layout._xblock(xc, console, "sel:browse", ui, lambda: details.chart_panel(s, d, W, body_h - used, ui.chart, ui.ms,
                                                                                    times=False, **aside()) or Text("")))
        return Group(head, *rows, *foot)
    # the right pane: identity, chart, SP gap card and top spreads in one frame (browse_pane)
    cp = layout._xblock(xc, console, "sel:browse", ui, lambda: browse_pane(s, d, W - tw, body_h, ui),
                 width=W - tw) if d is not None else Text("")
    g = Table.grid(expand=True, padding=0)
    g.add_column(width=tw)
    g.add_column(width=W - tw)
    pad = [Text("")] * max(0, body_h - n_left())
    g.add_row(Group(left, *pad), cp)
    return Group(head, frames.Crop(frames.Fused(g, [tw - 1]), body_h), *foot)
