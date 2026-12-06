"""The selected-dive block: details column, identity card, chart slot, Master guide cells."""
import dataclasses
import os
import re
import time
from datetime import timedelta
from pathlib import Path

from rich.cells import cell_len
from rich.console import Group
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import textfmt, logparse, theme, motion, hitmap, widgets, frames, snapshot, pokedata, summary, spgap, sitepages, plots, compare, ledstrip, panels, gapviews


def chart_panel(s, d, width, height, kind=1, mi=0, title="chart", times=True, ui=None, bare=False, card=False):
    """The dive's chart in a panel exactly height x width, or None when the dive has no chart
    (still running, waiting, failed): the caller shows something else. times: the dive's time
    lines under a missing chart (False when a details column beside it shows them). ui (--watch):
    the zoom, a clicked cell, a flashing marker, the crosshair (chart_opts). bare: the identity card
    beside it names the species and the moves (no title row: 'moveset k/n' goes in the border).
    card: the SP gap card for this moveset is beside it (chart_body: the one-line key)."""
    stt, x = summary.chart_state(s, d)
    if stt == "none":
        return None
    inner_w, inner_h = width - 4, height - 2
    head = Text.assemble((textfmt.short_slug(d.slug), f"bold {theme.INK}"), (f"  [{d.idx}/{s['n_total']}]  ", theme.DIM), no_wrap=True, overflow=theme.ELLIP)
    keys = plots.chart_keys(kind)
    if stt != "ok":
        msg, _, hint = x.partition("\n")
        tl = [panels.dive_time_line(d, s), panels.vs_last_line(d, s, new=False)] if times else []
        if stt in ("loading", "missing") and inner_w >= summary.CHART_MIN[0] and inner_h - 1 - len(tl) >= summary.CHART_MIN[1]:
            # the plot's empty frame (axes, grid) with the message in it: the data then arrives into
            # the same frame, no layout jump. Not a plot: no hit targets, no geometry in _FRAME.
            rows = [head] + plots.chart_skeleton(inner_w, inner_h - 1 - len(tl), msg, hint, pulse=stt == "loading") + tl
            for r in rows:
                r.no_wrap, r.overflow = True, theme.ELLIP
            return plots.keyed_panel(f"{title}: {summary.CHART_NAMES[kind]}", Group(*rows[:max(1, inner_h)]), width, keys, height=height)
        rows = widgets.wrap_spans(head.append(msg, theme.FAINT if stt != "error" else f"bold {theme.RED}"), inner_w)   # (prose: wrapped,
        if hint:                                                                                   # never cut)
            rows += widgets.wrap_spans(Text(hint, theme.FAINT), inner_w)
        rows += tl
        for r in rows:
            r.no_wrap, r.overflow = True, theme.ELLIP
        return plots.keyed_panel(f"{title}: {summary.CHART_NAMES[kind]}", Group(*rows[:max(1, inner_h)]), width, keys, height=height)
    n0 = set(hitmap._FRAME["scatter"])
    top = [] if bare else [hitmap.tag(plots.chart_title(x, mi, kind, inner_w, bare), "charttitle", d.slug)]
    body = top + plots.chart_body(x, mi, kind, inner_w, inner_h - len(top), plots.chart_opts(ui, d, x, mi, kind), card)
    for k_, geo in hitmap._FRAME["scatter"].items():       # (the plot's dive, for a click / drag on it)
        if k_ not in n0:
            geo["slug"] = d.slug
    if (inner_w < summary.CHART_MIN[0] or inner_h - 1 < summary.CHART_MIN[1]) and times:
        # numbers only: the blank rows under them take the dive's times instead
        used = max(i for i, r in enumerate(body) if r.plain.strip()) + 1
        extra = [Text(""), panels.dive_time_line(d, s), panels.vs_last_line(d, s, new=False)]
        if used + len(extra) <= inner_h:
            body[used:used + len(extra)] = extra
    dr = motion.fx("draw") if motion._FX else None
    if dr is not None and dr[1] == d.slug:          # motion: a newly selected dive's chart draws itself in
        body = body[:1] + motion.reveal(body[1:], motion.ease_out(dr[0]))
    for r in body:
        r.no_wrap, r.overflow = True, theme.ELLIP
    took = f"  {textfmt.fmt_secs(snapshot.dive_secs(d))}" if d.minutes is not None and times else ""   # (details beside: its "took")
    ttl = f"{title} {kind}/2: {summary.CHART_NAMES[kind]}"
    msn = f" {theme.DOT} moveset {mi % len(x['movesets']) + 1}/{len(x['movesets'])}" if bare else ""   # (no title row)
    # whole pieces drop (the duration first: the table shows it; then the key caps), never cut
    sl = textfmt.short_slug(d.slug)
    tries = [(f"{sl}{msn}{took}", keys), (f"{sl}{msn}", keys), (f"{sl}{msn}", None), (sl, None), ("", None)]
    # (the top border: "╭─ " + " title " + " note " + " " + at least one "─" + "╮": 10 cells around them;
    # the keys: border_title's 3 cells of rule before them)
    kw = keys.cell_len + 3
    nt, k = next(((x, kk) for x, kk in tries if len(ttl) + len(x) + 10 + (kw if kk is not None else 0) <= width or not x))
    note = hitmap.tag(Text(f" {nt} ", f"italic {theme.FAINT}"), "charttitle", d.slug) if nt else ""   # (double-click: the page)
    return plots.keyed_panel(ttl, Group(*body[:inner_h]), width, k, note, height=height)


