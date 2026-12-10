"""The LED strip: one cell per dive, the neighbour ribbon, the legend, the caption."""
import math
import re
import statistics

from rich.cells import cell_len
from rich.console import Group
from rich.style import Style
from rich.text import Text

from . import textfmt, theme, motion, hitmap, widgets, snapshot, uistate, pokedata, summary, spgap, finder


def _done_shade(s):
    """dive slug -> 0..1 (fast = 0, slow = 1) within its league, on a log scale between the
    league's fastest dive and its 90th percentile, so one sleep-inflated dive does not flatten
    the rest (the LED fades dim -> bright inside the league's hue)."""
    out = {}
    for lg in {d.league for d in s["dives"]}:
        mins = sorted(d.minutes for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes and d.minutes > 0)
        if not mins:
            continue
        lo = mins[0]
        hi = max(mins[int(0.9 * (len(mins) - 1))], lo * 1.2)
        for d in s["dives"]:
            if d.league == lg and d.state == "done" and d.minutes:
                out[d.slug] = max(0.0, min(1.0, math.log(max(d.minutes, lo) / lo) / math.log(hi / lo)))
    return out


def league_ref(s):
    """{league: the minutes a 'heavy' dive of that league is measured against}: the median of its
    finished, not-slept dives, else of its predictions (while none of it has finished)."""
    pred = s["thr"].get("pred") or {}
    out = {}
    for lg in {d.league for d in s["dives"]}:
        done = [d.minutes for d in s["dives"] if d.league == lg and d.state == "done" and d.minutes and not d.slept]
        pr = done or [m for m in (pred.get(d.slug, (None, None))[0] for d in s["dives"] if d.league == lg) if m]
        if pr:
            out[lg] = statistics.median(pr)
    return out


def heavy_x(d, s, ref=None):
    """How many times its league's median (league_ref) a dive took (finished) or is predicted to
    take (waiting, live), when that is at least 2; else None."""
    ref = league_ref(s) if ref is None else ref
    r = ref.get(d.league)
    m = d.minutes if d.state == "done" else (s["thr"].get("pred") or {}).get(d.slug, (None, None))[0]
    return m / r if r and m and m >= 2 * r else None


def led_cell(d, state, sel, shimmer, shade, is_next, heavy=False, league=None, marked=False, gap_mode=False, prev=False):
    """(glyph, style) of one LED. Done: the league's hue, dim (fast) -> bright (slow); live:
    white with its own glyph (breathing in --watch); next / waiting / heavy waiting: grey glyphs
    (heavy: a bigger dot in the league's text tint); warned / failed: their glyphs."""
    lg = league or (d.league if d is not None else None)
    if state == "failed":
        ch, st = theme.G_BAD, Style(color=theme.RED, bold=True)
    elif state == "running":
        ch = theme.LIVE_G                              # its own glyph in every mode, not colour alone
        st = Style(color=theme.mix(theme.RUN_DARK, theme.RUN_BRIGHT, theme.breathe()) if shimmer else theme.RUN_BRIGHT, bold=True,
                   bgcolor=None if theme.ASCII or theme.MONO else (theme.mix(theme.TROUGH, "#ffffff", 0.06 + 0.2 * theme.breathe(2)) if shimmer else theme.LIVE_TRACK))
    elif state == "done" and d is not None and snapshot.real_warnings(d):
        ch, st = theme.G_WARN, Style(color=theme.WARN)
    elif state == "done" and gap_mode and (d is None or d.slug not in shade):
        ch, st = theme.G_NOSUM, Style(color=theme.LEAGUE_LED.get(lg, (theme.DONE_DARK,))[0])   # v: a gap mode, no summary yet: never 0
    elif state == "done":
        dark, bright = theme.LEAGUE_LED.get(lg, (theme.DONE_DARK, theme.DONE_BRIGHT))
        ch, st = theme.LED, Style(color=theme.mix(dark, bright, shade.get(d.slug, 0.5) if d is not None else 0.5))
    elif is_next:
        ch, st = theme.G_NEXT, Style(color=theme.NEXT_C)
    elif heavy:
        ch, st = theme.G_HEAVY, Style(color=theme.league_text(lg), bold=True)
    else:
        ch, st = theme.SOCKET, Style(color=theme.SOCKET_C)
    if marked and (state in ("failed", "running") or ch == theme.G_WARN):
        st += Style(underline=True)                  # x on a failed / live / warned dive: its glyph stays
    elif marked:
        ch = theme.G_MARK                                  # x: marked (the colour still tells the state)
    if prev and not theme.ASCII and not theme.MONO:              # Tab's target (ui.prev): underlined
        st += Style(underline=True)
    if sel:
        st = Style(reverse=True) if theme.MONO else st + Style(bgcolor=theme.ACC_BRIGHT, color=theme.BAR_BG)
    return ch, st


