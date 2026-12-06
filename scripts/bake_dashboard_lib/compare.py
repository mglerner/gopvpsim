"""One spread against SP rank 1: gained / lost matchups (+) and the comparison popup (p)."""
import dataclasses
import time

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import textfmt, theme, motion, hitmap, widgets, uistate, summary, ordering, plots


GAINS = ("best", "most")                             # + cycles: best avg vs SP rank 1, most won vs SP rank 1, off


def tie_note(ms, key):
    """'(tied with N others at X)' when the `key` highlight (best avg / most won) is one of a tie, else ''."""
    n = ms.get(f"{key}_tied", 0) if key in ("best", "most") else 0
    if not n:
        return ""
    at = f"{ms['best_avg']:.1f} avg" if key == "best" else f"{ms['most_wins']} won"
    return f"(tied with {n} other{'s' if n != 1 else ''} at {at})"


def gains_cycle(ui, s):
    """+: off -> best avg -> most won -> off, skipping a state whose spread is SP rank 1 on the shown
    dive (nothing gained or lost: both coincide, one press goes straight back to off); with both
    skipped from off, a footer message instead."""
    rep = dataclasses.replace
    seq = [None, *GAINS]
    nxt = seq[(seq.index(ui.gains) + 1) % len(seq)] if ui.gains in seq else None
    d = ordering.browse_shown(s, ui) if s.get("browse") else uistate.block_pick(s, ui.sel)
    st, sm = summary.chart_state(s, d) if d is not None and d.state == "done" else ("none", None)
    if st != "ok" or not sm.get("movesets"):
        return rep(ui, gains=nxt)
    ms = sm["movesets"][ui.ms % len(sm["movesets"])]
    while nxt is not None and ms[nxt] == ms["sp1"]:
        nxt = seq[(seq.index(nxt) + 1) % len(seq)]
    if nxt is None and ui.gains is None:
        return rep(ui, msg="+: best avg and most won are SP rank 1 here: no matchups gained or lost", msg_at=time.time())
    return rep(ui, gains=nxt)


def gains_data(sm, mi, key, blob=None):
    """(compare_lists of the `key` highlight against SP rank 1, its stats, SP1's stats) or None while
    the summary has no per-matchup scores (an older format: rebuilt in the background) and, for a
    best-avg highlight tie_safe moved off the summary's rows, while the --_spread helper's file for
    it (blob given) is not cached yet."""
    ms = sm["movesets"][mi]
    extra = {}
    if blob is not None:
        for i in (ms[key], ms["sp1"]):
            if score_rows(sm, mi, i) is None and (r := summary.load_spread(blob, mi, i)) is not None:
                extra[i] = r
    cl = compare_lists(sm, mi, ms[key], ms["sp1"], extra)
    if cl is None:
        return None
    ivs = sm["arrays"].get(f"ivs{mi}")
    return cl, (ivs[ms[key]] if ivs is not None else None), (ivs[ms["sp1"]] if ivs is not None else None)