QUEUE_SPAN = 4                   # a waiting dive's block lists this many queued dives either side of it


def details_head(s, d):
    """The details' plain first row: [i/N], the dive, its league and state (the identity card's
    place on a narrow / ascii screen)."""
    return Text.assemble((f"[{d.idx}/{s['n_total']}] ", theme.DIM), (textfmt.short_slug(d.slug), f"bold {theme.INK}"),
                         (f"  {d.league}", f"bold {theme.league_text(d.league)}"), "  ", ledstrip.dive_state_text(d, s))


def dive_details(s, d, width, room, span=QUEUE_SPAN, gap=True, rwidth=None):
    """(left rows, right rows) about one dive for the selected-dive block: its state, time
    against the prediction and the last cold bake, heavy flag, pages / MB, its place in the queue
    (waiting), its failure, where its time went, Phase 1; right: the queue around a waiting dive,
    else its milestones (newest `room` of them). gap=False: without the SP-gap rows (dive_chart_slot
    puts them with the other gameplay rows, above these); a finished dive's bake rows then open
    with a 'time' rule carrying its 'took'. Each section opens with a section_rule (no blank row:
    the rule is the separator). rwidth: the right column's width (default width)."""
    rwidth = rwidth or width
    ruled = not gap and d.state == "done" and d.minutes is not None
    if ruled:                                        # the dive's one duration, on its section's rule
        rest = panels.dive_time_line(d, s, took=False)
        rows = [details_head(s, d), widgets.section_rule("time", width, f"took {textfmt.fmt_secs(snapshot.dive_secs(d))}")] + \
            ([rest] if rest.plain else []) + [panels.vs_last_line(d, s, new=False)]
    else:
        rows = [details_head(s, d), panels.dive_time_line(d, s), panels.vs_last_line(d, s, new=False)]
    if snapshot.warn_notes(d):                                # a known-benign warning: a note, not a warning
        rows.append(Text("note: " + "; ".join(snapshot.warn_notes(d)), f"italic {theme.DIM}"))
    if gap and d.state == "done" and summary.chart_state(s, d)[0] != "none":
        rows += gapviews.gap_rows(s, d, width)
    hx = ledstrip.heavy_x(d, s)
    if hx:
        ref = ledstrip.league_ref(s).get(d.league)
        rows.append(Text(f"heavy: {hx:.1f}x the {d.league} median ({textfmt.fmt_min(ref)}){' predicted' if d.state != 'done' else ''}",
                         f"bold {theme.league_text(d.league)}"))
    if d.state in ("done", "failed") and (d.pages or d.rates or d.phase2):
        out = Text()
        if d.phase2:
            out.append(f"{d.phase2[1]} moveset{'s' if d.phase2[1] != 1 else ''}", theme.VALUE)
        if d.pages:
            out.append(("   " if out.plain else "") + f"{len(d.pages)} page{'s' if len(d.pages) != 1 else ''}, "
                       f"{sum(p[1] for p in d.pages):,.0f} MB HTML", theme.VALUE)
        if d.rates:
            out.append(("   " if out.plain else "") + f"peak {textfmt.fmt_rate(max(d.rates))} sims/s", theme.DIM)
        rows.append(out)
    right = []
    if d.state == "waiting":
        t = s["thr"]
        sched = t.get("schedule") or []
        k = next((i for i, x in enumerate(sched) if x[0] is d), None)
        ahead = sum(1 for x in s["dives"] if x.state == "waiting" and (x.idx or 0) < (d.idx or 0)) + (s["live"] is not None)
        q = Text(f"{ahead} dive{'s' if ahead != 1 else ''} ahead", theme.VALUE)
        if k is not None:
            _, start, mins, _ = sched[k]
            q.append("   starts ", theme.FAINT).append(f"~{textfmt.fmt_when(start, s['now'])}", f"bold {theme.ACC_BRIGHT}")
            q.append("   ends ", theme.FAINT).append(f"~{textfmt.fmt_when(start + timedelta(minutes=mins), s['now'])}", theme.VALUE)
        else:
            q.append("   no start time yet (the ETA model needs a finished dive)", theme.FAINT)
        rows.append(q)
        if k is not None and room >= 3:
            # up to span dives either side, fewer when the block is short: a fixed list, so the
            # block's own height (text_slot_h) does not shrink it
            n = min(2 * span + 1, room - 1)
            a = max(0, min(k - span, len(sched) - n))
            a = min(a, k)
            right = [widgets.section_rule("queue", rwidth, "predicted start, duration, basis")]
            ref = ledstrip.league_ref(s)
            for x, st_, m_, src in sched[a:a + n]:
                me = x is d
                right.append(Text.assemble((f"{theme.G_SEL if me else ' '}{x.idx:>4} ", f"bold {theme.ACC_BRIGHT}" if me else theme.FAINT),
                                           (f"{textfmt.short_slug(x.slug):<26} ", f"bold {theme.INK}" if me else theme.VALUE),
                                           (f"{textfmt.fmt_when(st_, s['now']):>6}  ", theme.FAINT), (f"{'~' + snapshot.pred_shown(x, s):>7}  ", theme.VALUE),
                                           ("hist" if src.startswith("last cold") else "mean" if "mean" in src else "est", theme.FAINT),
                                           (f"  {theme.G_HEAVY} heavy" if ledstrip.heavy_x(x, s, ref) else "", f"bold {theme.league_text(x.league)}")))
    if d.state == "failed":
        rows.append(Text(f"{theme.G_BAD} exit code {d.exit_code}" + ("" if d.traceback else "  (no traceback in the log)"), f"bold {theme.RED}"))
        for x in (d.traceback or [])[-4:]:
            rows.append(Text(x, f"bold {theme.RED}" if logparse.ERROR_LINE.match(x) else theme.FAINT))
    parts = snapshot.breakdown(d, s["now"]) if d.stages else {}
    took = snapshot.dive_secs(d) if d.state == "done" else None
    if parts and took is not None:                   # one duration per dive on screen: its "took"; time the stage
        rest = took - sum(parts.values())            # marks do not cover (before the first) is "other"
        if rest >= 1:
            parts["other"] = parts.get("other", 0.0) + rest
    if parts:                                        # (ruled: under the time rule already; a finished dive's
        if not ruled:                                # duration is its "took", above: once; the sleep: on the time line)
            rows.append(widgets.section_rule("time", width, "" if took is not None else
                                     f"{textfmt.fmt_secs(sum(parts.values()))} so far" if d.state == "running" else
                                     textfmt.fmt_secs(sum(parts.values()))))
        rows.append(panels.stack_bar(parts, width))
        rows += panels.bucket_legend(parts, width)
    sc = [] if s["live"] is d else panels.screening_rows(d, width)        # the now panel already shows the live dive's
    rows += sc
    if not right:
        mil = panels.milestone_rows(d, s["now"])
        if mil and room >= 2:
            right = [mil_head(max(0, len(mil) - (room - 1)), rwidth)]
            for ts, dur, label, cur in mil[-(room - 1):]:
                right.append(Text.assemble((f"{ts:%H:%M:%S} ", theme.FAINT), (f"{textfmt.fmt_dur(dur) if dur is not None else '':>6}  ", f"bold {theme.RUN_BRIGHT}" if cur else theme.DIM),
                                           (panels.short_label(label, rwidth - 17), theme.RUN_BRIGHT if cur else theme.VALUE)))
    # a narrow column (120 x 40) wraps between whole phrases: the state / time / last-cold lines kept
    # their key figures only up to an ellipsis ("done…", "~4m00s…", "→ 2m48s…")
    rows = [x for r in rows for x in widgets.wrap_spans(r, width)]
    right = [widgets.fit_spans(r, width, free_tail=d.state != "waiting") for r in right]   # milestones: the label is cut
    for r in rows + right:
        r.no_wrap, r.overflow = True, theme.ELLIP
    return rows, right