def led_layout(s, width):
    """The LED strip's geometry, shared by leds_panel and the arrow keys (so Up / Down move one
    screen line, as drawn): the label width, LEDs per line, the gap rule, and the screen lines
    [(league, [ids])] where an id is a dive slug or 'ml:i' (the i-th Master guide)."""
    dives = s["dives"]
    ml = s.get("ml") or {}
    leagues = [lg for lg in ("Cup", "Great", "Ultra", "Master", "?") if any(d.league == lg for d in dives)]
    n_ml = ml.get("n") or 0
    if ml.get("not_run") or "Master" in leagues:
        n_ml = 0
    sizes = [sum(d.league == lg for d in dives) for lg in leagues] + ([n_ml] if n_ml else [])
    mx = meta_row_info(s)
    nw = max([len(str(x)) for x in sizes] + [len(str(ml.get("n") or 0)), 1])
    label_w = 7 + 2 * nw + 2                   # "Master " + "nn/nn" + " ": one width for every row
    avail = max(1, width - 4 - label_w)
    # two cells per dive when every league still fits on one row with its gaps (190: 78 Ultra take
    # 163 of 172): a bigger click target, and the duration shade reads; else one
    cw = 2 if sizes and all(2 * n + (n - 1) // 10 <= avail for n in sizes) else 1
    # a gap every 10 LEDs, unless dropping the gaps keeps some league on one row; then no gaps
    # anywhere (one look for the whole strip)
    gaps = cw == 2 or not any(n + (n - 1) // 10 > avail >= n for n in sizes)
    per_row = max(sizes) if cw == 2 else avail if not gaps else (max(1, (avail + 1) // 11) * 10 if avail >= 10 else max(1, avail))
    lines = []
    for lg in leagues:
        ids = [d.slug for d in dives if d.league == lg]
        lines += [(lg, ids[r0:r0 + per_row]) for r0 in range(0, len(ids), per_row)]
    ids = [f"ml:{i}" for i in range(1, n_ml + 1)]
    lines += [("Master", ids[r0:r0 + per_row]) for r0 in range(0, len(ids), per_row)]
    return {"nw": nw, "label_w": label_w, "avail": avail, "gaps": gaps, "per_row": per_row, "lines": lines, "cw": cw, "meta": mx}


def meta_row_info(s):
    """The dives panel's Meta row (the Meta Explorer step: one cell per exported replay blob), or
    None when there is nothing to say: {'n', 'items' [ok, ...], 'state', 'guess'}. n: the export's
    own count once it logs one; before that the dives listed (it exports one blob per dive baked:
    'guess'). No row for a chain that ended without reaching the step (a log from before it existed)."""
    p = s.get("parser")
    st = next((x for x in s.get("steps") or [] if x.short == "Meta Explorer"), None)
    if p is None or st is None or not s["dives"]:
        return None
    if st.state == "pending" and s["chain"]["result"] not in ("running", "stalled"):
        return None
    me = p.meta
    k = len(me["items"])
    if st.state != "pending" and me["n"] is None and not k:
        return None                              # the step ran and logged no blob (an old export): nothing to draw
    n = me["n"] if me["n"] is not None else k if st.state in ("done", "warn") else max(k, len(s["dives"]))
    return {"n": n, "items": list(me["items"]), "state": st.state, "guess": me["n"] is None and st.state not in ("done", "warn")}


def _meta_rows(mx, L, inner, fold, shimmer):
    """The Meta row, always ONE screen line (it must not cost a short screen more than that): one
    cell per blob, a gap every 10 when that fits, no gaps when only that fits, else a meter of the
    blobs done; a meter too when the step is done without a failure and finished rows fold. Not
    selectable: a blob is not a dive. Its count may be wider than the other rows' (one blob per
    dive of every league): the label takes the room from its own cells."""
    nw, label_w, avail = L["nw"], L["label_w"], L["avail"]
    n, items = mx["n"], mx["items"]
    lab = _league_label("Meta", sum(items), n, nw, label_w)
    if len(lab.plain) > label_w or not lab.plain.endswith(" "):
        lab.append(" ")                          # (a count wider than the label column: still one space before the cells)
    avail -= len(lab.plain) - label_w
    lab.no_wrap, lab.overflow = True, "crop"
    dark, bright = theme.LEAGUE_LED.get("Meta", (theme.DONE_DARK, theme.DONE_BRIGHT))
    if fold and mx["state"] in ("done", "warn") and all(items):
        note = Text(f"  all {n} exported", theme.DIM)
        return [lab.append_text(widgets.gradient(1.0, max(8, avail - len(note.plain)), dark, bright)).append_text(note)]
    hints = ["  waiting for the Meta Explorer step" + (" (count: the dives listed)" if mx["guess"] else ""), "  (waiting)"] \
        if mx["state"] == "pending" else []
    gaps = n + (n - 1) // 10 <= avail
    if n > avail:                                # too many blobs for one line of cells: a meter
        k = len(items)
        note = Text(f"  {items.count(False)} failed" if not all(items) else "", f"bold {theme.RED}")
        note.append(next((h for h in hints[1:]), ""), theme.FAINT)
        return [lab.append_text(widgets.gradient(k / n if n else 0.0, max(1, avail - len(note.plain)), dark, bright)).append_text(note)]
    for j in range(n):
        if gaps and j and j % 10 == 0:
            lab.append(" ")
        state = ("done" if items[j] else "failed") if j < len(items) else \
            "running" if mx["state"] == "running" and j == len(items) else "waiting"
        lab.append(*led_cell(None, state, False, shimmer, {}, False, league="Meta"))
    room = avail - n - ((n - 1) // 10 if gaps else 0)
    return [lab.append(next((h for h in hints if len(h) <= room), ""), theme.FAINT)]


def finished_leagues(s):
    """The leagues whose LED rows fold to a meter under the fold level: every dive done (the Master
    guides: the ML step done without a failure). The arrow keys skip them too (grid_move)."""
    ml = s.get("ml") or {}
    out = {lg for lg in {d.league for d in s["dives"]} if all(d.state == "done" for d in s["dives"] if d.league == lg)}
    if ml.get("state") in ("done", "warn") and not ml.get("fail") and not any(d.league == "Master" for d in s["dives"]):
        out.add("Master")
    return out


def _league_label(lg, done, n, nw, label_w):
    lab = Text(f"{lg:<6} ", f"bold {theme.league_text(lg)}").append(f"{done:>{nw}}/{n:<{nw}}" if n else f"{'?':>{nw}}", theme.DIM)
    return lab.append(" " * max(0, label_w - len(lab.plain)))


def rib_name(d):
    """A dive's name on the ribbon: the slug without '-league', and without its league word too
    when there is colour to say the league (MONO keeps it)."""
    name = textfmt.short_slug(d.slug)
    if not theme.MONO:
        name = re.sub(r"-(great|ultra|master)$", "", name)
    return name


G_TYPE = "▪"                     # a ribbon neighbour's type (its colour); none under --ascii / MONO


def rib_types(d):
    """A dive's species types for the ribbon ([] when unknown), kept with the gamemaster's index
    (_GM: read once, cleared with it; a dive's species never changes)."""
    memo = pokedata._GM.setdefault("rib", {})
    if d.slug not in memo:
        if len(memo) > 2000:
            memo.clear()
        try:
            memo[d.slug] = pokedata.species_types(pokedata.dive_species(d)[0])[:2]
        except Exception:
            memo[d.slug] = []
    return memo[d.slug]


def ribbon(s, width, sel=None, lit=frozenset(), hover=None, prev=None):
    """The neighbour ribbon: one line under the LED strip, the selected dive (else the live one,
    else the next waiting one, else the newest finished) in the middle and the dives either side of
    it by name, in bake order, as many as fit; finished names bright in their league's tint,
    waiting ones dim, the live one with its glyph, failed red; fading toward the edges; a divider
    where the league changes; '…' where more dives are cut off. Each name is a hit target
    ('rib', slug). lit: names to emphasise (search matches, a histogram bin's dives). The dive the
    details column shows (block_pick: the selection, else the newest finished) wears the chip."""
    dives = s["dives"]
    if not dives or width < 20:
        return None
    ids = [d.slug for d in dives]
    by = {d.slug: d for d in dives}
    centre = sel if sel in by else (s["live"].slug if s["live"] else
                                     next((d.slug for d in dives if d.state == "waiting"), None) or
                                     next((d.slug for d in reversed(dives) if d.state == "done"), ids[0]))
    k = ids.index(centre)
    shown = getattr(uistate.block_pick(s, sel), "slug", None)    # the chip: the dive the details column shows (with no
    more = "..." if theme.ASCII else "…"                      # selection the newest finished one, beside the live centre)
    edge_w = len(more) + 1                           # an edge's "… " / " …" (4 cells in --ascii, not 2)
    sep = f" {theme.DOT} "
    div = f" {theme.VBAR} "

    def piece(d, dist, far):
        fade = 1.0 - 0.55 * (dist / max(1, far))
        p = _piece(d, dist, far, fade)
        if dist and not (theme.MONO or theme.ASCII):             # a neighbour's types as small squares in their colours
            tys = rib_types(d)                       # (sprites-lite: one cell each, the name keeps its tint)
            if tys:
                q = Text()
                for ty in tys:
                    q.append(G_TYPE, hitmap.hot(theme.mix(theme.BG, pokedata.TYPE_C.get(ty, theme.FAINT), fade), "rib", d.slug))
                return q.append_text(p)
        return p

    def _piece(d, dist, far, fade):
        if d.state == "failed":
            txt, col = f"{theme.G_BAD} {rib_name(d)}", theme.RED
        elif d.state == "running":
            txt, col = f"{theme.LIVE_G} {rib_name(d)}", theme.RUN_BRIGHT
        elif d.state == "done":
            txt, col = rib_name(d), theme.league_text(d.league)
        else:
            txt, col = rib_name(d), theme.mix(theme.BG, theme.league_text(d.league), 0.62)
        if d.slug == shown:
            return Text(f"[ {txt} ]" if theme.MONO or theme.ASCII else f" {txt} ",
                        hitmap.hot(Style(reverse=True) if theme.MONO else f"bold {theme.BAR_BG} on {theme.ACC_BRIGHT}", "rib", d.slug))
        st = col if d.slug in lit or not dist else theme.mix(theme.BG, col, fade)
        if d.slug in lit or not dist:
            st = "bold " + st
        if theme.MONO:
            st = "bold" if not dist else ""
        if d.slug in lit:
            st += " underline"
        elif d.slug == prev and not theme.ASCII and not theme.MONO:      # Tab's target: a dim underline
            st = f"{theme.mix(theme.BG, col, 0.75)} underline"
        if hover == ("rib", d.slug) and not theme.MONO:
            st += f" on {theme.HEAD_BG}"
        return Text(txt, hitmap.hot(st.strip() or None, "rib", d.slug))
    mid = piece(by[centre], 0, 1)
    room = width - cell_len(mid.plain)
    half_l, half_r = room // 2, room - room // 2
    left, right = [], []
    used_l = used_r = 0
    far = 12
    for i in range(1, len(ids)):
        grew = False
        for side, j in (("r", k + i), ("l", k - i)):
            if not 0 <= j < len(ids):
                continue
            d = by[ids[j]]
            nb = by[ids[j - 1 if side == "r" else j + 1]]
            joint = div if d.league != nb.league else sep
            p = piece(d, i, far)
            w = cell_len(p.plain) + len(joint)
            if side == "r" and used_r + w <= half_r - edge_w:
                right.append((joint, nb.league != d.league, p))
                used_r += w
                grew = True
            elif side == "l" and used_l + w <= half_l - edge_w:
                left.append((joint, nb.league != d.league, p))
                used_l += w
                grew = True
        if not grew:
            break
    t = Text(no_wrap=True, overflow="crop")
    n_left = len(left)
    pad = half_l - used_l - (edge_w if k - n_left > 0 else 0)
    t.append(" " * max(0, pad))
    if k - n_left > 0:
        t.append(more + " ", theme.FAINT)
    for joint, edge, p in reversed(left):
        t.append_text(p).append(joint, f"bold {theme.FAINT}" if edge else theme.FAINT)
    t.append_text(mid)
    for joint, edge, p in right:
        t.append(joint, f"bold {theme.FAINT}" if edge else theme.FAINT).append_text(p)
    if k + len(right) < len(ids) - 1:
        t.append(" " + more, theme.FAINT)
    return t


def leds_panel(s, width, sel=None, shimmer=False, fold=False, legend=True, strip="time", marks=frozenset(),
               lit=frozenset(), rib=None, caption=None, prev=None, meta=False):
    """One LED per dive, a row group per league (its hue), a gap every 10; the Master row has one
    cell per ML IV guide. fold: finished leagues (nothing waiting or running, nothing failed)
    become one meter line. strip (v): a finished dive's brightness is its duration within its
    league, or its SP avg / wins gap over the bake's largest ('?' while it has no summary).
    Marked dives (x) show G_MARK. The strip is always in bake order. Each LED is a hit target
    ('led', id); lit: LEDs lit up (search matches, a clicked histogram bar's dives); rib: the
    neighbour ribbon line under the LEDs; caption: the bottom border's text (a hovered LED).
    meta: also the Meta row (the Meta Explorer step's blobs, _meta_rows); the layout asks for it
    on a tall screen only, where its one line is not taken from another panel."""
    dives = s["dives"]
    inner = width - 4
    ml = s.get("ml") or {}
    L = led_layout(s, width)
    nw, label_w, avail, gaps, per_row = L["nw"], L["label_w"], L["avail"], L["gaps"], L["per_row"]
    by = {d.slug: d for d in dives}
    status = {i: ok for i, _, ok, *_ in ml.get("items", [])}
    ml_next = max(status, default=0) + 1
    ref = league_ref(s)
    shade, top = (_done_shade(s), None) if strip == "time" else spgap.gap_shade(s, strip)
    nxt = None
    if s["chain"]["result"] in ("running", "stalled"):
        nxt = next((d for d in dives if d.state == "waiting"), None)
    rows, seen = [], set()
    # the league holding the selection never folds: its cell must stay visible on the strip
    sel_lg = "Master" if (sel or "").startswith("ml:") else next((d.league for d in dives if d.slug == sel), None)
    folds = finished_leagues(s) - {sel_lg}
    order = {x: i for i, x in enumerate(x for _, ids in L["lines"] for x in ids)} if motion._FX and motion.anim_on() else None

    def fold_note(lg, guides):
        """A folded league's words after its bar: the median of the dives that did not sleep (as
        the histograms say it), slept / warned counts."""
        if guides:
            return Text(f"  all {ml['n']} guides done", theme.DIM)
        group = [d for d in dives if d.league == lg]
        secs = sorted(snapshot.dive_secs(d) for d in group if d.minutes and not d.slept)
        n_sl = sum(1 for d in group if d.minutes and d.slept)
        note = Text(f"  all done, median {textfmt.fmt_secs(statistics.median(secs))}" if secs else "  all done", theme.DIM)
        if n_sl:
            note.append(f", {n_sl} slept left out", theme.DIM)
        n_warn = sum(1 for d in group if snapshot.real_warnings(d))
        if n_warn:
            note.append(f", {n_warn} warned", theme.WARN)
        return note
    notes = {lg: fold_note(lg, ids[0].startswith("ml:")) for lg, ids in L["lines"] if fold and lg in folds}
    # every folded bar one length (the longest note's room): a 100 % bar must not look shorter
    bar_w = max(8, inner - label_w - max((len(n.plain) for n in notes.values()), default=0))
    # the Meta row sits in chain order: after the dives, before the Master guides
    meta_rows = _meta_rows(L["meta"], L, inner, fold, shimmer) if meta and L["meta"] else []
    for lg, ids in L["lines"]:
        guides = ids[0].startswith("ml:")
        first = lg not in seen
        seen.add(lg)
        if lg == "Master" and first:
            rows += meta_rows
            meta_rows = []
        if guides:
            n_done, n_all = ml.get("done", 0), ml["n"]
        else:
            group = [d for d in dives if d.league == lg]
            n_done, n_all = sum(d.state == "done" for d in group), len(group)
        if fold and lg in folds:
            if first:
                lab = _league_label(lg, n_done, n_all, nw, label_w)
                dark, bright = theme.LEAGUE_LED.get(lg, (theme.DONE_DARK, theme.DONE_BRIGHT))
                rows.append(Text.assemble(lab, widgets.gradient(1.0, bar_w, dark, bright), notes[lg]))
            continue
        line = (Text.assemble(_league_label(lg, n_done, n_all, nw, label_w), no_wrap=True, overflow="crop") if first
                else Text(" " * label_w, no_wrap=True, overflow="crop"))
        for j, x in enumerate(ids):
            if gaps and j and j % 10 == 0 and per_row >= 10:
                line.append(" ")
            if guides:
                i = int(x[3:])
                state = ("done" if status[i] else "failed") if i in status else \
                    "running" if ml.get("state") == "running" and i == ml_next else "waiting"
                ch, st = led_cell(None, state, sel == x, shimmer, {}, False, league="Master", prev=prev == x)
            else:
                d = by[x]
                hv = d.state == "waiting" and heavy_x(d, s, ref) is not None
                ch, st = led_cell(d, d.state, sel == x, shimmer, shade, d is nxt, heavy=hv, marked=x in marks,
                                  gap_mode=strip != "time", prev=prev == x)
            if order is not None:                    # motion: a finished dive's ripple, a glide, the finish sweep
                st = motion.led_fx(x, order[x], st, order, lg)
            if x in lit and sel != x:                # a search match / a clicked bar's dive: lit up
                st = st + (Style(underline=True, bold=True) if theme.MONO else Style(bgcolor=theme.mix(theme.BG, theme.ACC_BRIGHT, 0.38), bold=True))
            if L["cw"] == 2:                         # two cells, one target: a done LED a wide block, the rest glyph + space
                ch = ("█▊" if ch == theme.LED and not theme.ASCII else ch + " ")
            line.append(ch, hitmap.hot(st, "led", x))
        rows.append(line)
    rows += meta_rows
    if not any(d.league == "Master" for d in dives) and not any(lg == "Master" for lg, _ in L["lines"]):
        lab = _league_label("Master", 0, 0, nw, label_w)
        if ml.get("not_run"):
            rows.append(lab.append(f"not run (chain {ml.get('chain_result')} before the ML step)", theme.FAINT))
        else:
            rows.append(lab.append("guide count unknown (no pool file; the step has not started)", theme.FAINT))
    elif ml.get("state") == "pending" and rows and "Master" in seen:
        room = label_w + avail - len(rows[-1].plain)   # (the Master row is the last one: the Meta row is above it)
        hints = (["  waiting for the ML step (count from the pool file)"] if ml.get("from_pool") else []) + \
            ["  waiting for the ML step", "  (waiting)"]
        rows[-1].append(next((h for h in hints if len(h) <= room), hints[-1]), theme.FAINT)
    if not dives:
        msg = "no dives listed yet" if s["parser"] else "no wrapper log found under userdata/logs/20??-??/overnight_*.log"
        rows.insert(0, Text(msg, theme.FAINT))
        if not ml.get("n") or ml.get("state") == "pending":
            rows = rows[:1]
    if rib is not None and dives:
        rows.append(rib)
    border_legend = None
    if legend and dives:                             # in the bottom border when it fits on one line (no body row;
        lgd = legend_row(strip, top, bool(marks), width=width - 6)     # a hovered LED's caption takes the border)
        if "\n" not in lgd.plain:
            border_legend = Text(" ").append_text(lgd).append(" ")
        else:
            rows.append(legend_row(strip, top, bool(marks), width=inner))
    note = " + ".join(f"{sum(d.league == lg for d in dives)} {lg}" for lg in ("Cup", "Great", "Ultra", "Master") if any(d.league == lg for d in dives))
    if dives and not any(d.league == "Master" for d in dives):
        note += " + Master not run" if ml.get("not_run") else f" + {ml.get('n') or '?'} Master guides"
    elif not dives and ml.get("n") and ml.get("state") != "pending":
        note = f"{ml['n']} Master guides"
    p = widgets.panel("dives", Group(*rows), note=note)
    if caption is not None or border_legend is not None:
        p.subtitle, p.subtitle_align = caption if caption is not None else border_legend, "left"
    return p


def legend_row(strip="time", top=None, marks=False, width=None, short=()):
    """The LED legend; its first two entries follow the strip mode (v). width: when it does not fit
    on one line, its entries take their short words one at a time (LEGEND_SHORT's order: a mark
    must not cost the page a row, and with it the footer), and only then does it break between
    entries (never inside one, never cut). short: the entry keys taking their next shorter words
    (a key twice: its shortest)."""
    if width is not None:
        best = None
        for i in range(len(LEGEND_SHORT) + 1):       # the longest words that take the fewest rows
            full = legend_row(strip, top, marks, short=LEGEND_SHORT[:i])
            if cell_len(full.plain.rstrip()) <= width:
                full.rstrip()                        # (its last entry's trailing spaces would draw an ellipsis)
                return full
            out = _legend_wrap(full, width)
            if best is None or out.plain.count("\n") < best.plain.count("\n"):
                best = out
        return best
    lg = Text(no_wrap=True, overflow=theme.ELLIP)
    dark, bright = theme.LEAGUE_LED["Great"]
    # (glyph, style, key, words, shorter words...)
    if strip == "time":
        ends = ((theme.LED, Style(color=dark), "lo", "done fast", "fast"),
                (theme.LED, Style(color=bright), "hi", "slow (in the league's colour)", "slow"))
    else:
        unit = f"+{top:.1f} pts" if strip == "avg" and top else f"+{top:.0f} matchups" if top else "n/a"
        ends = ((theme.LED, Style(color=dark), "lo", f"{spgap.STRIP_NAMES[strip]} 0 (v)", f"{spgap.STRIP_NAMES[strip]} 0 (v)"),
                (theme.LED, Style(color=bright), "hi", f"largest {unit} (SP = stat product, moveset 1)", f"largest {unit}"),
                (theme.G_NOSUM, Style(color=theme.LEAGUE_LED["Great"][0]), "nosum", "no summary yet", "no summary"))
        if strip == "fit":
            low = f"lowest {1 - top:.2f}" if top else "n/a"
            ends = ((theme.LED, Style(color=dark), "lo", "SP fit 1.00 (v)", "SP fit 1.00 (v)"),
                    (theme.LED, Style(color=bright), "hi", f"{low} (rank corr., moveset 1)" if top else "n/a", low),
                    (theme.G_NOSUM, Style(color=theme.LEAGUE_LED["Great"][0]), "nosum", f"no summary / < {spgap.FIT_MIN_N} spreads", "no fit"))
        if strip == "rank":                          # (log-scaled: gap_shade)
            ends = ((theme.LED, Style(color=dark), "lo", "best at SP#1 (v)", "best at SP#1 (v)"),
                    (theme.LED, Style(color=bright), "hi", f"deepest SP#{top:.0f} (log scale, moveset 1)" if top else "n/a",
                     f"deepest SP#{top:.0f}" if top else "n/a"),
                    (theme.G_NOSUM, Style(color=theme.LEAGUE_LED["Great"][0]), "nosum", "no summary yet", "no summary"))
        if strip == "miss":                          # (as short as the gap modes' legend: one line at 190)
            held = f"holds {spgap.TOP_N - round(top)}" if top else "n/a"
            ends = ((theme.LED, Style(color=dark), "lo", f"SP top {spgap.TOP_N} holds all best avgs (v)", f"SP top {spgap.TOP_N} holds all (v)"),
                    (theme.LED, Style(color=bright), "hi", f"{held} (moveset 1)" if top else "n/a", held),
                    (theme.G_NOSUM, Style(color=theme.LEAGUE_LED["Great"][0]), "nosum", f"no summary / < {2 * spgap.TOP_N} spreads", "no figure"))
    if marks:
        ends += ((theme.G_MARK, Style(color=theme.INK), "mark", "marked (a warned / failed / live one: underlined)",
                  "marked (underlined if warned / failed / live)", "marked"),)
    for ch, st, key, *words in ends + (
            (theme.LIVE_G, Style(color=theme.RUN_BRIGHT, bold=True, bgcolor=None if theme.ASCII or theme.MONO else theme.LIVE_TRACK), "", "live"),
            (theme.G_NEXT, Style(color=theme.NEXT_C), "", "next"), (theme.SOCKET, Style(color=theme.SOCKET_C), "", "waiting"),
            (theme.G_HEAVY, Style(color=theme.league_text("Great"), bold=True), "heavy", "heavy (predicted >= 2x league median)",
             "heavy (>= 2x median)"),
            (theme.G_WARN, Style(color=theme.WARN), "", "warned"), (theme.G_BAD, Style(color=theme.RED, bold=True), "", "failed")):
        lg.append(ch, st).append(f" {words[min(short.count(key), len(words) - 1)] if key else words[0]}   ", theme.FAINT)
    return lg


def _legend_wrap(full, width):
    """The legend broken between entries (an entry is a glyph and its words, then three spaces)."""
    out, cur = Text(no_wrap=True, overflow=theme.ELLIP), 0
    pieces, start = [], 0
    plain = full.plain
    for m in re.finditer(r"   ", plain):
        pieces.append(full[start:m.end()])
        start = m.end()
    if start < len(plain):
        pieces.append(full[start:])
    for p in pieces:
        n = cell_len(p.plain)
        if cur and cur + cell_len(p.plain.rstrip()) > width:
            out.rstrip()                             # (a line's trailing spaces past the width: an ellipsis)
            out.append("\n")
            cur = 0
        out.append_text(p)
        cur += n
    out.rstrip()
    return out


# the LED legend's entries in the order they take shorter words when it does not fit one line
LEGEND_SHORT = ("heavy", "mark", "hi", "nosum", "lo", "mark")


def dive_state_text(d, s):
    """The dive's state in words, with its glyph."""
    if d.state == "done":
        rw = snapshot.real_warnings(d)
        at = f" at {textfmt.fmt_when(d.end, s['now'])}" if d.end else ""     # one piece with "done": never wrapped apart
        return Text(f"{theme.G_WARN} done{at}, {len(rw)} warning{'s' if len(rw) != 1 else ''}", theme.WARN) if rw \
            else Text(f"{theme.G_OK} done{at}", theme.OK)
    if d.state == "failed":
        return Text(f"{theme.G_BAD} FAILED (exit {d.exit_code})", f"bold {theme.RED}")
    if d.state == "running":
        return Text(f"{theme.LIVE_G} live", f"bold {theme.RUN_BRIGHT}")
    nxt = next((x for x in s["dives"] if x.state == "waiting"), None)
    return Text(f"{theme.G_NEXT} next", theme.NEXT_C) if d is nxt and s["chain"]["result"] in ("running", "stalled") else Text(f"{theme.SOCKET} waiting", theme.FAINT)


def led_caption(s, ui):
    """The LED strip's bottom-border caption: the hovered LED's name, state and time (it previews,
    the selection does not move); else the search prompt's match count; else None."""
    t = ui.hover
    if t and t[0] in ("led", "rib", "item", "board", "alt"):
        x = t[1]
        if x.startswith("ml:"):
            pool, i = (s.get("ml") or {}).get("pool") or [], int(x[3:])
            return Text(f" Master guide {i}" + (f": {pool[i - 1]} " if 0 < i <= len(pool) else " "), f"bold {theme.league_text('Master')}")
        d = next((y for y in s["dives"] if y.slug == x), None)
        if d is None:
            return None
        cap = Text(f" {textfmt.short_slug(d.slug)} ", f"bold {theme.league_text(d.league)}")
        for ty in pokedata.species_types(pokedata.dive_species(d)[0]):
            cap.append_text(pokedata.type_chip(ty)).append(" ")
        cap.append_text(dive_state_text(d, s))
        if d.state == "done" and d.minutes is not None:
            cap.append(f"  {textfmt.fmt_secs(snapshot.dive_secs(d))}", theme.VALUE)
            hit = summary._SUMS.get(str(summary.summary_path(summary.dive_blob(s, d)))) if d.replay else None   # (in memory only: no file read)
            if hit and hit[1].get("movesets"):
                cap.append("  ").append_text(pokedata.moves_text(hit[1]["movesets"][0].get("pretty") or ""))
            g = spgap.gap_cached(s, d)
            if g is not None:                        # the SP gap figures, moveset 1 (in memory only, as above)
                cap.append(f"  avg {spgap.fmt_gap(g, 'avg')}  won {spgap.fmt_gap(g, 'wins')}", theme.VALUE)
                if g.get("top_n") is not None:
                    cap.append(f"  SP top{g['top_n']} holds {g['top_hit']}", theme.VALUE)
                if g.get("fit") is not None:
                    cap.append(f"  SP fit {g['fit']:.2f}", theme.VALUE)
                if spgap.alt_of(g, "avg"):
                    a = spgap.alt_of(g, "avg")
                    cap.append(f"  moveset {a[0] + 1}: +{a[1]:.1f}", f"bold {theme.ACC_BRIGHT}")
        elif d.state == "waiting":
            pm = (s["thr"].get("pred") or {}).get(d.slug, (None, None))[0]
            if pm:
                cap.append(f"  ~{textfmt.fmt_dur(pm * 60)} predicted", f"italic {theme.DIM}")
        return cap.append(" ")
    q = ui.search if ui.search is not None else ui.query
    if q:
        n = len(finder.search_hits(s, q))
        return Text(f" /{q}: {n} match{'es' if n != 1 else ''}" + ("  n / N: next / previous " if ui.search is None and n else " "),
                    f"bold {theme.ACC_BRIGHT}")
    return None
