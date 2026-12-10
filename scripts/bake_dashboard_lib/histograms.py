"""Dive duration per league as histograms, and the burn-down chart."""
import math
import statistics
from datetime import timedelta

from rich.cells import cell_len
from rich.console import Group
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import textfmt, theme, hitmap, widgets, snapshot, uistate, plots, ledstrip


TICK_S = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300, 420, 600, 900, 1200, 1800, 2700, 3600,
          5400, 7200, 10800, 14400)


def hist_values(s):
    """{league: (finished [(id, s)], predicted [(id, s)], slept left out, at the league estimate)}:
    each league's dive durations (slept dives left out: their minutes include the sleep), waiting
    and live dives at their own predicted duration (last cold time x ratio); a dive with no last
    cold time would sit at the one league-wide estimate (a spike of one imputed number), so it is
    only counted, not drawn; Master: its finished guides' own seconds."""
    pred = s["thr"].get("pred") or {}
    out = {}
    for lg in ("Cup", "Great", "Ultra", "Master", "?"):
        group = [d for d in s["dives"] if d.league == lg]
        if group:
            fin = [(d.slug, d.minutes * 60) for d in group if d.state == "done" and d.minutes and not d.slept]
            ahead = [d for d in group if d.state in ("waiting", "running") and (pred.get(d.slug) or (None,))[0]]
            own = [d for d in ahead if (pred[d.slug][1] or "").startswith("last cold")]
            pr = [(d.slug, snapshot.pred_secs(d, s)[0]) for d in own]       # (as pred_shown prints it)
            out[lg] = (fin, pr, sum(1 for d in group if d.state == "done" and d.slept), len(ahead) - len(own))
    ml = s.get("ml") or {}
    gs = snapshot.guide_secs(ml)
    # Master from exact seconds only: an old log's 0.1-min [n/N] figures are mostly "0.0 min"
    # (guides of ~3 s), which would draw a spike at 0 s and a "median 0s" (hist_panel says why not)
    if "Master" not in out and gs and all(e for _, e in gs.values()):
        out["Master"] = ([(f"ml:{i}", v) for i, (v, _) in sorted(gs.items())], [], 0, 0)
    return out


def hist_scale(lo, hi, log):
    """value -> 0..1 along the axis (log or even spacing)."""
    if log:
        a, b = math.log(lo), math.log(hi)
        return lambda v: (math.log(max(v, lo)) - a) / (b - a)
    return lambda v: (v - lo) / (hi - lo)