def mil_head(n_cut, width=60):
    """The milestones' section rule; n_cut: the oldest left out for room, said ("+8 earlier") so the
    list never reads as complete when it is not (the column hint drops first when narrow)."""
    more = f"+{n_cut} earlier" if n_cut else ""
    return widgets.section_rule_fit("milestones", width, (f"{more} {theme.DOT} " if more else "") + "start, time to the next", more)


def guide_rows(s, i, width, n):
    """Up to n rows: the Master guides around the i-th in the pool's order, each done (its time),
    FAILED, running or waiting; then the log's tail when rows are left."""
    ml = s.get("ml") or {}
    pool = ml.get("pool") or []
    items = {it[0]: it for it in ml.get("items", [])}
    total = max(len(pool), ml.get("n") or 0, max(items, default=0))
    out = []
    if n >= 3 and total:
        gs = snapshot.guide_secs(ml)
        m = min(n - 1, total)
        a = max(1, min(i - m // 2, total - m + 1))
        out.append(widgets.section_rule("guides", width, "in the pool's order"))
        nxt = max(items, default=0) + 1 if ml.get("state") == "running" else None
        for j in range(a, a + m):
            it = items.get(j)
            name = it[3] if it else pool[j - 1] if j <= len(pool) else "?"
            me = j == i
            t = Text.assemble((f"{theme.G_SEL if me else ' '}{j:>4} ", f"bold {theme.ACC_BRIGHT}" if me else theme.FAINT),
                              (f"{name[:24]:<24} ", f"bold {theme.INK}" if me else theme.VALUE))
            if it:
                sec, exact = gs.get(j, (it[4] * 60, False))
                t.append(f"{theme.G_OK} {textfmt.fmt_dur(sec) if exact else f'~{it[4]:.1f} min'}" if it[2] else f"{theme.G_BAD} FAILED",
                         theme.OK if it[2] else f"bold {theme.RED}")
            elif j == nxt:
                t.append(f"{theme.LIVE_G} running", f"bold {theme.RUN_BRIGHT}")
            else:
                t.append(f"{theme.SOCKET} waiting", theme.FAINT)
            out.append(t)
    if n - len(out) >= 2:
        out += tail_rows(s, width, n - len(out))
    for x in out:
        x.no_wrap, x.overflow = True, "crop"
    return out[:n]


def guide_slot(s, i, width, height):
    """A Master League cell: the i-th ML IV guide's state and time (exactly height x width)."""
    ml = s.get("ml") or {}
    n = ml.get("n")
    item = next((it for it in ml.get("items", []) if it[0] == i), None)
    gs = snapshot.guide_secs(ml)
    head = Text.assemble(("Master", f"bold {theme.league_text('Master')}"), (f" guide {i}/{n or '?'}", f"bold {theme.INK}"))
    pool = ml.get("pool") or []
    if item:                                         # the species: as the log named it, else the pool file's i-th
        head.append(f"  {item[3]}", f"bold {theme.VALUE}")
    elif 0 < i <= len(pool):
        head.append(f"  {pool[i - 1]}", f"bold {theme.VALUE}").append("  (the pool file's order)", theme.FAINT)
    rows = [head]
    if item:
        sec, exact = gs.get(i, (item[4] * 60, False))
        # a 0.1-min figure is rounded: "0.0 min" is under 3 s, never "0s"
        took = textfmt.fmt_dur(sec) if exact else ("under 3s" if item[4] < 0.05 else f"~{item[4]:.1f} min")
        rows.append(Text(f"{theme.G_OK} {item[3]}: done in {took}", theme.OK) if item[2] else Text(f"{theme.G_BAD} {item[3]}: FAILED after {took}", f"bold {theme.RED}"))
        if not exact:
            rows.append(Text("(from the 0.1-min [n/N] figure: no timing line for every guide)", theme.FAINT))
    elif ml.get("state") == "running" and i == max((it[0] for it in ml.get("items", [])), default=0) + 1:
        rows.append(Text(f"{theme.LIVE_G} running (guides finish one at a time; the log names a guide when it ends)", f"bold {theme.RUN_BRIGHT}"))
    elif ml.get("not_run"):
        rows.append(Text(f"not run (chain {ml.get('chain_result')} before the ML step)", theme.FAINT))
    else:
        rows.append(Text(f"{theme.SOCKET} waiting", theme.FAINT))
    if ml.get("mean_s") is not None:
        rows.append(Text(f"mean of {ml['done']} finished guides {textfmt.fmt_dur(ml['mean_s'])}", theme.VALUE))
    if ml.get("cache"):
        rows.append(Text(f"sweep cache so far: {panels.cache_pct(*ml['cache'])}", theme.DIM))
    if ml.get("total"):
        sec, ng, hit, tot = ml["total"]
        rows.append(Text(f"ML timing: {textfmt.fmt_dur(sec)} for {ng} guides, {panels.cache_pct(hit, tot)}", theme.VALUE))
    rows.append(panels.ml_eta_text(s))
    rows = [x for r in rows for x in widgets.wrap_spans(r, width - 4)]
    rows = rows[:height - 2] + guide_rows(s, i, width - 4, height - 2 - len(rows))   # (spare rows: its neighbours)
    return widgets.panel("selected guide", Group(*rows[:max(1, height - 2)]), note="Master League IV guide", height=height)


def cell_rows(s, d, ui, width, room):
    """A clicked chart cell's spreads (ui.cell) for the details column: the heading, then each
    spread's IVs, SP rank, average and matchups won, best average first, up to `room` - 2 of them
    and "+N more"; each a hit target ('spread', index): a click opens the comparison popup."""
    import numpy as np
    if not ui or not ui.cell or ui.cell[0] != d.slug:
        return []
    st, sm = summary.chart_state(s, d)
    if st != "ok":
        return []
    _, mi, kind, r, c, idx = ui.cell
    mi %= len(sm["movesets"])
    A = sm["arrays"]
    if not idx:
        return []
    idx = sorted(idx, key=lambda k: -float(A[f"avg{mi}"][k]))
    ivs = A.get(f"ivs{mi}")
    ms = sm["movesets"][mi]
    tot = sm["n_scen"] * sm["n_opp"]
    what = "slayer IVs" if r == -1 else "clicked cell"            # (-1: the slayer legend entry's list)
    out = [Text.assemble((f"{what}: {len(idx)} spread{'s' if len(idx) != 1 else ''}", f"bold {theme.ACCENT}"),
                         ("   click one: compare with SP rank 1   esc: clear", theme.FAINT))]
    # (a summary without the IVs: a note says why the other spreads have no IVs, wrapped: never cut)
    note = [] if ivs is not None else widgets.wrap_spans(Text("(IVs of other spreads come with a newer summary: p or a click "
                                                      "rebuilds it)", f"italic {theme.FAINT}"), width)
    n = max(1, min(8, room - 2 - len(note)))
    for k in idx[:n if len(idx) <= n else n - 1]:
        lab = summary.iv_label(ivs[k]) if ivs is not None else ms["labels"].get(str(k), f"spread #{k}")
        hl = " ".join(nm for key, nm in plots.HL if ms[key] == k)
        out.append(hitmap.tag(Text.assemble((f"{lab:<15}", f"bold {theme.INK}"), (f"  SP#{int(A[f'rank{mi}'][k]):<5}", theme.DIM),
                                     (f" avg {float(A[f'avg{mi}'][k]):.1f}", theme.VALUE), (f"  won {int(A[f'wins{mi}'][k])}/{tot}", theme.DIM),
                                     (f"  {hl}" if hl else "", f"bold {theme.ACC_BRIGHT}")), "spread", int(k)))
    if len(idx) > n:
        out.append(Text(f"+{len(idx) - (n - 1)} more", theme.FAINT))
    for x in out:
        x.no_wrap, x.overflow = True, theme.ELLIP
    return out + note


_OLDER = {"key": None, "map": {}}                    # the replay dir's newest blob per page slug (listed once a minute)


def older_summary(s, d, load=False):
    """(blob path, its date) of a waiting dive's newest blob from an older bake whose chart summary
    is built (its last finished page's chart), or None. The summary is read only when load (print-
    once; --watch reads it on an idle tick: prefetch), else used only when already in memory."""
    if d is None or d.state != "waiting":
        return None
    rd = Path(s["root"]) / "userdata" / "replay"
    key = (str(rd), int(time.time() // 60))
    if _OLDER["key"] != key:
        m_ = {}
        try:
            names = sorted(os.listdir(rd))
        except OSError:
            names = []
        for name in names:
            m = pokedata.BLOB_NAME.match(name)
            if m:
                m_[pokedata.file_slug(m[3], m[4], bool(m[5]))] = (rd / name, logparse.stamp_dt(f"{m[1]}_{m[2]}"))
        _OLDER.update(key=key, map=m_)
    hit = _OLDER["map"].get(d.slug)
    if hit is None:
        return None
    sp = summary.summary_path(hit[0])
    if not load and str(sp) not in summary._SUMS:
        return None
    sm = summary.load_summary(hit[0])
    return hit if sm is not None and not sm.get("error") and sm.get("movesets") else None


def rank_rows(s, d, width, n):
    """Up to n rows: where the dive's time (took; else its ~prediction) lands among the finished
    dives of its league (of every league when its own has fewer than the rows), longest first,
    the window centred on it: the league histogram zoomed on its bin, as a ranked list."""
    done = [x for x in s["dives"] if x.state == "done" and x.minutes is not None and x is not d]
    same = [x for x in done if x.league == d.league]
    pool = same if len(same) >= min(n - 1, len(done)) else done
    if n < 3 or not pool:
        return []
    mine = snapshot.dive_secs(d) if d.state == "done" else snapshot.pred_secs(d, s)[0]
    items = [(snapshot.dive_secs(x), x) for x in pool] + ([(mine, d)] if mine is not None else [])
    items.sort(key=lambda it: -it[0])
    k = next((i for i, it in enumerate(items) if it[1] is d), 0)
    m = n - 1
    a = max(0, min(k - m // 2, len(items) - m))
    top = items[0][0] or 1
    what = f"{len(pool)} finished {d.league if pool is same else ''}".replace("  ", " ").strip() + " dives, longest first"
    out = [widgets.section_rule_fit("by duration", width, what, f"{len(pool)} finished")]
    bw = width - 42
    for sec, x in items[a:a + m]:
        me = x is d
        est = me and d.state != "done"
        t = Text.assemble((f"{theme.G_SEL if me else ' '}{x.idx:>4} ", f"bold {theme.ACC_BRIGHT}" if me else theme.FAINT),
                          (f"{textfmt.short_slug(x.slug)[:24]:<24} ", f"bold {theme.INK}" if me else theme.VALUE),
                          (f"{('~' if est else '') + textfmt.fmt_secs(sec):>8}  ", f"italic {theme.DIM}" if est else theme.VALUE))
        if bw >= 6:
            t.append(("#" if theme.ASCII else "▆") * max(1, round(bw * sec / top)), theme.DIM if est else theme.league_text(x.league))
        out.append(t)
    return out


def tail_rows(s, width, n, label="log", skip=0, right="newest lines", d=None):
    """Up to n rows: the newest lines of the bake log (sweep / dedup chatter hidden) under a rule;
    skip: the newest `skip` lines left out (shown elsewhere: the lines before them); d: only the
    lines since dive d's banner ('[i/N] slug')."""
    p = s.get("parser")
    lines = panels.quiet(p.tail) if p else []
    if d is not None:
        k = max((i for i, x in enumerate(lines) if x.startswith(f"[{d.idx}/") and d.slug in x), default=None)
        lines = lines[k:] if k is not None else []
    lines = lines[:len(lines) - skip]
    if n < 2 or not lines:
        return []
    out = [widgets.section_rule(label, width, right)]
    for x in lines[-(n - 1):]:
        out.append(Text(x[:width], theme.FAINT, no_wrap=True, overflow="crop"))
    return out


def fill_rows(s, d, width, n, live=False):
    """Up to n rows of the dive's own content for a block's spare rows (never blank padding): the
    ranked durations around it, then (the live dive's, or when rows are left) the log's tail."""
    out = []
    if live:
        out += tail_rows(s, width, n, "its log")
    out += rank_rows(s, d, width, n - len(out))
    if not live and n - len(out) >= 2:
        out += tail_rows(s, width, n - len(out))
    for x in out:
        x.no_wrap, x.overflow = True, "crop"
    return out[:n]


def dive_chart_slot(s, d, width, height, kind=1, mi=0, ui=None):
    """The selected-dive block, exactly `height` lines x `width` columns. A finished dive: its
    chart (kind 1 / 2, moveset mi) from the summary cache (else "loading chart..."), with its
    details in a column beside it when there is room (chart_width). A waiting / live / failed dive
    (no blob yet): its details; at >= 140 columns in two columns (the queue or the milestones on
    the right)."""
    if d is None:
        return widgets.panel("selected dive", Text("no dives yet", theme.FAINT), height=height)
    cw = plots.chart_width(width)
    stt, why = summary.chart_state(s, d)
    if stt not in ("none", "missing"):           # (missing: print-once, nothing will build it: no empty
        dw = width - cw - 4                      # frame waiting for data, the text block and the reason)
        idn = ident_rows(s, d, dw, height - 2, ui) if cw != width else []
        card = gapviews.gap_card(s, d, dw, height - 2) if cw != width else None   # (wide and tall: the card; else the text lines)
        cp = chart_panel(s, d, cw, height, kind, mi, times=cw == width, ui=ui, bare=bool(idn),
                         card=card is not None and stt == "ok" and mi % len(summary.chart_state(s, d)[1]["movesets"]) == 0)
        if cw == width:
            return cp
        rows = chart_details_rows(s, d, width, height, ui, stt, cw, idn, card)
        rows = rows[:height - 2] + fill_rows(s, d, dw, height - 2 - len(rows))    # (spare rows: content, not blank)
        det = widgets.panel("details", Group(*rows[:max(1, height - 2)]), height=height)
        g = Table.grid(expand=True, padding=0)
        g.add_column(width=cw)
        g.add_column(width=width - cw)
        g.add_row(cp, det)
        return frames.Fused(g, [cw - 1])
    live = s["live"] is d
    two = width >= 140
    old = older_summary(s, d, load=not summary._JOBS["on"]) if two and cw != width else None
    if old is not None:                              # a waiting dive: its last finished page's chart, labelled
        dw = width - cw - 4                          # with that bake's date (not clickable), its details beside
        n0 = set(hitmap._FRAME["scatter"])
        proxy = dataclasses.replace(d, state="done", replay=str(old[0]), end=old[1])
        cp = chart_panel(s, proxy, cw, height, kind, mi, title=f"last bake's chart ({old[1]:%Y-%m-%d})" if old[1] else
                         "last bake's chart", times=False, ui=None)
        for k_ in set(hitmap._FRAME["scatter"]) - n0:
            hitmap._FRAME["scatter"].pop(k_, None)
        rows, right = dive_details(s, d, dw, height - 2, max(QUEUE_SPAN, (height - 3) // 2), rwidth=dw)
        rows = (rows + right)[:height - 2]
        rows += rank_rows(s, d, dw, height - 2 - len(rows))
        rows += tail_rows(s, dw, height - 2 - len(rows))
        det = widgets.panel("details", Group(*rows[:height - 2]), height=height)
        g = Table.grid(expand=True, padding=0)
        g.add_column(width=cw)
        g.add_column(width=width - cw)
        g.add_row(frames.Inert(cp), det)
        return frames.Fused(g, [cw - 1])
    lw = width - 4 if not two else (width - 4) * 55 // 100
    # one column (under the details): 3 queued dives either side, so a short screen keeps a histogram
    left, right = dive_details(s, d, lw if two else width - 4, height - 2, max(QUEUE_SPAN, (height - 3) // 2) if two else 3,
                               rwidth=width - 4 - lw - 3 if two else None)
    if stt == "missing":                             # the chart's place: why there is none
        left = left[:1] + widgets.wrap_spans(Text(why, f"italic {theme.FAINT}"), lw if two else width - 4) + left[1:]
    room = height - 2
    idn = ident_rows(s, d, lw if two else width - 4, room, ui, more=left[1:])
    if idn:                                          # the sprite and type chips in the first row's place, the
        left = idn                                   # details beside the sprite as far as they fit, then under it
    # one height for every selection (the page does not jump): the spare rows are filled with the
    # dive's own content (its ranked durations, the log's tail), never blank
    if two and right:
        rw = width - 4 - lw - 3
        right = right[:room]
        # the log's tail on the rows both columns leave, read like a newspaper: its older lines at the
        # left column's foot, the newest at the right's; the ranked durations where rows are left
        nr = room - len(right)
        tail = tail_rows(s, rw, nr, "its log", d=d) if live else tail_rows(s, rw, nr)
        right += tail
        if room - len(right) >= 4:
            right += rank_rows(s, d, rw, room - len(right))
        else:
            left = left[:room] + rank_rows(s, d, lw, room - len(left))
        if room - len(left) >= 2:
            left += tail_rows(s, lw, room - len(left), "log", skip=max(0, len(tail) - 1),
                              right="before it" if tail and live else "older lines" if tail else "newest lines")
        g = Table.grid(expand=True, padding=(0, 0, 0, 3))
        g.add_column(width=lw)
        g.add_column(ratio=1)
        g.add_row(Group(*left[:room]), Group(*right[:room]))
        body = g
    else:
        rows = left
        if right and len(left) + 2 <= room:          # (the right rows open with their rule: no blank row)
            rows = left + right[:room - len(left)]
        rows = rows[:room] + fill_rows(s, d, width - 4, room - len(rows), live=live)
        body = Group(*rows[:max(1, room)])
    return widgets.panel("live dive" if live else "selected dive", body,
                 note=f"{'arrows / j k: move' if width >= 60 else ''}", height=height)


def chart_details_rows(s, d, width, height, ui, stt, cw, idn, card):
    """The details column's rows beside a finished dive's chart (dive_chart_slot), for a block of
    `height` lines: what the rows list (the gains, the newest milestones) depends on it."""
    dw = width - cw - 4
    # gameplay first (identity card with its moveset strip, the SP gap, the gains), a faint rule,
    # then the bake rows (took, last cold, counts, where its time went, Phase 1; milestones below).
    # The legend of a full plot beside it carries the best-avg and SP#1 IVs: not repeated here.
    ch = height - 2 - (0 if idn else 1)          # chart_body's rows (the panel's border; the title row, bare: none)
    legend = stt == "ok" and cw - 4 >= summary.CHART_MIN[0] and ch >= 18
    left, right = dive_details(s, d, dw, height - 2, gap=False)
    n0 = len(widgets.wrap_spans(details_head(s, d), dw))    # (the first row's lines: a narrow column wraps it)
    game = (idn or left[:n0]) + (card if card is not None else gapviews.gap_rows(s, d, dw, ivs=not legend) if d.state == "done" else [])
    gl = compare.gains_rows(s, d, ui, dw, max(4, height - 2 - len(game) - 1))
    if gl:                                       # +: what the best avg / most won gains and loses vs SP rank 1
        game += [Text("")] + gl
    ruled = n0 < len(left) and left[n0].plain.startswith("time ")      # (dive_details' time rule, with 'took')
    left = game + ([] if ruled else [widgets.section_rule("time", dw)]) + left[n0:]
    cl = cell_rows(s, d, ui, width - cw - 4, height - 2)
    if cl:                                       # a clicked chart cell: its spreads first
        left = cl + [Text("")] + left
    free = height - 2 - len(left)                # (the milestones' rule is their separator: no blank row)
    if right and free >= 3 and len(right) > free:   # the milestones: their heading and the newest that fit
        right = right[:1] + right[len(right) - (free - 1):]
        if right[0].plain.startswith("milestones"):
            right[0] = mil_head(len(panels.milestone_rows(d, s["now"])) - (len(right) - 1), width - cw - 4)
    rows = left + (right if right and len(left) + len(right) <= height - 2 else [])
    return rows


SCREEN = {"w": 999, "tc": True}                     # render(): the screen's width and whether it is truecolour


def ident_rows(s, d, width, room, ui=None, browse=False, more=()):
    """The details column's identity block for a finished dive: its sprite (or the placeholder)
    beside its name, shadow / mega marks, type chips, league chip, state and the shown moveset with
    each move in its type's colour. [] when there is no room for it (or --ascii / no colour): the
    plain first row stays. browse (--browse's selected panel): the 14 x 7 sprite, the chips on the
    name's line with the blob's date and moveset count, the moves on one line, so the avg-gap-by-
    moveset strip (what the table's '*' means) fits beside it."""
    if theme.ASCII or theme.MONO or width < 40 or room < (7 if browse else 16) or SCREEN["w"] < pokedata.SPRITE_MIN_W:
        return []
    sw, sh = (20, 10) if width >= 60 and room >= 30 and not browse else (14, 7)
    name, shadow = pokedata.dive_species(d)
    if not name:
        return []
    types = pokedata.species_types(name)
    spr = pokedata.sprite_rows(name, sw, sh, shadow, SCREEN["tc"])
    pokedata.SPR_LAST[0] = (sw, sh, SCREEN["tc"])
    # browse with no cached sprite: no stand-in block, the identity collapses to its text lines
    # (visual system: an uncached sprite collapses the column to the name and chips)
    bare = browse and not spr
    if not spr and not bare:
        spr = pokedata.sprite_placeholder(name, types, sw, sh)
    iw = width if bare else width - sw - 2
    lines = []
    nm = Text(re.sub(r"\s*\(Mega\)", "", name), f"bold {theme.INK}")
    if shadow:
        nm.append("  ").append(" SHADOW ", f"bold {theme.BAR_BG} on {pokedata.SHADOW_C}")
    if "(Mega)" in name or "mega" in d.slug.split("-"):
        nm.append("  ").append(" MEGA ", f"bold {theme.INK} on {theme.HEAD_BG}")
    chips = Text("   " if browse else "")
    for t in types:
        chips.append_text(pokedata.type_chip(t)).append(" ")
    chips.append(" ").append(f" {d.league.upper()} ", f"bold {theme.INK if d.league != 'Ultra' else theme.BAR_BG} on "
                                                       f"{theme.LEAGUE_HUE.get(d.league, theme.ACCENT)}")
    st, sm = summary.chart_state(s, d)
    if browse:                                       # one line: name, marks, chips, the blob's date, its movesets
        nm.append_text(chips)
        fl = sitepages.browse_flag(s, d)
        # (each piece whole or not at all, a red flag kept: never '(old)…' beside blank cells)
        date = f"   blob {d.end:%m-%d}" if d.end else ""
        flag = f" ({fl})" if fl else ""
        if fl == "old" and cell_len(nm.plain + date + flag) > iw:
            flag = ""
        if fl != "old" and flag and cell_len(nm.plain + date + flag) > iw or cell_len(nm.plain + date) > iw:
            date = ""
        nm.append(date, theme.DIM if fl == "old" else theme.FAINT)
        if flag:                                     # ("old" is normal mid-bake: not yellow)
            nm.append(flag, theme.DIM if fl == "old" else theme.RED)
        if st == "ok" and sm.get("movesets"):        # (whole or not at all: never '(old)…' beside blank cells)
            n = len(sm["movesets"])
            piece = f"   {n} moveset{'s' if n != 1 else ''}"
            if cell_len(nm.plain + piece) <= iw:
                nm.append(piece, theme.FAINT)
        lines.append(nm)
    else:
        lines.append(nm)
        lines.append(chips)
        # the fraction rule (a bold numerator, a DIM denominator); a plain 'done' is quiet: only its glyph in OK
        st_t = ledstrip.dive_state_text(d, s)
        if d.state == "done" and st_t.plain.startswith(theme.G_OK):
            st_t = Text.assemble((theme.G_OK, theme.OK), (st_t.plain[len(theme.G_OK):], theme.DIM))
        lines.append(Text.assemble(("#", theme.DIM), (f"{d.idx}", f"bold {theme.VALUE}"), (f"/{s['n_total']}  ", theme.DIM), st_t))
    if st == "ok" and sm.get("movesets"):
        mi = (ui.ms if ui else 0) % len(sm["movesets"])
        pretty = sm["movesets"][mi].get("pretty") or ""
        fast, _, charged = pretty.partition(" / ")
        if browse:
            mv = Text("fast ", theme.FAINT).append_text(pokedata.moves_text(fast))
            if charged:
                mv.append("   charged ", theme.FAINT).append_text(pokedata.moves_text(charged))
            lines.append(mv)
        else:
            lines.append(Text(""))
            lines.append(Text("fast     ", theme.FAINT).append_text(pokedata.moves_text(fast)))
            if charged:
                lines.append(Text("charged  ", theme.FAINT).append_text(pokedata.moves_text(charged)))
        strip = moveset_strip(sm, mi, "wins" if ui is not None and ui.chart == 2 else "avg", iw)
        if bare:                                     # (no sprite to sit beside: no blank row, every strip line)
            lines.extend(strip)
        else:
            if strip and sh - len(lines) >= len(strip) + 1:
                lines.append(Text(""))
            if sh - len(lines) >= 2:                 # (the heading never without its cells)
                lines.extend(strip[:sh - len(lines)])
    more = list(more)                                # (a text-only block: its details rows beside the sprite
    while more and len(lines) < sh and cell_len(more[0].plain) <= iw:   # while they fit whole, the rest under it)
        lines.append(more.pop(0))
    if bare:
        return [widgets.fit_spans(x, width) for x in lines] + more
    out = []
    for i in range(sh):
        t = Text(no_wrap=True, overflow="crop")
        t.append_text(spr[i] if i < len(spr) else Text(" " * sw))
        if i < len(lines):
            t.append("  ").append_text(widgets.fit_spans(lines[i], iw))
        out.append(t)
    return out + more


_MSGAPS = {}                     # id(summary) -> (summary, {kind: [each moveset's gap]}): the identity card's strip


def moveset_gaps(sm, kind):
    """Every moveset's SP gap ('avg' / 'wins'), computed once per summary (kept while it is in
    memory: the entry holds the summary, so its id cannot be reused under it)."""
    hit = _MSGAPS.get(id(sm))
    if hit is None or hit[0] is not sm:
        if len(_MSGAPS) > 64:
            _MSGAPS.clear()
        hit = _MSGAPS[id(sm)] = (sm, {})
    if kind not in hit[1]:                           # (both kinds from one sp_gap per moveset)
        a, w = [], []
        for i in range(len(sm["movesets"])):
            try:
                ga, gw = spgap.ms_gaps(sm, i)
                a.append(ga)
                w.append(gw)
            except (KeyError, IndexError, ValueError):
                a.append(None)
                w.append(None)
        hit[1].update(avg=a, wins=w)
    return hit[1][kind]


def moveset_strip(sm, mi, kind, width):
    """The identity card's gap-by-moveset rows: a heading, one cell per moveset (its number dim, its
    gap; the shown moveset mi as the selection chip, the largest gap bold, a zero faint), each cell a
    ('ms', i) hit target (a click shows that moveset), and, when the largest gap is on another
    moveset, a line naming it. Too wide: one space between cells, then the five (four, ...) largest
    and the shown one, with '+k'. [] with one moveset (the SP gap rows already say it)."""
    gs = moveset_gaps(sm, kind)
    if len(gs) < 2 or all(g is None for g in gs):
        return []
    fmt = (lambda v: f"+{v:.1f}") if kind == "avg" else (lambda v: f"+{v}")
    vals = [g if g is not None else -1 for g in gs]
    big = max(range(len(gs)), key=lambda i: vals[i])
    big = big if vals[big] > 0 else None

    def cells(idx, gap):
        # every item one padded cell (' 2 +6.0 '), the shown one a chip of the same width: even gutters
        t = Text(no_wrap=True, overflow="crop")
        for j, i in enumerate(idx):
            if j:
                t.append(" " * (gap - 1))
            g = gs[i]
            num = spgap.NO_GAP if g is None else fmt(g)
            if i == mi % len(gs):
                t.append(f" {i + 1} {num} ", hitmap.hot(Style(reverse=True) if theme.MONO else f"bold {theme.BAR_BG} on {theme.ACC_BRIGHT}", "ms", i))
                continue
            st = theme.FAINT if g is None or g <= 0 else f"bold {theme.ACC_BRIGHT}" if i == big else theme.VALUE
            t.append(f" {i + 1} ", hitmap.hot(theme.DIM, "ms", i)).append(num, hitmap.hot(st, "ms", i)).append(" ", hitmap.hot(None, "ms", i))
        return t
    idx = list(range(len(gs)))
    row = cells(idx, 2)
    if row.cell_len > width:
        row = cells(idx, 1)
    for k in range(5, 0, -1):                        # the k largest (and the shown one), in moveset order, '+n'
        if row.cell_len <= width:
            break
        top = sorted(idx, key=lambda i: -vals[i])[:k]
        keep = sorted(set(top) | {mi % len(gs)})
        row = cells(keep, 1).append(f" +{len(gs) - len(keep)}", theme.FAINT)
    out = [Text(f"{'wins' if kind == 'wins' else 'avg'} gap by moveset", theme.FAINT), row]   # (a click shows one: the m key's)
    if big is not None and big != mi % len(gs):
        out.append(Text(f"largest: moveset {big + 1}", theme.FAINT))
    return out