def gains_rows(s, d, ui, width, room):
    """The details column's gained / lost list (the + key): what the best-avg (again: most-won) spread
    wins that SP rank 1 does not (score > 500 against <= 500: an exact 500 is not a win) and the
    reverse, gained first, each (opponent, shields as the page labels them, SP rank 1's score ->
    this spread's), with the counts, the net and both spreads' Atk / Def / HP."""
    if not ui or not ui.gains or d is None or d.state != "done":
        return []
    st, sm = summary.chart_state(s, d)
    if st != "ok":
        return []
    mi = ui.ms % len(sm["movesets"])
    key = ui.gains
    name = dict(plots.HL)[key]
    if sm["movesets"][mi][key] == sm["movesets"][mi]["sp1"]:     # the same spread: nothing to list
        return [Text(f"{name} is SP rank 1 here: no matchups gained or lost", theme.FAINT, no_wrap=True, overflow=theme.ELLIP)][:max(1, room)]
    blob = summary.dive_blob(s, d)
    g = gains_data(sm, mi, key, blob)
    head = Text(f"{name} vs SP rank 1", f"bold {theme.ACCENT}")
    tie = tie_note(sm["movesets"][mi], key)
    if tie:                                          # the one shown is the lowest index of a tie, said so
        head.append(f"  {tie}", theme.WARN)
    head.append("   + : " + ("most won" if key == "best" else "off"), theme.FAINT)
    head = widgets.wrap_spans(head, width)                  # (the tie note must not be cut)
    if g is None and f"hl{mi}" in sm["arrays"] and blob is not None:   # a tied best moved off the summary's rows:
        summary.want_spreads(blob, mi, [sm["movesets"][mi][key]])                # the helper reads its scores (as p does)
        st_ = summary.spread_status(blob, mi, [sm["movesets"][mi][key]]) or "comparing..."
        return [*head, *widgets.wrap_spans(Text(st_, f"italic {theme.ACCENT}" if st_.startswith("comparing") else theme.WARN), width)]
    if g is None:                                    # (an older summary: --watch rebuilds it, print-once --chart too)
        how = "rebuilding it in the background" if motion.ANIM["watch"] else "--chart rebuilds it"
        return [*head, *widgets.wrap_spans(Text(f"per-matchup scores need a newer summary: {how}", f"italic {theme.FAINT}"), width)]
    cl, a, b = g
    ms = sm["movesets"][mi]
    out = list(head)
    if a is not None:
        wide = width >= 50                           # the IVs column (16) only where it fits: under 50 the
        out.append(Text(f"{'':9}{'IVs':>14}  " if wide else f"{'':9}", theme.FAINT)     # stats lost their HP
                   .append(f"{'Atk':>7} {'Def':>7} {'HP':>4}", theme.FAINT))            # (the legend has the IVs)
        for lab, r, col in ((name, a, theme.INK), ("SP rank 1", b, theme.VALUE)):
            out.append(Text(f"{lab:<9}", theme.DIM).append(f"{summary.iv_label(r):>14}  " if wide else "", f"bold {col}")
                       .append(f"{float(r[5]):>7.2f} {float(r[6]):>7.2f} {int(r[7]):>4}", col))
    else:
        out.append(Text(f"{name} {ms['labels'].get(str(ms[key]), '?')}  SP rank 1 {ms['labels'].get(str(ms['sp1']), '?')}", theme.VALUE))
    ng, nl = len(cl["gains"]), len(cl["losses"])
    out.extend(widgets.wrap_spans(Text(f"gains {ng}", f"bold {theme.OK}").append("  ").append(f"losses {nl}", f"bold {theme.RED}").append("  net ", theme.FAINT)
                          .append_text(_signed(ng - nl, "{:+d}")).append(f"   wins > 500, {summary.MODE_TEXT.get(cl['mode'], cl['mode'])}", theme.FAINT),
                          width))
    left = max(2, room - len(out))
    kg = min(ng, max(1, left // 2)) if nl else min(ng, left)
    kl = min(nl, left - kg - (ng > kg) - (nl > left - kg - (ng > kg)))
    for sign, items, k, col in (("+", cl["gains"], kg, theme.OK), ("-", cl["losses"], kl, theme.RED)):
        for o, sc, x, y in items[:max(0, k)]:
            out.append(Text.assemble((f"{sign} ", f"bold {col}"), (f"{o[:24]:<24} ", theme.VALUE), (f"{sc:>4}  ", theme.FAINT),
                                     (f"{x:>3} ", theme.DIM), (f"{theme.ARROW} ", theme.FAINT), (f"{y:>3}", f"bold {col}")))
        if len(items) > max(0, k):
            out.append(Text(f"  +{len(items) - max(0, k)} more {'gained' if sign == '+' else 'lost'}", theme.FAINT))
    for x in out:
        x.no_wrap, x.overflow = True, theme.ELLIP
    return out[:max(1, room)]


def gains_md(s, d):
    """The marks file's optional section for one marked dive: best avg and most won against SP rank 1,
    gained then lost. [] without the per-matchup scores."""
    st, sm = summary.chart_state(s, d)
    if st != "ok":
        return []
    out = []
    for key in GAINS:
        g = gains_data(sm, 0, key, summary.dive_blob(s, d))
        if g is None:
            return []
        cl, a, b = g
        name = dict(plots.HL)[key]
        ms = sm["movesets"][0]
        out += ["", f"### {textfmt.short_slug(d.slug)}: {name} {ms['labels'].get(str(ms[key]), '?')} vs SP rank 1 "
                    f"{ms['labels'].get(str(ms['sp1']), '?')} (moveset 1)", "",
                f"gains {len(cl['gains'])}, losses {len(cl['losses'])}, net {len(cl['gains']) - len(cl['losses']):+d} "
                f"(a win is a score > 500; {summary.MODE_TEXT.get(cl['mode'], cl['mode'])})", ""]
        rows = [["gained", o, sc, str(x), str(y)] for o, sc, x, y in cl["gains"]] + \
               [["lost", o, sc, str(x), str(y)] for o, sc, x, y in cl["losses"]]
        out += textfmt.md_table(["", "opponent", "shields", "SP rank 1", name], rows, right=(3, 4))
    return out


HL_KEYS = [k for k, _ in plots.HL]                         # the order of the summary's hl / hlw rows


def popup_dive(s, ui):
    """(dive, summary) the popup is about, or (None, None)."""
    if not ui.popup:
        return None, None
    d = next((x for x in s["dives"] if x.slug == ui.popup[0]), None)
    st, sm = summary.chart_state(s, d) if d is not None else ("none", None)
    return (d, sm) if st == "ok" else (d, None)


SAME_MSG = "SP rank 1 is also the best average and wins the most: nothing to compare"


def popup_cands(ms):
    """The spreads p compares against SP rank 1, in p's order: best avg, then most won, each only
    when it is not SP rank 1 itself (and most won only when it is not also the best avg)."""
    out = []
    for k in ("best", "most"):
        if ms[k] != ms["sp1"] and ms[k] not in out:
            out.append(ms[k])
    return out


def popup_cycle(ui, s):
    """p: open the popup on the shown dive's best-avg spread against SP rank 1; again (on the same
    dive): the most-won spread; again: best avg. A spread that IS SP rank 1 is skipped (never a
    spread against itself): with one candidate a second p closes; with none, a footer message."""
    rep = dataclasses.replace
    d = ordering.browse_shown(s, ui) if s.get("browse") else uistate.block_pick(s, ui.sel)
    st, sm = summary.chart_state(s, d) if d is not None else ("none", None)
    if st != "ok":
        return rep(ui, popup=None, msg="no chart summary for this dive yet: nothing to compare", msg_at=time.time())
    mi = ui.ms % len(sm["movesets"])
    ms = sm["movesets"][mi]
    cands = popup_cands(ms)
    if not cands:
        return rep(ui, popup=None, msg=SAME_MSG, msg_at=time.time())
    cur = ui.popup
    if cur and cur[0] == d.slug and cur[1] == mi and cur[3] == ms["sp1"] and cur[2] in cands:
        i = cands.index(cur[2]) + 1
        if len(cands) == 1:                          # the only candidate: p again closes
            return rep(ui, popup=None)
        nxt = cands[i % len(cands)]
    else:
        nxt = cands[0]
    return rep(ui, popup=(d.slug, mi, nxt, ms["sp1"], 0))


def open_popup(ui, s, d, mi, idx):
    """The popup for spread idx of dive d's moveset mi against SP rank 1 (SP rank 1 itself: against
    the best-avg spread, the other way round). Asks the helper for a summary with the comparison
    data when this one predates it."""
    sm = summary.chart_state(s, d)[1]
    ms = sm["movesets"][mi]
    vs = ms["sp1"]
    if idx == ms["sp1"]:                             # SP rank 1 itself: against the first spread that is not it
        cands = popup_cands(ms)
        if not cands:
            return dataclasses.replace(ui, popup=None, msg=SAME_MSG, msg_at=time.time())
        vs = cands[0]
    blob = summary.dive_blob(s, d)
    if f"hl{mi}" not in sm.get("arrays", {}) and blob is not None:
        summary._JOBS.setdefault("upgrade", set()).add(str(blob))
    hls = set(summary.hl_ids(ms))
    if blob is not None and not {int(idx), int(vs)} <= hls:
        # a spread that is not a highlight: the --_spread helper reads its scores (and SP rank 1's
        # too while the summary is an older one without the highlights' rows)
        have = f"hl{mi}" in sm.get("arrays", {})
        summary.want_spreads(blob, mi, [i for i in (int(idx), int(vs)) if not (have and i in hls)])
    return dataclasses.replace(ui, popup=(d.slug, mi, int(idx), int(vs), 0))


def _signed(v, fmt="{:+.1f}", good_up=True):
    """A signed delta as Text, coloured by meaning (OK better, RED worse, FAINT none)."""
    txt = fmt.format(v)
    if txt.lstrip("+-").rstrip("%").strip("0.") == "":          # (as printed: "+0.00%" is a zero too)
        return Text(fmt.format(0).replace("-", "+"), theme.FAINT)
    better = (v > 0) == good_up
    return Text(txt + (" ▴" if v > 0 else " ▾") if not theme.ASCII else txt, f"bold {theme.OK}" if better else f"bold {theme.RED}")


def score_rows(sm, mi, idx, extra=None):
    """(avg-mode row, wins-mode row) of spread idx's per-matchup scores: from the summary when it is
    one of the three highlights (v3), else from extra {idx: rows} (load_spread), else None."""
    A = sm.get("arrays", {})
    ms = sm["movesets"][mi]
    ids = summary.hl_ids(ms)
    if f"hl{mi}" in A and idx in ids:
        r = ids.index(idx)
        hw = A.get(f"hlw{mi}")
        return A[f"hl{mi}"][r], (A[f"hl{mi}"] if hw is None else hw)[r]
    return (extra or {}).get(idx)


def compare_lists(sm, mi, a, b, extra=None):
    """The per-matchup comparison of spread a against b, when both spreads' scores are at hand (the
    three highlights from the summary, any other spread from extra, the --_spread helper's rows):
    {gains, losses: [(opponent, scenario, b score, a score)], per_scen: [net], swings: [...], mode}
    or None. A gain: a matchup a wins (score > 500, the wins mode) and b does not."""
    import numpy as np
    ms = sm["movesets"][mi]
    pa, pb = score_rows(sm, mi, a, extra), score_rows(sm, mi, b, extra)
    if pa is None or pb is None:
        return None
    n_s, n_o = sm["n_scen"], sm["n_opp"]
    la, lb = np.asarray(pa[0]).astype(int), np.asarray(pb[0]).astype(int)
    xa, xb = np.asarray(pa[1]).astype(int), np.asarray(pb[1]).astype(int)
    wa, wb = xa > 500, xb > 500
    opp = sm.get("opp_names") or [f"opp {i + 1}" for i in range(n_o)]
    scen = sm.get("scen") or [str(i) for i in range(n_s)]

    def row(k):
        return (opp[k % n_o], scen[k // n_o], int(xb[k]), int(xa[k]))
    gains = sorted((row(k) for k in np.nonzero(wa & ~wb)[0]), key=lambda r: -(r[3] - r[2]))
    losses = sorted((row(k) for k in np.nonzero(wb & ~wa)[0]), key=lambda r: r[3] - r[2])
    per = [int(wa[i * n_o:(i + 1) * n_o].sum()) - int(wb[i * n_o:(i + 1) * n_o].sum()) for i in range(n_s)]
    d = la - lb
    order = np.argsort(-np.abs(d), kind="stable")[:6]
    swings = [(opp[k % n_o], scen[k // n_o], int(lb[k]), int(la[k])) for k in order if d[k]]
    return {"gains": gains, "losses": losses, "per_scen": per, "scen": scen, "swings": swings,
            "mode": ms.get("mode_wins"), "mode_avg": ms.get("mode_avg")}


def popup_panel(s, ui, width, height):
    """The comparison popup's panel: spread a (ui.popup) against b side by side (IVs, level, CP,
    Atk / Def / HP, stat product and its rank, average score, matchups won, deltas signed and
    coloured), then what it gains and loses against b, matchup by matchup (when the summary keeps
    both spreads' scores), the per-scenario net wins and the biggest single swings; scrolled by
    ui.popup[4]. Every row is a hit target ('pop', ...)."""
    d, sm = popup_dive(s, ui)
    slug, mi, a, b, scroll = ui.popup
    if sm is None:
        body = [Text("no chart summary for this dive", theme.FAINT)]
        return Panel(Group(*body), title=widgets.badge("compare", solid=True), title_align="left", box=theme.BOX, border_style=theme.ACCENT,
                     style=hitmap.hot(None if theme.MONO else f"on {theme.BAND}", "pop"), width=width, padding=(0, 1))
    mi %= len(sm["movesets"])
    ms, A = sm["movesets"][mi], sm["arrays"]
    names = {ms["sp1"]: "SP rank 1", ms["best"]: "best avg", ms["most"]: "most won"}
    na, nb = names.get(a, f"SP rank {int(A[f'rank{mi}'][a])}"), names.get(b, f"SP rank {int(A[f'rank{mi}'][b])}")
    ivs = A.get(f"ivs{mi}")
    tot = sm["n_scen"] * sm["n_opp"]
    g = Table.grid(padding=(0, 2))
    g.add_column(justify="right", style=theme.FAINT, no_wrap=True)
    g.add_column(justify="right", no_wrap=True)
    g.add_column(justify="right", no_wrap=True)
    g.add_column(justify="left", no_wrap=True)
    g.add_row("", Text(na, f"bold {theme.ACC_BRIGHT}"), Text(nb, f"bold {theme.VALUE}"), Text("delta", theme.FAINT))

    def lab(i):
        return summary.iv_label(ivs[i]) if ivs is not None else ms["labels"].get(str(i), "?")
    g.add_row("IVs @ level", Text(lab(a), f"bold {theme.INK}"), Text(lab(b), theme.VALUE), "")
    if ivs is not None:
        for name, col, fmt, up in (("CP", 4, "{:+.0f}", True), ("Atk", 5, "{:+.2f}", True), ("Def", 6, "{:+.2f}", True),
                                   ("HP", 7, "{:+.0f}", True)):
            va, vb = float(ivs[a][col]), float(ivs[b][col])
            f1 = "{:.0f}" if col in (4, 7) else "{:.2f}"
            pa, pb = f1.format(va), f1.format(vb)             # the delta from the printed values: they agree
            g.add_row(name, Text(pa, theme.INK), Text(pb, theme.VALUE), _signed(float(pa) - float(pb), fmt, up))
        spa = float(ivs[a][5]) * float(ivs[a][6]) * float(ivs[a][7])
        spb = float(ivs[b][5]) * float(ivs[b][6]) * float(ivs[b][7])
        g.add_row("stat product", Text(f"{spa:,.0f}", theme.INK), Text(f"{spb:,.0f}", theme.VALUE),
                  _signed(100 * (spa - spb) / spb if spb else 0.0, "{:+.2f}%"))
    ra, rb_ = int(A[f"rank{mi}"][a]), int(A[f"rank{mi}"][b])
    g.add_row("SP rank", Text(str(ra), theme.INK), Text(str(rb_), theme.VALUE), _signed(ra - rb_, "{:+d}", False) if ra != rb_ else Text("+0", theme.FAINT))
    pa, pb = f"{float(A[f'avg{mi}'][a]):.1f}", f"{float(A[f'avg{mi}'][b]):.1f}"
    g.add_row("avg score", Text(pa, f"bold {theme.INK}"), Text(pb, theme.VALUE), _signed(float(pa) - float(pb)))
    wa_, wb_ = int(A[f"wins{mi}"][a]), int(A[f"wins{mi}"][b])
    g.add_row("matchups won", Text(f"{wa_}/{tot}", f"bold {theme.INK}"), Text(f"{wb_}/{tot}", theme.VALUE), _signed(wa_ - wb_, "{:+d}"))
    iw = width - 4                                   # inside the border and the padding: prose wraps, never cut
    rows = widgets.wrap_spans(Text.assemble((f"{textfmt.short_slug(slug)}", f"bold {theme.INK}"), (f"  moveset {mi + 1}/{len(sm['movesets'])} ", theme.ACC_BRIGHT),
                                    (ms.get("pretty") or "", theme.DIM)), iw)
    for x in (na, nb):                               # the highlight is the lowest index of a tie: said so
        t = tie_note(ms, {"best avg": "best", "most won": "most"}.get(x, ""))
        if t:
            rows += widgets.wrap_spans(Text(f"{x} {t}", theme.WARN), iw)
    rows.append(g)
    blob = summary.dive_blob(s, d)
    extra = {}
    for i in (a, b):                                 # a spread that is not a highlight: the helper's rows
        r = summary.load_spread(blob, mi, i) if blob is not None and score_rows(sm, mi, i) is None else None
        if r is not None:
            extra[i] = r
    cl = compare_lists(sm, mi, a, b, extra)
    rebuild = "rebuilding it in the background (this popup fills in)" if summary._JOBS["on"] else "--watch or --chart rebuilds it"
    # an older summary: what it lacks, said under the grid in wrapped prose (in the grid's delta
    # column it squeezed the other columns into ellipses at 80x24)
    lacks = (["the IVs of other spreads, CP and stats"] if ivs is None else []) + \
        (["opponent names (shown as opp 1, opp 2, ... in the summary's order)"] if cl is not None and not sm.get("opp_names") else [])
    if lacks:
        rows += widgets.wrap_spans(Text(f"{' and '.join(lacks)} come with a newer summary: {rebuild}", f"italic {theme.FAINT}"), iw)
    n_fixed = len(rows) - 1 + g.row_count
    lst = []
    if cl is None:
        if {a, b} <= set(summary.hl_ids(ms)):                # highlights, from an older summary
            why = Text("the per-matchup lists come with a newer summary: " + rebuild, f"italic {theme.FAINT}")
        elif blob is None:
            why = Text("no replay blob named in the log: no per-matchup lists for this spread", f"italic {theme.FAINT}")
        else:
            st_ = summary.spread_status(blob, mi, [i for i in (a, b) if score_rows(sm, mi, i, extra) is None]) or "comparing..."
            why = Text(st_, f"italic {theme.ACCENT}" if st_.startswith("comparing") else theme.WARN)
        lst += widgets.wrap_spans(why, iw)
    else:
        ng, nl = len(cl["gains"]), len(cl["losses"])
        head = Text.assemble((f"gains {ng}", f"bold {theme.OK}"), ("  ", ""), (f"losses {nl}", f"bold {theme.RED}"), ("  net ", theme.FAINT))
        head.append_text(_signed(ng - nl, "{:+d}"))
        head.append(f"   matchups won (> 500, {summary.MODE_TEXT.get(cl['mode'], cl['mode'])}) vs {nb}", theme.FAINT)
        lst += widgets.wrap_spans(head, iw)
        strip = Text("by shields  ", theme.FAINT)
        top = max([abs(x) for x in cl["per_scen"]] + [1])
        for lab_, v in zip(cl["scen"], cl["per_scen"]):
            bar = theme.EIGHTHS[max(1, round(abs(v) / top * 8))] if v and not theme.ASCII else ("+" if v > 0 else "-" if v < 0 else ".")
            strip.append(f"{lab_} ", theme.FAINT).append(bar, theme.OK if v > 0 else theme.RED if v < 0 else theme.FAINT)
            strip.append(f"{v:+d}  " if v else "0  ", theme.OK if v > 0 else theme.RED if v < 0 else theme.FAINT)
        lst += widgets.wrap_spans(strip, iw)
        for title, items, col in (("gains", cl["gains"], theme.OK), ("losses", cl["losses"], theme.RED)):
            if items:
                lst.append(Text(f"{title}  ", f"bold {col}").append(f"opponent, shields: {nb} {theme.ARROW} {na}", theme.FAINT))
            for o, sc, x, y in items:
                lst.append(hitmap.tag(Text.assemble((f"  {o[:28]:<28} ", theme.VALUE), (f"{sc:>4}  ", theme.FAINT), (f"{x:>4} ", theme.DIM),
                                             (f"{theme.ARROW} ", theme.FAINT), (f"{y:>4}", f"bold {col}"), (f"  {y - x:+d}", col)),
                               "pop", "row", o, sc))
        if cl["swings"]:
            lst.append(Text("biggest single swings (avg-mode score)", f"bold {theme.ACCENT}"))
            for o, sc, x, y in cl["swings"]:
                lst.append(hitmap.tag(Text.assemble((f"  {o[:28]:<28} ", theme.VALUE), (f"{sc:>4}  ", theme.FAINT), (f"{x:>4} ", theme.DIM),
                                             (f"{theme.ARROW} ", theme.FAINT), (f"{y:>4}", f"bold {theme.OK if y > x else theme.RED}"), (f"  {y - x:+d}", theme.FAINT)),
                               "pop", "row", o, sc))
    fixed = n_fixed + 2 + 1                          # the rows above, the stats grid, the borders, a blank
    room = max(3, height - fixed)
    scroll = max(0, min(scroll, max(0, len(lst) - room)))
    shown = lst[scroll:scroll + room]
    more = len(lst) - scroll - len(shown)
    if scroll or more:
        shown = shown[:-1] + [Text(f"{'↑' if not theme.ASCII else '^'} {scroll} above   {'↓' if not theme.ASCII else 'v'} {more + 1} below   "
                                   f"(arrows / wheel)", f"italic {theme.FAINT}")]
    for r in shown:
        r.no_wrap, r.overflow = True, theme.ELLIP
    note = Text(" esc ", f"bold {theme.BAR_BG} on {theme.ACCENT}")
    title = widgets.badge(f"compare  {na}  vs  {nb}", solid=True)
    return Panel(Group(*rows, Text(""), *shown), title=title, title_align="left", subtitle=hitmap.tag(note, "pop", "close"),
                 subtitle_align="right", box=theme.BOX, border_style=theme.ACCENT,
                 style=hitmap.hot(None if theme.MONO else f"on {theme.BAND}", "pop"), width=width, padding=(0, 1))


def popup_render(s, console, ui):
    """(lines, x0, y0) of the popup centred on the screen, or None."""
    W, H = console.width, console.height
    pw = min(W - 2, 100)
    ph = max(8, min(H - 2, 36))
    p = popup_panel(s, ui, pw, ph)
    r = theme.Asciify(p) if theme.ASCII else p
    lines = console.render_lines(r, console.options.update(width=pw, height=None))[:ph]
    return lines, (W - pw) // 2, max(0, (H - len(lines)) // 2)