def hist_ticks(lo, hi, log, width):
    """[(column, label)] for an axis `width` columns wide: round min / sec values, never
    overlapping (log: as many of TICK_S as fit; even: the smallest round step that fits)."""
    pos = hist_scale(lo, hi, log)
    if log:
        cands = [v for v in TICK_S if lo <= v <= hi]
    else:
        step = next((x for x in TICK_S if (hi - lo) / x <= max(1, width // 7)), TICK_S[-1])
        cands = [step * k for k in range(int(lo // step) + (lo % step > 0), int(hi // step) + 1)]
    out, end = [], -1
    for v in cands:
        lab = textfmt.fmt_tick(v)
        c = min(width - len(lab), max(0, round(pos(v) * (width - 1)) - len(lab) // 2))
        if c > end:
            out.append((c, lab))
            end = c + len(lab)
    return out


def hist_colors(lg):
    """(finished fill, predicted fill) of a league's histogram. The fill is the exact hue where it
    reads as a filled cell (>= 2:1 on the page: Great 2.3, Ultra 6.6), else the LED strip's dim
    end (Master's #6A1B9A is 1.4:1, 1.15:1 in 256 colours: #8c4fb1, 2.4:1, the same floor as
    LEAGUE_LED). Predicted: the fill toward the page, as far as keeps it DARKER than the fill in
    truecolour and after the 256-colour downgrade (Great 24 under 25, Ultra 136 under 214, Master
    96 under 97), so a waiting dive never outshines a finished one."""
    hue = theme.LEAGUE_HUE.get(lg, theme.ACCENT)
    fill = hue if theme.contrast(hue, theme.BG) >= 2.0 else theme.LEAGUE_LED.get(lg, (hue,))[0]
    # (a predicted bar must read clearly fainter than a measured one: <= 0.5 of the way to the fill;
    # it was 0.7, Ultra's #bb842b beside #F9A825)
    for x in (0.5, 0.45, 0.4, 0.35):
        pc = theme.mix(theme.BG, fill, x)
        if theme.contrast(theme.ansi_hex(pc), theme.ansi_hex(theme.BG)) < theme.contrast(theme.ansi_hex(fill), theme.ansi_hex(theme.BG)):
            return fill, pc
    return fill, pc


def league_hist(lg, fin, pred, slept, lohi, log, w, h, sel, n_est=0, sel_est=None, active=None, hover=None, live_est=False):
    """One league's histogram, w x (h + 5) lines: title, h plot rows (finished solid in the
    league's hue, predicted stacked above them in a shade glyph (▒) of a darker tint: never the
    colour alone), the axis with the median (◆) and the selected dive (▲), tick labels, the
    median and the selected dive's own time, then the not-drawn count (its own line: never cut).
    The selected dive's bar is in the selection colour (ACC_BRIGHT). n_est: dives predicted at the
    league estimate only (counted, not drawn); sel_est: the selected dive's seconds when it is one
    of them (printed, not marked). Each bar's column (every plot row of it) is a hit target
    ('bin', league, i, nb); its range and members go to _FRAME["bins"]. active: the clicked bar
    (bin, nb), drawn in the selection colour; hover: the hovered one (lighter)."""
    lo, hi = lohi
    tint = theme.league_text(lg)
    hue, faint = hist_colors(lg)
    hot_c = theme.ACC_BRIGHT
    yw = len(str(len(fin) + len(pred))) + 1
    plot_w = max(6, w - yw)
    nb = min(30, max(4, plot_w // 2))
    cw = max(1, plot_w // nb)
    pos = hist_scale(lo, hi, log)

    def bin_of(v):
        return max(0, min(nb - 1, int(pos(v) * nb)))
    nf, npd = [0] * nb, [0] * nb
    for _, v in fin:
        nf[bin_of(v)] += 1
    for _, v in pred:
        npd[bin_of(v)] += 1
    ymax = max([a + b for a, b in zip(nf, npd)] + [1])
    sel_v = next(((v, False) for x, v in fin if x == sel), None) or next(((v, True) for x, v in pred if x == sel), None)
    sb = bin_of(sel_v[0]) if sel_v else None
    inv = (lambda f: lo * (hi / lo) ** f) if log else (lambda f: lo + (hi - lo) * f)
    for i in range(nb):                              # each bar's range and dives, for a click (finished first, by time)
        hitmap._FRAME["bins"][(lg, i, nb)] = (inv(i / nb), inv((i + 1) / nb),
                                       tuple(sorted(((x, v) for x, v in fin if bin_of(v) == i), key=lambda p: p[1])),
                                       tuple(sorted(((x, v) for x, v in pred if bin_of(v) == i), key=lambda p: p[1])))
    title = Text(f"{lg}", f"bold {tint}").append(f"  {len(fin)} done", theme.VALUE)
    if pred:
        title.append(f" + {len(pred)} predicted", theme.DIM)
    if slept:
        title.append(f", {slept} slept left out", theme.FAINT)
    show = hover[2] if hover and hover[:2] == ("bin", lg) and hover[3] == nb else None
    if show is not None and 0 <= show < nb:          # the hovered bar's range and count (a clicked bar's
        # list heads with the same readout, bin_list)
        title = Text(f"{lg}  ", f"bold {tint}").append_text(
            bin_readout(inv(show / nb), inv((show + 1) / nb), nf[show], npd[show]))
    title = widgets.fit_spans(title, w)
    title.no_wrap, title.overflow = True, theme.ELLIP
    rows = [title]
    block = theme.ASCII or theme.MONO
    for r in range(h):
        base = (h - 1 - r) * 8
        t = Text(f"{ymax:>{yw - 1}}" if r == 0 else " " * (yw - 1), theme.FAINT, no_wrap=True).append(theme.VBAR, theme.FAINT)
        for i in range(nb):
            tot = (nf[i] + npd[i]) / ymax * h * 8
            sol = nf[i] / ymax * h * 8
            te, se = max(0, min(8, round(tot - base))), max(0, min(8, round(sol - base)))
            col_s = hot_c if i == sb else hue
            col_f = theme.mix(theme.BG, hot_c, 0.6) if i == sb else faint
            if block:
                ch = "#" if se >= 4 else ":" if te >= 4 else " "
                st = Style(color=None if theme.MONO else (col_s if ch == "#" else col_f), bold=i == sb)
            elif te == 0:
                ch, st = " ", Style()
            elif se >= te:
                ch, st = theme.EIGHTHS[te], Style(color=col_s)
            elif se >= 4:                             # a cell that is part finished, part predicted:
                ch, st = "█", Style(color=col_s)      # rounded to whichever holds most of it, so the
            elif te >= 4:                             # predicted part is always the shade glyph, never
                ch, st = "▒", Style(color=col_f)      # a colour alone (eighths precision is lost in
            elif se:                                  # that one cell)
                ch, st = theme.EIGHTHS[se], Style(color=col_s)
            else:
                ch, st = " ", Style()
            fillw = cw if cw <= 2 else cw - 1
            if active == (i, nb):
                st = st + (Style(reverse=True) if theme.MONO else Style(bgcolor=theme.mix(theme.BG, theme.ACC_BRIGHT, 0.25)))
            elif hover == ("bin", lg, i, nb) and not theme.MONO:
                st = st + Style(bgcolor=theme.HEAD_BG)
            t.append(ch * fillw, hitmap.hot(st, "bin", lg, i, nb)).append(" " * (cw - fillw), hitmap.hot(None, "bin", lg, i, nb))
        rows.append(t)
    axis = [("─" if not block else "-")] * (nb * cw)
    marks = {}
    if fin:
        med = statistics.median(v for _, v in fin)
        marks[min(nb * cw - 1, round(pos(med) * (nb * cw - 1)))] = (theme.DIAMOND, f"bold {tint}")
    if sb is not None:
        marks[sb * cw + (cw - 1) // 2] = ("^" if block else "▲", f"bold {theme.ACC_BRIGHT}")
    ax = Text(" " * (yw - 1), no_wrap=True).append("+" if theme.ASCII else "└", theme.FAINT)    # (the axes meet at the corner)
    for c, chx in enumerate(axis):
        g, st = marks.get(c, (chx, theme.FAINT))
        ax.append(g, st)
    rows.append(ax)
    lab = [" "] * (nb * cw)
    for c, x in hist_ticks(lo, hi, log, nb * cw):
        lab[c:c + len(x)] = list(x)
    rows.append(Text(" " * yw + "".join(lab), theme.FAINT, no_wrap=True))
    info = Text(" " * yw, no_wrap=True, overflow=theme.ELLIP)
    if fin:
        info.append(f"{theme.DIAMOND} median {textfmt.fmt_dur(med)}", tint)
    sel_ts = []                                      # the selection's wordings, longest first
    if sel_v:
        g0 = Text(f"{'^' if block else '▲'} ", f"bold {theme.ACC_BRIGHT}")
        # (a predicted one to the second, as pred_shown prints it everywhere else on the frame)
        sel_ts = [g0.copy().append(f"~{textfmt.fmt_secs(sel_v[0])} predicted" if sel_v[1] else textfmt.fmt_dur(sel_v[0]), theme.VALUE)]
        if sel_v[1]:                                 # narrow: "~3m30s" (the ~ says predicted)
            sel_ts.append(g0.copy().append(f"~{textfmt.fmt_secs(sel_v[0])}", theme.VALUE))
    elif sel_est:
        e = textfmt.fmt_dur(sel_est)
        sel_ts = [Text(x, theme.FAINT) for x in (f"selected ~{e}, league est.", f"selected ~{e} (est.)", f"sel. ~{e} est.")]
    note = Text(" " * yw, no_wrap=True, overflow=theme.ELLIP)
    if sel_ts:                                       # beside the median when it fits whole, else on the
        gap0 = "   " if info.plain.strip() else ""   # note's line, ahead of the count (which never drops)
        on_info = next((x for x in sel_ts if cell_len(info.plain) + len(gap0) + cell_len(x.plain) <= w), None)
        if on_info is not None:
            info.append(gap0).append_text(on_info)
        else:
            keep = 3 + len(f"+{n_est}") if n_est else 0
            note.append_text(next((x for x in sel_ts if cell_len(note.plain + x.plain) + keep <= w), sel_ts[-1]))
    if n_est:                                        # the count never drops: the longest wording that fits
        gap = "   " if note.plain.strip() else ""
        room = w - cell_len(note.plain) - len(gap)
        # (live_est: the live dive is one of them; the throughput's league row counts waiting dives only)
        lv = " incl. the live one" if live_est else ""
        words = next((x for x in (f"+{n_est}{lv} at the league estimate, not drawn",
                                  f"+{n_est} not drawn (league est.{', 1 live' if live_est else ''})",
                                  f"+{n_est} not drawn{' (1 live)' if live_est else ''}", f"+{n_est}") if len(x) <= room), f"+{n_est}")
        note.append(gap + words, theme.FAINT)
    for x in (info, note):
        x = widgets.fit_spans(x, w)                           # never "~6m4…"
        x.no_wrap, x.overflow = True, theme.ELLIP
        rows.append(x)
    return rows


def bin_readout(lo, hi, n_f, n_p):
    """A histogram bar's range and count ("2m00-2m30  3 dives, 1 predicted"): the hover readout in
    the league's title row, and the clicked bar's list heading."""
    n = n_f + n_p
    return Text(f"{textfmt.fmt_tick(lo)}-{textfmt.fmt_tick(hi)}", f"bold {theme.INK}").append(
        f"  {n} dive{'s' if n != 1 else ''}" + (f", {n_p} predicted" if n_p else ""), theme.VALUE)


def bin_list(s, hb, width, n_rows, vals, again=True):
    """A clicked histogram bar's dives (ui.hbin = (league, bin, nb, ids, k, lo, hi)) as rows: the
    bar's range and count as the heading, then each dive's name and time (finished first, then the
    predicted ones marked "~"), the one selected marked, "+N more" when they do not all fit. Each
    name is a hit target ('item', slug)."""
    lg, _, _, ids, k, lo, hi = hb
    fin, pr = dict(vals.get(lg, ([], [], 0, 0))[0]), dict(vals.get(lg, ([], [], 0, 0))[1])
    n_f = sum(1 for x in ids if x in fin)
    head = Text(f"{lg}  ", f"bold {theme.league_text(lg)}").append_text(bin_readout(lo, hi, n_f, len(ids) - n_f))
    rows = [widgets.fit_spans(head, width)]
    by = {d.slug: d for d in s["dives"]}
    room = max(1, n_rows - 2)
    if len(ids) <= room:
        top, shown = 0, ids
    else:                                            # a window that holds the selected row k (clicking the bar
        top = max(0, min(k - (room - 2), len(ids) - (room - 1)))   # again walks k past the first page)
        shown = ids[top:top + room - 1]
    for j, x in enumerate(shown, top):
        d = by.get(x)
        name = ledstrip.rib_name(d) if d is not None else x
        me = j == k
        if x in fin:
            tm = Text(f"{textfmt.fmt_dur(fin[x]):>7}", theme.VALUE)
        else:
            tm = Text(f"{'~' + textfmt.fmt_secs(pr.get(x, 0)):>7}", f"italic {theme.DIM}")
        t = Text(f"{theme.G_SEL if me else ' '} ", f"bold {theme.ACC_BRIGHT}")
        t.append(f"{textfmt.cut_at_hyphen(name, max(4, width - 10)):<{max(4, min(width - 10, 26))}} ", hitmap.hot(f"bold {theme.INK}" if me else
                 (theme.league_text(d.league) if d is not None and x in fin else theme.DIM), "item", x))
        rows.append(t.append_text(tm))
    if len(shown) < len(ids):
        rest = len(ids) - top - len(shown)
        lead = (f"  {top} above, " if top else "  ") + (f"+{rest} more" if rest else "the last")
        hints = (" (click the bar again: the next)", " (click again: next)", "") if again else ("",)
        rows.append(Text(lead + next((x for x in hints if cell_len(lead + x) <= width), ""), theme.FAINT))   # (a hint whole or none)
    rows.append(Text("  esc: close", theme.FAINT))
    for r in rows:
        r.no_wrap, r.overflow = True, theme.ELLIP
    return rows


def hist_panel(s, width, h, sel=None, log=True, ui=None):
    """Dive duration per league, one small histogram each (Great, Ultra; Master once guides have
    finished), Great and Ultra on one shared axis. log: log-spaced bins, else evenly spaced. A
    clicked bar (ui.hbin) lists its dives in a neighbour league's slot, the clicked league's plot
    keeping its exact geometry (width, axis, bins) so the bar stays under the pointer and a second
    click cycles; one league on screen: the list covers the half of its plot away from the bar; too
    narrow for both: the list in the plot's place. Hovering a bar puts its range and count in its
    league's title row (bin_readout, the list's heading too)."""
    hb = ui.hbin if ui is not None else None
    hover = ui.hover if ui is not None else None
    inner = width - 4
    vals = hist_values(s)
    pick = sel if sel and sel.startswith("ml:") else (uistate.block_pick(s, sel).slug if uistate.block_pick(s, sel) else None)
    sel_g = '^' if theme.ASCII or theme.MONO else '▲'
    pred_g = ':' if theme.ASCII or theme.MONO else '▒'
    bins = "log bins" if log else "even bins"
    keys = plots.key_hint("b", "bins")
    notes = [f"{bins}  {pred_g} predicted  {sel_g} selected", f"{bins}  {pred_g} predicted", bins]
    note = next((x for x in notes if len(" dive durations ") + len(x) + 8 + keys.cell_len + 3 <= width), notes[-1])   # whole pieces
    gs = snapshot.guide_secs(s.get("ml") or {})
    rounded = None
    if gs and "Master" not in vals:                  # only the 0.1-min figures (an old log): not drawn, said so
        rounded = Group(*widgets.wrap_spans(Text("Master", f"bold {theme.league_text('Master')}").append(   # (wrapped, not cut)
            f"  {len(gs)} guides: only 0.1-min figures in this log (most read 0.0), not drawn", theme.FAINT), inner))
    if not vals or not any(f or p for f, p, _, _ in vals.values()):
        return plots.keyed_panel("dive durations", rounded or Text("no durations yet", theme.FAINT), width, keys, note)
    k = len(vals)
    hw = (inner - 3 * (k - 1)) // k
    all_vals = vals
    list_at = None                                   # the slot the clicked bar's list takes (its league keeps its own)
    if hb is not None and hb[0] in vals and k > 1 and hw >= 24:
        # a clicked bar: the geometry stays exactly as it was (same widths, same shared axis, same
        # bins), so the bar stays under the pointer and a second click on it cycles; the list takes a
        # neighbour's slot (the next league's, or the previous one's for the last league)
        order = list(vals)
        i = order.index(hb[0])
        list_at = i + 1 if i + 1 < k else i - 1
        vals = {lg: v for j, (lg, v) in enumerate(vals.items()) if j != list_at}
    elif hb is not None and hb[0] in vals:           # one league on screen: the plot keeps its width (the list
        vals = {hb[0]: vals[hb[0]]}                  # covers the half away from the bar, or, narrow, the plot)
        k, hw = 1, inner
    elif hw < 24 and k > 1:                          # too narrow for side by side: the selected league only
        lg = next((d.league for d in s["dives"] if d.slug == pick), None) or ("Master" if pick and pick.startswith("ml:") else None)
        vals = {lg: vals[lg]} if lg in vals else dict([next(iter(vals.items()))])
        k, hw = 1, inner
    cols = []
    for lg, (fin, pr, slept, n_est) in vals.items():
        if lg == "Master" and not any(d.league == "Master" for d in s["dives"]):
            pool = [v for _, v in fin]
        else:
            pool = [v for g, (f, p, _, _) in (all_vals if list_at is not None else vals).items()
                    if g != "Master" or any(d.league == "Master" for d in s["dives"]) for _, v in f + p]
        live = s.get("live")
        lp = (s["thr"].get("pred") or {}).get(live.slug) if live is not None else None
        live_est = bool(n_est and lp and live.league == lg and live.state == "running" and lp[0] and
                        not (lp[1] or "").startswith("last cold"))
        if not pool:                                 # only estimate-predicted dives: nothing to draw
            cols.append([widgets.fit_spans(Text(f"{lg}", f"bold {theme.league_text(lg)}").append(
                f"  {n_est}{' incl. the live one' if live_est else ''} at the league estimate, not drawn", theme.FAINT), hw)] +
                [Text("")] * (h + 4))
            continue
        lo, hi = min(pool), max(pool)
        if log:
            lo, hi = max(1.0, lo * 0.9), max(hi * 1.1, lo * 1.5)
        else:
            lo, hi = 0.0, max(hi * 1.05, 60.0)
        pe = (s["thr"].get("pred") or {}).get(pick) if pick else None
        sel_est = (pe[0] * 60 if pe and pe[0] and not (pe[1] or "").startswith("last cold")
                   and any(d.slug == pick and d.league == lg and d.state != "done" for d in s["dives"]) else None)
        cols.append(league_hist(lg, fin, pr, slept, (lo, hi), log, hw, h, pick, n_est, sel_est,
                                active=(hb[1], hb[2]) if hb is not None and hb[0] == lg else None,
                                hover=hover, live_est=live_est))
    widths = [hw] * len(cols)
    if hb is not None and hb[0] in all_vals:
        if list_at is not None:                      # beside the plot, in a neighbour's slot
            lst = bin_list(s, hb, hw, h + 5, all_vals)
            cols.insert(list_at, (lst + [Text("")] * (h + 5))[:h + 5])
            widths.insert(list_at, hw)
        elif inner >= 24 + 3 + 26 and len(cols[0]) == h + 5:
            # one league: its plot stays put at full width (so the bar stays under the pointer) and
            # the list covers the half of it away from the clicked bar
            fin, pr = vals[hb[0]][0], vals[hb[0]][1]
            yw = len(str(len(fin) + len(pr))) + 1
            nb = min(30, max(4, max(6, inner - yw) // 2))
            cw = max(1, max(6, inner - yw) // nb)
            mid = yw + hb[1] * cw + cw / 2
            lw = (inner - 3) * 45 // 100
            lst = (bin_list(s, hb, lw, h + 5, all_vals) + [Text("")] * (h + 5))[:h + 5]
            right_cut = mid < inner / 2
            cols_full = cols[0]
            if right_cut:                            # the bar on the left: the list on the right
                kept = [r[:inner - lw - 3] for r in cols[0]]
                cols, widths = [kept, lst], [inner - lw - 3, lw]
            else:
                kept = [r[lw + 3:] for r in cols[0]]
                cols, widths = [lst, kept], [lw, inner - lw - 3]
            for j in (0, h + 2, h + 3, h + 4):       # a tick or a time cut by the list goes whole ('7' of '7m')
                full, part, cut = cols_full[j], kept[j], inner - lw - 3 if right_cut else lw + 3
                fp = full.plain
                if right_cut and len(fp) > cut and fp[cut - 1:cut + 1].strip() == fp[cut - 1:cut + 1]:
                    k = part.plain.rstrip().rfind(" ") + 1
                    kept[j] = part[:k] if k > 0 else Text("")
                elif not right_cut and 0 < cut < len(fp) and fp[cut - 1:cut + 1].strip() == fp[cut - 1:cut + 1]:
                    k = part.plain.find(" ")
                    kept[j] = Text(" " * k).append_text(part[k:]) if k >= 0 else Text("")
            # the bars the list covers: their dives counted on the plot, never silently gone
            # (pre-fix the axis just ended near 3m while the header still counted every dive)
            nb_, cw_ = hb[2], max(1, (max(6, inner - yw)) // hb[2])
            off = 0
            for i in range(nb_):
                c = yw + i * cw_ + (cw_ - 1) // 2
                if (c >= inner - lw - 3) if right_cut else (c < lw + 3):
                    b = hitmap._FRAME["bins"].get((hb[0], i, nb_))
                    off += len(b[2]) + len(b[3]) if b else 0
            if off:
                msg = Text((f"{off} dive{'s' if off != 1 else ''} under the list " + ("→" if not theme.ASCII else "->")) if right_cut
                           else ("<- " if theme.ASCII else "← ") + f"{off} dive{'s' if off != 1 else ''} under the list", theme.DIM)
                kw_ = widths[0] if right_cut else widths[1]
                msg = widgets.fit_spans(msg, kw_)
                spot = next((r for r in (h + 4, h + 3) if not kept[r].plain.strip()), h + 4)
                kept[spot] = msg
        else:                                        # too narrow for both: the list in the plot's place
            cols, widths = [(bin_list(s, hb, inner, h + 5, all_vals, again=False) + [Text("")] * (h + 5))[:h + 5]], [inner]
    g = Table.grid(padding=(0, 3))
    for w_ in widths:
        g.add_column(width=w_, no_wrap=True)
    for r in range(h + 5):
        g.add_row(*[c[r] for c in cols])
    return plots.keyed_panel("dive durations", Group(g, rounded) if rounded else g, width, keys, note)


def burn_points(s):
    """(start, actual, projected) for the burn-down: (time, dives remaining) points. actual steps
    down at each finished dive; projected runs from now through the live dive's predicted end and
    each scheduled dive's (the same per-dive model as the ETA) to 0 at the dive block's end."""
    t = s["thr"]
    dives = s["dives"]
    N = len(dives)
    st0 = s["steps"][0].start if s["steps"] and s["steps"][0].start else s["chain"]["start"]
    if not N or st0 is None:
        return st0, [], []
    done = [d for d in dives if d.state in ("done", "failed") and d.end]
    actual = [(st0, N)] + [(d.end, N - k) for k, d in enumerate(done, 1)]
    now = s["now"]
    if s["chain"]["result"] in ("running", "stalled") and actual[-1][0] < now:
        actual.append((now, actual[-1][1]))
    proj = []
    if t.get("schedule") is not None and t.get("dives_end"):
        rem = N - len(done)
        clock = now + timedelta(seconds=max(0.0, (t["live_est"] or 0) * 60 - ((now - s["live"].start).total_seconds() if s["live"] and s["live"].start else 0))) if s["live"] else now
        proj = [(now, rem)]
        if s["live"]:
            rem -= 1
            proj.append((clock, rem))
        for d, start, mins, src in t["schedule"]:
            rem -= 1
            proj.append((start + timedelta(minutes=mins), rem))
    return st0, actual, proj


def burndown_panel(s, width, height=6):
    """Dives remaining against time: the finished dives (solid) and the projection (dotted) to the
    predicted end of the dive block; then how that predicted end moved as dives finished."""
    t = s["thr"]
    dives = s["dives"]
    N = len(dives)
    st0, actual, proj = burn_points(s)
    if not N or st0 is None:
        return widgets.panel("burn-down", Text("no dives yet", theme.FAINT), note="dives only")
    now = s["now"]
    x1 = max([p[0] for p in actual + proj])
    span = max(60.0, (x1 - st0).total_seconds())
    yw = len(str(N)) + 1
    cw = max(10, width - 4 - yw - 1)
    ch = max(3, height)
    cv = widgets.Canvas(cw, ch)
    PX, PY = cv.sx * cw - 1, cv.sy * ch - 1

    def xy(ts, y):
        return round((ts - st0).total_seconds() / span * PX), round((1 - y / N) * PY)
    for a, b in zip(proj, proj[1:]):
        cv.line(*xy(*a), *xy(*b), theme.mix(theme.BG, theme.ACCENT, 0.75), ".", every=1 if theme.ASCII else 3)
    for a, b in zip(actual, actual[1:]):
        x0, y0 = xy(*a)
        x1_, y1_ = xy(*b)
        cv.line(x0, y0, x1_, y0, theme.DONE_BRIGHT)               # a step: flat until the dive finishes, then down
        cv.line(x1_, y0, x1_, y1_, theme.DONE_BRIGHT)
    rows = []
    for r in range(ch):
        lab = str(N) if r == 0 else "0" if r == ch - 1 else ""
        rows.append(Text(f"{lab:>{yw}}", theme.FAINT, no_wrap=True).append(theme.VBAR, theme.FAINT).append_text(cv.row(r)))
    ax = [" "] * cw
    marks = [(st0, f"{st0:%H:%M}"), (x1, f"{x1:%H:%M}")]
    if s["chain"]["result"] in ("running", "stalled"):
        marks.insert(1, (now, "now"))
    for ts, lab in marks:
        c = min(cw - len(lab), max(0, round((ts - st0).total_seconds() / span * (cw - 1)) - len(lab) // 2))
        if all(x == " " for x in ax[max(0, c - 1):c + len(lab) + 1]):
            ax[c:c + len(lab)] = list(lab)
    rows.append(Text(" " * (yw + 1) + "".join(ax), theme.FAINT, no_wrap=True))
    leg = Text(no_wrap=True, overflow=theme.ELLIP)
    leg.append("-- " if theme.ASCII else "━━ ", theme.DONE_BRIGHT).append("finished   ", theme.DIM).append(".. " if theme.ASCII else "┈┈ ", theme.mix(theme.BG, theme.ACCENT, 0.8)).append("projected", theme.DIM)
    if t.get("dives_end"):
        leg.append("   dives end ", theme.FAINT).append(f"~{textfmt.fmt_when(t['dives_end'], now)}", f"bold {theme.ACC_BRIGHT}")
    rows.append(leg)
    dr = [x for x in (t.get("drift") or []) if x[3]]          # unscaled early predictions are not a baseline
    if len(dr) >= 2:
        first, last = dr[0], dr[-1]
        # (from the two clock times as printed, to the minute: their difference adds up on screen)
        mv = (last[1].replace(second=0, microsecond=0) - first[1].replace(second=0, microsecond=0)).total_seconds()
        line = Text(no_wrap=True, overflow=theme.ELLIP).append("drift ", theme.FAINT)
        vals = [(x[1] - first[1]).total_seconds() / 60 for x in dr]
        k = max(8, cw - 44)
        if len(vals) > k:                                    # the whole history, evenly sampled, the newest kept
            vals = [vals[round(i * (len(vals) - 1) / (k - 1))] for i in range(k)]
        line.append_text(widgets.sparkline(vals))
        # (each end as predicted when that dive finished: the legend's "dives end" is now's, live dive included)
        line.append(f" {textfmt.fmt_when(first[1], now)} (dive {first[2]}) {theme.ARROW} {textfmt.fmt_when(last[1], now)} (dive {last[2]})", theme.VALUE)
        line.append(f" {'+' if mv >= 0 else '-'}{textfmt.fmt_dur(abs(mv))}", theme.WARN if mv > 600 else theme.OK if mv < -600 else theme.DIM)
        rows.append(line)
    elif dives:
        rows.append(Text("drift of the predicted end: once two dives calibrate it", theme.FAINT))
    return widgets.panel("burn-down", Group(*rows), note="dives remaining; dives only")
