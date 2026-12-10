"""The page's panels: header, footer, the live dive, chain steps, throughput, the log, vs the last bake."""
import re
from datetime import datetime, timedelta
from pathlib import Path

from rich.cells import cell_len
from rich.console import Group
from rich.padding import Padding
from rich.style import Style
from rich.table import Table
from rich.text import Text

from . import config, textfmt, keymap, logparse, theme, motion, hitmap, widgets, snapshot, uistate, pokedata, summary, spgap, finder


def final_chip(s, short=False):
    """The chain's end state as a chip; short: the header's form (never shed)."""
    ch = s["chain"]
    if ch["result"] == "success":
        took = (ch["end"] - ch["start"]).total_seconds() if ch["end"] and ch["start"] else None
        if short:
            return widgets.chip(f"SUCCESS{f' in {textfmt.fmt_dur(took)}' if took else ''}", theme.G_OK, theme.OK, True)
        note = f" ({ch['why']})" if ch["why"] else ""
        return widgets.chip(f"SUCCESS: chain complete{f' in {textfmt.fmt_dur(took)}' if took else ''}{note}", theme.G_OK, theme.OK, True)
    if ch["result"] == "failed":
        why = ch["why"]
        if short and len(why) > 26:
            why = why[:25].rstrip() + ("..." if theme.ASCII else "…")
        return widgets.chip(f"FAILED {why}", theme.G_BAD, theme.RED, True)
    return None


def _short_alert(msg):
    """A yellow chip's short form: the part before ': ' ("15 warnings", "sleep?")."""
    return msg.partition(": ")[0]


def machine_segment(s):
    """The machine in one quiet segment for the attention line (its abnormal states are chips of
    their own: battery, lid, disk, memory, data cache): load on cores, memory and disk free.
    Empty when no probe answered (the sandbox blocks most of them)."""
    pr = s["probes"]
    bits = []
    load, cores = pr.get("load"), pr.get("cores")
    if load:
        bits.append(f"load {load[0]:.1f}" + (f" on {cores} cores" if cores else ""))
    if pr.get("mem_free_pct") is not None:
        bits.append(f"memory {pr['mem_free_pct']}% free")
    if pr.get("disk_free_gb") is not None:
        bits.append(f"disk {pr['disk_free_gb']:,.0f} GB free")
    return Text(("machine: " + ", ".join(bits)) if bits else "", theme.FAINT)


def attention_line(s, width=None, max_lines=1):
    """([Text, ...], is_bare_all_clear). One line when it fits (with the quiet machine segment at
    its end when that fits too); else, with max_lines > 1 (rows to spare: beside the big ETA), the
    whole chips with their detail over up to max_lines lines; else yellow chips lose their detail;
    else each red chip gets a line of its own and the yellows share one line, as many WHOLE chips
    as fit and '+N more'. Never folds or cuts inside a chip."""
    items = s["alerts"]
    mach = machine_segment(s)

    def with_machine(t):
        if mach.plain and (width is None or len(t.plain) + 3 + len(mach.plain) <= width):
            t.append("   ").append_text(mach)
        return t
    if not items:
        age = s["log_age"]
        ago = f", log written {textfmt.fmt_dur(age)} ago" if age is not None and s["chain"]["result"] == "running" else ""
        return [with_machine(Text.assemble(widgets.chip(f"all clear{ago}", theme.G_OK, theme.OK), no_wrap=True, overflow=theme.ELLIP))], True

    full = {}                                        # a chip's text -> its alert's full text (a click finds its dive)

    def one(its, tight):
        t = Text(no_wrap=True, overflow=theme.ELLIP)
        for i, (sev, msg) in enumerate(its):
            t.append(" " if i or not tight else "")
            c = widgets.chip(msg, theme.G_BAD, theme.RED, True, tight) if sev == "red" else widgets.chip(msg, theme.G_WARN, theme.WARN, True, tight)
            t.append_text(hitmap.tag(c, "chip", full.get(msg, msg)))
        return t

    shortened = [(sev, msg if sev == "red" else _short_alert(msg)) for sev, msg in items]
    for (_, short), (_, msg) in zip(shortened, items):
        full.setdefault(short, msg)
    for its, tight in ((items, False), (items, True), (shortened, True)):
        t = one(its, tight)
        if width is None or len(t.plain) <= width:
            return [with_machine(t)], False
        if max_lines > 1 and its is items and tight:  # full detail over the spare rows, whole chips each
            packed = [[]]
            for x in items:
                if packed[-1] and len(one(packed[-1] + [x], True).plain) > width:
                    packed.append([])
                packed[-1].append(x)
            if len(packed) <= max_lines and all(len(one(p_, True).plain) <= width for p_ in packed):
                return [one(p_, True) for p_ in packed], False
    lines = [one([x], True) for x in shortened if x[0] == "red"]
    yel = [x for x in shortened if x[0] == "yellow"]
    if yel:
        k = len(yel)
        def more(k):
            return f"  +{len(yel) - k} more (? lists them)" if k < len(yel) else ""
        while k > 1 and len(one(yel[:k], True).plain) + len(more(k)) > width:
            k -= 1
        t = one(yel[:k], True).append(more(k), theme.FAINT)
        lines.append(t)
    return lines, False


def bake_meter(s, cells):
    """The header's dive meter, `cells` wide, with a tick where Great ends and Ultra starts (on the
    unfilled track: past it, the fill says so)."""
    n, tot = s["n_done"], s["n_total"]
    frac = n / tot if tot else 0.0
    m = widgets.gradient(frac, cells, theme.ACC_DARK, theme.ACC_BRIGHT, track=theme.mix(theme.BAR_BG, "#ffffff", 0.11))
    n_g = sum(1 for d in s["dives"] if d.league == "Great")
    b = int(round(cells * n_g / tot)) if tot else 0
    if 0 < b < cells and n_g < tot and b > int(frac * cells + 1e-9):
        m = m[:b] + Text("|" if theme.ASCII else "│", Style(color=theme.BORDER, bgcolor=None if theme.MONO else theme.mix(theme.BAR_BG, "#ffffff", 0.11))) + m[b + 1:]
    return m


def header(s, width, refresh_in=None, hint=False, big=False, no_eta=False, steps_shown=False, att_lines=1, meter=True):
    """The header band: line 1 title, meter, ETA (or the final state), step, sims/s, clock; then
    the attention line(s) (folded onto line 1 when it is the bare all-clear and fits). Shed in
    this order when narrow: the date, elapsed, sims/s, step, the meter; the ETA or the final
    state is never shed. big (a tall screen, HERO_H rows and HERO_W columns): the ETA moves out of
    line 1 into 3-row digits at the band's right (hero), its qualifiers beside them; no_eta: line 1
    without the ETA (the hero has it)."""
    now = s["now"] if refresh_in is None else datetime.now()
    if big and width >= HERO_W and not (theme.ASCII or theme.MONO):
        h = hero(s, now)
        if h is not None:
            hw = max(cell_len(x.plain) for x in h) + 2
            # (the attention chips may take rows 2 and 3 beside the digits: their detail is kept);
            # with row 3 free the dive meter moves there at the block's full width (row 1 keeps the
            # counts, %, elapsed and clock), else it stays on row 1
            rows = header(s, width - hw, refresh_in, hint, no_eta=True, att_lines=2, meter=False)
            if len(rows) <= 2 and width - hw - 2 >= 40:
                rows += [widgets.band(Text(""))] * (2 - len(rows)) + [widgets.band(Text(" ").append_text(bake_meter(s, width - hw - 2)))]
            else:
                rows = header(s, width - hw, refresh_in, hint, no_eta=True, att_lines=2)
            rows += [widgets.band(Text(""))] * max(0, 3 - len(rows))
            g = Table.grid(expand=True, padding=0)
            g.add_column(ratio=1)
            g.add_column(width=hw)
            g.add_row(Group(*rows[:3]), Padding(Group(*h), 0, style=f"on {theme.BAR_BG}", expand=True))
            g._rows = 3                              # (page(): the rows the hero adds come out of the histograms)
            return [g] + rows[3:]
    t = s["thr"]
    n, tot = s["n_done"], s["n_total"]
    frac = n / tot if tot else 0.0
    left = Text()
    left.append(f" {theme.DIAMOND} gopvpsim bake ", f"bold {theme.BAR_BG} on {theme.ACCENT}")
    left.append(f"  {n}", f"bold {theme.INK}").append(f"/{tot} dives", theme.DIM)
    if s["n_failed"]:
        left.append(f" {theme.G_BAD}{s['n_failed']}", f"bold {theme.RED}")
    ml = s.get("ml") or {}
    mlt = Text()
    if s["parser"] is not None and ml.get("not_run"):
        mlt.append(" + ", theme.FAINT).append("ML not run", theme.DIM)
    elif s["parser"] is not None:
        mlt.append(" + ", theme.FAINT).append(f"{ml.get('done', 0)}", f"bold {theme.INK}").append(f"/{ml.get('n') or '?'} ML guides", theme.DIM)
    # the meter and the % count dives only (the ML guides are not in it): said so
    pct = Text(f" {100 * frac:.1f}", f"bold {theme.ACC_BRIGHT}").append("%", theme.ACCENT)
    fin = final_chip(s, short=True)
    eta = Text()
    if fin is not None:
        eta.append("  ").append_text(fin)
    elif t["eta_s"] is not None:
        eta.append("  ETA ", theme.FAINT).append(textfmt.fmt_dur(t["eta_s"]), f"bold {theme.INK}")
        eta.append(f" {theme.ARROW} ", theme.FAINT).append(textfmt.fmt_when(now + timedelta(seconds=t["eta_s"]), now) if t["eta_s"] < 6 * 86400 else "-", f"bold {theme.ACC_BRIGHT}")
        if not t["tail_known"]:
            eta.append("+tail", theme.FAINT)
        if any(a > t["dives_end"] and snapshot.pace_flagged(o, u) for o, u, _, a in (t.get("pace_alt") or {}).values()):
            eta.append(" low?", f"bold {theme.WARN}")         # a league's own pace says later (throughput says how much)
        if t.get("eta_excl_ml"):
            eta.append(" excl. Master", f"italic {theme.DIM}")          # (a note: yellow is for warnings)
    elif t.get("waiting_list"):
        eta.append("  ETA ", theme.FAINT).append("waiting for the dive list", theme.DIM)
    elif s["chain"]["result"] in ("running", "stalled"):
        eta.append("  ETA ", theme.FAINT).append("after the first dive", theme.DIM)
    if no_eta and fin is None:
        eta = Text()
    start = s["chain"]["start"]
    end = s["chain"]["end"] or now
    elapsed = Text()
    if start and s["chain"]["result"] not in ("success", "failed"):   # (final: the result chip says "in 1d06h")
        elapsed.append("  elapsed ", theme.FAINT).append(textfmt.fmt_dur((end - start).total_seconds()), theme.VALUE)
    step = Text()
    cur = s["chain"]["step"]
    if cur is not None and not no_eta and not steps_shown:   # (the chain-steps panel on the page says it)
        k = next((i for i, st in enumerate(s["steps"]) if st is cur), None)
        step.append("  step ", theme.FAINT).append(f"{k + 1}/{len(config.STEPS)} " if k is not None and k < len(config.STEPS) else "", theme.DIM)
        step.append(cur.short, theme.VALUE)
    sims = Text()
    if t["sims_s"] and s["live"]:
        sims.append("  last ", theme.FAINT).append(textfmt.fmt_rate(t["sims_s"]), theme.VALUE).append(" sims/s", theme.FAINT)   # can be minutes old
    right = Text(f"{now:%a %Y-%m-%d} ", theme.DIM).append(f"{now:%H:%M}", f"bold {theme.INK}").append(f":{now:%S}", theme.FAINT)
    tail = Text()
    if hint and refresh_in is not None:
        tail.append(f"   refresh {max(0, int(refresh_in))}s  ? help", theme.FAINT)
    if s.get("collect_error"):
        tail.append(f"   refresh failed: {s['collect_error'][:50]}", f"bold {theme.RED}")
    tail.append(" ")
    right.append_text(tail)
    METER_MIN = 8 if meter else 0                # "  " + 6 cells (meter=False: row 3 has it)
    pieces = [elapsed, sims, step, mlt]          # shed in this order, then the meter
    room = width - len(left.plain) - len(pct.plain) - len(eta.plain) - len(right.plain) - 2
    if room - sum(len(x.plain) for x in pieces) < METER_MIN:     # keep the time, drop the date
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {theme.INK}").append(f":{now:%S}", theme.FAINT).append_text(tail)
        room -= len(right.plain)
    keep = list(pieces)
    while keep and room - sum(len(x.plain) for x in keep) < METER_MIN:
        keep.remove(next(x for x in pieces if x in keep))
    room -= sum(len(x.plain) for x in keep)
    short_ml = Text(" +ML ", theme.FAINT).append("not run" if ml.get("not_run") else f"{ml.get('done', 0)}/{ml.get('n') or '?'}", theme.VALUE)
    # (the Master statement keeps its one wording, "excl. Master", at every width: the ML count
    # is what goes when both do not fit)
    if mlt.plain and mlt not in keep and room < len(short_ml.plain) and right.plain.startswith(f"{now:%H:%M}:"):
        room += len(right.plain)
        right = Text(f"{now:%H:%M}", f"bold {theme.INK}").append_text(tail)
        room -= len(right.plain)
    if mlt.plain and mlt not in keep and room >= len(short_ml.plain):
        mlt = short_ml                               # the ML count stays, short: 148 dives are not everything
        keep.append(mlt)
        room -= len(mlt.plain)
    if room < 0 and fin is None and t["eta_s"] is not None and not no_eta:   # very narrow: the ETA without its clock time
        short = Text("  ETA ", theme.FAINT).append(textfmt.fmt_dur(t["eta_s"]), f"bold {theme.INK}")
        if t.get("eta_excl_ml"):
            short.append(" excl. Master", f"italic {theme.DIM}")
        room += len(eta.plain) - len(short.plain)
        eta = short
        if room < 0 and hint and refresh_in is not None:       # then the refresh countdown (the footer has it;
            right.right_crop(len(tail.plain))                  # "? help" stays), before the ETA is cut
            tail = Text("   ? help", theme.FAINT).append(tail.plain[tail.plain.find("   refresh failed"):] if
                                                     s.get("collect_error") else "", f"bold {theme.RED}").append(" ")
            right.append_text(tail)
            room += len(f"   refresh {max(0, int(refresh_in))}s  ? help") - len("   ? help")
    elif room < 0 and fin is not None:                          # very narrow: the bare end state
        ok = s["chain"]["result"] == "success"
        short = Text("  ").append_text(widgets.chip("SUCCESS" if ok else "FAILED", theme.G_OK if ok else theme.G_BAD, theme.OK if ok else theme.RED, True))
        room += len(eta.plain) - len(short.plain)
        eta = short
    attention, clear = attention_line(s, width, att_lines)
    fold = clear and meter and room - len(attention[0].plain) - 3 >= METER_MIN + 8   # (meter=False: row 2 keeps it)
    if fold:
        room -= len(attention[0].plain) + 3
    if mlt in keep:
        left.append_text(mlt)
        need = len(" of dives") + (METER_MIN if room >= METER_MIN else 0)       # never at the meter's cost
        if room >= need:
            # beside "+ 0/65 ML guides" the meter and the % count dives only: said so
            pct.append(" of dives", theme.FAINT)
            room -= len(" of dives")
    if meter and room >= METER_MIN:
        left.append("  ").append_text(widgets.gradient(frac, min(40, room - 2), theme.ACC_DARK, theme.ACC_BRIGHT, track=theme.mix(theme.BAR_BG, "#ffffff", 0.11)))
    left.append_text(pct if meter else Text(" ").append_text(pct))      # (meter=False: the count's gap of 3)
    for x in pieces[:3]:
        if x in keep:
            left.append_text(x)
    left.append_text(eta)
    if fold:
        return [widgets.band(left.append("   ").append_text(attention[0]), right)]
    out = [widgets.band(left, right)]
    for i, line in enumerate(attention):
        out.append(widgets.band(Text(" ").append_text(line) if clear else line))
    return out


def key_lit(ui, k, browse=False):
    """A footer key whose mode is away from its default (UI(); browse: sorted by avg gap): its cap is
    drawn solid."""
    return {"d": ui.table, "c": ui.chart != 1, "v": ui.strip != "time",
            "s": ui.sort != (spgap.BROWSE_SORTS[0] if browse else "bake") or ui.sort_rev,
            "b": not ui.hist_log, "+": bool(ui.gains), "i": ui.swap, "e": ui.burn, "t": not ui.show_thr,
            "l": ui.log_mode != "small", "a": not ui.anim}.get(k, False)


def inert_keys(s, ui):
    """The footer keys that would do nothing on this screen (their caps are faint; they stay
    clickable and keep their message): the chart keys and o without a finished dive's chart, e
    outside the focus view, w with no marks, f with no failed dive, n N with no search, [ ] with no
    summary, tab with nothing to flip to."""
    out = set()
    ml = (ui.sel or "").startswith("ml:")
    d = None if ml else uistate.block_pick(s, ui.sel)
    if ml or d is None or summary.chart_state(s, d)[0] == "none":
        out |= {"c", "m", "M", "p", "+"}
    if not ml and (d is None or d.state != "done"):
        out.add("o")
    if not ui.focus:
        out.add("e")
    if not ui.marks:
        out.add("w")
    if not any(x.state == "failed" for x in s["dives"]):
        out.add("f")
    if not ui.query:
        out |= {"n", "N"}
    if not any(x.state == "done" and spgap.dive_gap(s, x) is not None for x in s["dives"]):
        out |= {"[", "]"}
    if not ui.prev or ui.prev not in snapshot.nav_ids(s):
        out.add("\t")
    return out


def footer_row(refresh_in, width, log_shown=True, msg=None, table=False, ui=None, s=None, keys=None, browse=False):
    """The key hints from KEYS, a toolbar (each cap a hit target: a click does what the key does;
    the hovered one lights up), and the mouse state (ui). Narrower, they lose their padding, then
    their labels (compact keycaps: the help overlay names them); only then do keys drop: r, t, g G,
    b, then f, m M, c, j k, enter (the arrows, d, l, ? and q stay, labelled: d and l are the only
    way back from the table and the hidden log, and a cap whose click toggles them must not move).
    The layout reads no state but the width, so a click never moves a cap. With the "/" prompt open
    (ui.search) the line is the prompt. Keys are
    shown by family (by_family), a faint bar in place of the space between two families. keys /
    browse: --browse's footer (BROWSE_KEYS), the same grammar."""
    right = Text("refresh ", theme.FAINT).append(f"{max(0, int(refresh_in or 0))}", f"bold {theme.VALUE}").append("s ", theme.FAINT)
    if ui is not None:                               # the mouse state (u toggles it), a hit target too
        right = hitmap.tag(Text("mouse ", theme.FAINT).append("on" if ui.mouse else "off", f"bold {theme.ACC_BRIGHT}" if ui.mouse else theme.DIM)
                    .append("  ", theme.FAINT), "key", "u").append_text(right)
    if ui is not None and ui.search is not None:     # "/": the prompt replaces the key hints
        n = len(finder.search_hits(s, ui.search)) if s is not None else 0
        p = Text(" / ", f"bold {theme.BAR_BG} on {theme.ACCENT}").append(" " + ui.search, f"bold {theme.INK}").append("_" if theme.ASCII else "▏", theme.ACC_BRIGHT)
        p.append(f"   {n} match{'es' if n != 1 else ''}" if ui.search else "   type part of a name", theme.DIM)
        p.append("   enter: keep  esc: back", theme.FAINT)
        return widgets.band(widgets.fit_spans(p, width - len(right.plain)), right)
    if msg:                                          # the result of o / w / x, for MSG_S seconds
        return widgets.band(Text(" " + msg, f"bold {theme.ACC_BRIGHT}", no_wrap=True, overflow=theme.ELLIP), right)
    # u's hint is left out when the mouse state is on the right: that labelled "mouse on" is its button
    items = [(asc if theme.ASCII else uni, label, keymap.FAMILY_OF.get(uni, (len(keymap.FAMILIES),))[0])
             for uni, asc, label, _ in keymap.by_family(keys or keymap.KEYS) if label and not (uni == "u" and ui is not None)]
    if browse:
        drop = ["tab", "g G", "w", "x", "o", "s", "m M", "c", "enter"]
    else:
        # (d and l are kept whatever their state: a cap must not move when its own click toggles
        # the table or the log, or a second click on the same cell misses it)
        drop = ["r", "t", "g G", "b", "v", "w", "s", "o", "x", "f", "m M", "c", "j k", "enter"]
    sep = "|" if theme.ASCII else "│"                      # between two families, in place of a space
    hover = ui.hover if ui is not None else None
    inert = inert_keys(s, ui) if ui is not None and s is not None and "dives" in s else set()
    plain = theme.MONO                                     # no colour: lit = reverse, faint = unchanged (--ascii keeps colour)
    dim = f"{theme.FAINT} on {theme.mix(theme.BAR_BG, theme.ACCENT, 0.22)}"  # (the unlit cap's own band colour)

    def cap_of(keys, tight):
        """A key hint's cap, each key in it its own hit target (a pair shares one cap: "m M"); a key
        away from its default mode solid (key_lit), one that cannot act faint (inert_keys)."""
        k0 = keymap.KEY_OF.get(keys.split()[0], keys.split()[0])
        base = widgets.keycap(keys, solid=False).style
        if ui is not None and key_lit(ui, k0, browse):
            base = widgets.keycap(keys).style + (" reverse" if plain else "")
        out = Text("" if tight else " ", hitmap.hot(base, "key", k0))
        for i, k in enumerate(keys.split()):
            kk = keymap.KEY_OF.get(k, k)
            st = base if plain or kk not in inert or key_lit(ui, kk, browse) else dim
            st = f"bold {theme.BAR_BG} on {theme.ACC_BRIGHT}" if hover == ("key", kk) else st
            if i:
                out.append(" ", hitmap.hot(base, "key", kk))
            out.append(k, hitmap.hot(st, "key", kk))
        if not tight:
            out.append(" ", hitmap.hot(base, "key", keymap.KEY_OF.get(keys.split()[-1], keys.split()[-1])))
        return out

    def line(items, gap, tight, bare=()):
        left = Text(" ")
        for i, (keys, what, fam) in enumerate(items):    # a key pair shares one cap ("← →", "m M")
            left.append_text(cap_of(keys, tight))
            tail = " " if keys in bare else f" {what}{gap}"
            if i + 1 < len(items) and items[i + 1][2] != fam:    # a family ends: its last space is a bar
                left.append(tail[:-1], theme.DIM).append(sep, theme.FAINT)
            else:
                left.append(tail, theme.DIM)
        return left
    # every key if it fits: padded caps two spaces apart, one space, then unpadded caps (two, one); then
    # keys lose their labels (compact keycaps: the help overlay names them), the least used first (the
    # newest keys, then `drop` order), the arrows, ?, q last; only then do caps drop, in `drop` order.
    # (Every key on screen at the owner's 190 columns beats a label on each: all labelled is 203 cells.)
    for gap, tight in (("  ", False), (" ", False), ("  ", True), (" ", True)):
        left = line(items, gap, tight)
        if len(left.plain) + len(right.plain) <= width:
            return widgets.band(left, right)
    # [ ] and tab go first, whole: the SP gap board's title names [ ], the underlined LED marks Tab's
    # target and the help names the key (a bare cap would cost another key its label: at 190, "r read")
    for gone in ("tab", "[ ]"):                      # (tab first: it is the newer, rarer key)
        items = [x for x in items if x[0] != gone]
        for gap, tight in (("  ", False), (" ", False), ("  ", True), (" ", True)):
            left = line(items, gap, tight)
            if len(left.plain) + len(right.plain) <= width:
                return widgets.band(left, right)
    core = {"← →", "↑ ↓", "left right", "up dn", "?", "q"} | (set() if browse else {"d", "l"})
    order = ([] if browse else ["a", "e", "+", "i", "p", "/"]) + drop
    order = [k for k in order + [x[0] for x in items if x[0] not in order] if k not in core]
    bare = []
    for k in order:
        bare.append(k)
        left = line(items, " ", True, bare)
        if len(left.plain) + len(right.plain) <= width:
            return widgets.band(left, right)
    while True:
        left = line(items, " ", True, bare)
        if len(left.plain) + len(right.plain) <= width or not drop:
            break
        k = drop.pop(0)
        items = [x for x in items if x[0] != k]
    return widgets.band(left, right)


def sims_text(d, now, width):
    """The sims row: the bar of the newest sim progress line while a round runs, else how long
    ago any sim activity (a round's progress / sim done, an L51 best-buddy batch) was seen."""
    pr = d.progress
    if pr and pr[2] < 100 and (d.last_sim is None or pr[5] >= d.last_sim):
        a, b, pct, el, eta, ts = pr
        tail = Text(f" {pct:3d}%", f"bold {theme.VALUE}").append(f" {a}/{b} chunks", theme.DIM)
        tail.append(f", eta {eta}s", theme.VALUE)
        ago = f" ({textfmt.fmt_dur((now - ts).total_seconds())} ago)"
        if width - len(tail.plain) - len(ago) - 1 >= 12:     # the clause goes whole before the bar is squeezed
            tail.append(ago, theme.FAINT)                          # (or ends in an ellipsis: 'eta 24s (4s ag…')
        w = max(6, min(30, width - len(tail.plain) - 1))
        glint = int(motion.ANIM["clock"]()) if motion.anim_on() else None      # motion: a lit cell travels the fill, 1 cell/s
        return Text.assemble(widgets.gradient(pct / 100, w, theme.RUN_DARK, theme.RUN_BRIGHT, glint=glint), tail)
    if d.last_sim is None:
        return None
    age = textfmt.fmt_dur((now - d.last_sim).total_seconds())
    if pr and pr[5] == d.last_sim:
        return Text(f"last sim round finished {age} ago ({pr[1]} chunks{f', {pr[3]}s' if pr[3] is not None else ''})", theme.DIM)
    return Text(f"last sim batch {age} ago", theme.DIM)


POST_P2 = ("scenario runs", "best-buddy", "base-form", "L51", "population", "rendering", "writing HTML", "analysis")


def p2_strip(d, width=None):
    """The Phase 2 moveset strip: done / live / waiting per moveset. A same-second run of headers
    (batched from the mirror pass) and a dive past Phase 2 show those movesets as through. Narrower
    than `width`: the trailing note drops whole, then the moveset ends in an ellipsis."""
    k, n, mv = d.phase2
    live = d.p2_lo is None and not d.phase.startswith(POST_P2)
    t = Text()
    for i in range(1, n + 1):
        if i < k or (i == k and not live):
            t.append(theme.LED, Style(color=theme.DONE_BRIGHT if d.p2_lo is None or i < d.p2_lo else theme.DONE_DARK))
        elif i == k:
            t.append(theme.LIVE_G, Style(color=theme.RUN_BRIGHT))
        else:
            t.append(theme.SOCKET, Style(color=theme.SOCKET_C))
    note = ""
    if live:
        t.append(f" {k}/{n} ", f"bold {theme.VALUE}").append(mv, theme.DIM)
        if d.mirror and k == 1:
            note = f" {theme.DOT} with the mirror pass"
    elif d.p2_lo:
        t.append(f" {k}/{n} through", theme.VALUE)
        note = f"  {d.p2_lo}-{k} batched from the mirror pass"
    else:
        t.append(f" {k}/{n} through", theme.VALUE)
    if note and (width is None or len(t.plain) + len(note) <= width):
        t.append(note, theme.FAINT)
    from rich.cells import cell_len
    if width is not None and cell_len(t.plain) > width:      # cut here, with the ellipsis (a cell the grid
        mark = "..." if theme.ASCII else "…"                       # crops would lose it)
        t = t[:max(1, width - len(mark))]
        t.rstrip()
        t.append(mark, theme.FAINT)
    t.no_wrap, t.overflow = True, theme.ELLIP
    return t


def short_label(label, width):
    """A milestone label made to fit `width` by dropping whole clauses of its trailing parenthesis
    from the right ('population done (30 members, 222 sweeps over 5 movesets)' -> '... (30 members,
    222 sweeps)' -> '... (30 members)' -> 'population done'), never cutting inside a number or a word.
    Returned unchanged when it fits or has no such parenthesis (the caller cuts it)."""
    while cell_len(label) > width and label.endswith(")") and " (" in label:
        head, inner = label[:-1].split(" (", 1)
        parts = inner.split(", ")
        if " over " in parts[-1]:                    # '222 sweeps over 5 movesets': the qualifier goes first
            sub = parts[:-1] + [parts[-1].split(" over ")[0]]
        else:
            sub = parts[:-1]
        label = f"{head} ({', '.join(sub)})" if sub else head
    return label


def milestone_rows(d, now):
    """[(ts, seconds until the next milestone or None, label, is_current)] with each run of HTML
    writes folded into one row (each page takes well under a second)."""
    mil = d.milestones
    rows, i = [], 0
    while i < len(mil):
        ts, label = mil[i]
        j = i
        if label.startswith("HTML "):
            while j + 1 < len(mil) and mil[j + 1][1].startswith("HTML "):
                j += 1
            if j > i:
                try:
                    n1, n2 = int(label.split()[1].rstrip(":")), int(mil[j][1].split()[1].rstrip(":"))
                    mb = sum(p[1] for p in d.pages[n1 - 1:n2])
                    label = f"HTML pages {n1}-{n2} ({mb:.1f} MB)"
                except (ValueError, IndexError):
                    label = f"HTML pages x{j - i + 1}"
        last = j + 1 >= len(mil)
        if not last:
            dur = (mil[j + 1][0] - ts).total_seconds()
        elif d.state == "running":
            dur = (now - ts).total_seconds()
        else:
            dur = None
        rows.append((ts, dur, label, last and d.state == "running"))
        i = j + 1
    return rows


def rail(frac, width, label, dark, bright, over=False, shimmer=False):
    """A progress rail for a panel's bottom border (Panel subtitle): exactly `width` cells, heavy line
    cells ('=' in --ascii) fading dark -> bright up to frac, the plain border line for the rest, the
    head cell breathing (shimmer, --watch), `label` at the right. over: the whole rail in WARN (past
    its prediction). Narrow: the label goes first, then the rail (None). Without colour: the label
    alone (a rail of equal glyphs would say nothing)."""
    if theme.MONO:
        return Text(label, no_wrap=True) if cell_len(label) <= width else None
    lab = f" {label}" if label and width - cell_len(label) - 1 >= 12 else ""
    cells = width - cell_len(lab)
    if cells < 8:
        return None
    hv, ln = ("=", "-") if theme.ASCII else ("━", "─")
    n = cells if over else max(0, min(cells, int(round(frac * cells))))
    t = Text(no_wrap=True)
    for i in range(n):
        c = theme.WARN if over else theme.mix(dark, bright, i / max(1, cells - 1))
        if i == n - 1 and shimmer and not over:
            c = theme.mix(c, "#ffffff", 0.5 * theme.breathe())
        t.append(hv, f"bold {c}")
    t.append(ln * (cells - n), theme.BORDER)
    return t.append(lab, f"bold {theme.WARN}" if over else theme.DIM)


def now_panel(s, width, brief=False, shimmer=False, screen=True):
    """The live dive: slug, elapsed against its prediction, phase (and what it is doing), the
    Phase 2 moveset strip, the sim progress bar; on wide screens its Phase 1 screening top five
    beside them. brief: the first three rows only. No milestone / log lines of its own (the
    selected-dive block lists the live dive's). Else the step in progress or the end state."""
    now = s["now"]
    d = s["live"]
    inner = width - 4
    ch = s["chain"]
    if d is not None:
        el = (now - d.start).total_seconds() if d.start else 0
        rows = []
        lamp = Style(color=theme.mix(theme.RUN_DARK, theme.RUN_BRIGHT, theme.breathe()) if shimmer else theme.RUN_BRIGHT, bold=True)
        sw = 0                                   # the screening column beside the key rows (+ its 3-column gap)
        if screen and not brief and d.screens and inner >= 110:
            sc = screening_rows(d, 200)              # (its rule stretches: measured with a 5-cell rule)
            need = max([len(r.plain) for r in sc[1:]] + [len(re.sub(r"[─-]{5,}", "─" * 5, sc[0].plain))])
            sw = max(30, min(67, inner - 54, need + 3))      # its text (+ the gap), leaving the key rows >= 54
        val_w = inner - (sw + 6 if sw else 0) - 9
        # whole pieces drop to fit beside the screening column (the league word first: the LED and
        # the ribbon colour say it; then the "-league" slug tail), never a cut name ("[100/148]  Ul")
        for name, lg in ((d.slug, True), (d.slug, False), (textfmt.short_slug(d.slug), False)):
            head = Text()
            head.append(f"{theme.LIVE_G} ", lamp).append(name, f"bold {theme.INK}").append(f"  [{d.idx}/{s['n_total']}]", theme.DIM)
            if lg:
                head.append(f"  {d.league}", f"bold {theme.league_text(d.league)}")
            if len(head.plain) <= val_w:
                break
        rows.append(("dive", head))
        e = Text(textfmt.fmt_dur(el), f"bold {theme.RUN_BRIGHT}")
        est = s["thr"]["live_est"]
        est_s = snapshot.pred_secs(d, s)[0] if est else None      # (the printed prediction's seconds: one number per frame)
        if est:
            e.append(f"  of ~{snapshot.pred_shown(d, s)} predicted", theme.DIM)
            if el > est_s:
                e.append(f"  {theme.G_WARN} running long (+{textfmt.fmt_dur_diff(el, est_s)})", theme.WARN)
        if d.start:
            e.append(f"  since {d.start:%H:%M:%S}", theme.FAINT)
        rows.append(("elapsed", e))
        ph = Text(d.phase or "starting", f"bold {theme.VALUE}")
        if d.activity and not (d.phase.startswith("Phase 2") and d.phase2 and d.activity == d.phase2[2]):
            ph.append(f"  {theme.DOT} {d.activity}", theme.DIM)
        # what it is doing goes to the next row whole rather than being cut mid-word beside the
        # screening column ("sweeping opponent columns (46 swee")
        for i, piece in enumerate(widgets.wrap_spans(ph, inner - (sw + 6 if sw else 0) - 9)[:2]):
            rows.append(("phase" if not i else "", piece))
        if not brief:
            if d.phase2:
                # the key rows' value column: inner less the screening column and both its gaps, the
                # key column (7) and kv's gap (2)
                rows.append(("P2", p2_strip(d, inner - (sw + 6 if sw else 0) - 9)))
            sims = sims_text(d, now, inner - (sw + 6 if sw else 0) - 9)    # (beside the screening column too)
            if sims is not None:
                rows.append(("sims", sims))
        for _, v in rows:                        # cut with an ellipsis here, not cropped by the grid
            if isinstance(v, Text):
                v.no_wrap, v.overflow = True, theme.ELLIP
        body = [widgets.kv(rows, 7)]
        if sw:
            g = Table.grid(expand=True, padding=(0, 0, 0, 3))
            g.add_column(ratio=1)
            g.add_column(width=sw)
            g.add_row(Group(*body), Group(*screening_rows(d, sw - 3)))   # (sw includes the column's 3-cell gap)
            body = [g]
        kw = {}
        if est:                                  # the bottom border: a rail of elapsed / predicted
            over = el > est_s
            lab = f"over by {textfmt.fmt_dur_diff(el, est_s)}" if over else f"{el / est_s:.0%} of ~{snapshot.pred_shown(d, s)} predicted"
            r = rail(el / est_s, width - 6, lab, theme.RUN_DARK, theme.RUN_BRIGHT, over, shimmer)
            if r is not None:
                kw = dict(subtitle=r, subtitle_align="left")
        return widgets.panel("now", Group(*body), note="live dive", accent=theme.RUN_DARK, **kw)
    rows = []
    kw = {}
    if ch["result"] in ("success", "failed"):
        rows.append(("chain", final_chip(s)))
        if ch["start"] and ch["end"]:
            rows.append(("ran", Text(f"{ch['start']:%a %H:%M} {theme.ARROW} {ch['end']:%a %H:%M}", theme.VALUE)))   # (the chip says how long)
    elif ch["step"] is not None:
        st = ch["step"]
        rows.append(("step", Text(st.short, f"bold {theme.INK}").append(f"  running {textfmt.fmt_dur((now - st.start).total_seconds()) if st.start else ''}", theme.RUN_BRIGHT)))
        ml = s["parser"].ml if s["parser"] else None
        if st.short == "ML IV guides" and ml:
            done = ml["ok"] + ml["fail"]
            line = Text(f"{done}/{ml['n'] or '?'} guides", theme.VALUE)
            if ml["fail"]:
                line.append(f"  {theme.G_BAD} {ml['fail']} failed", f"bold {theme.RED}")
            if ml["n"]:                          # the bottom border: a rail of guides done (the Master hue)
                r = rail(done / ml["n"], width - 6, f"{done}/{ml['n']} guides", theme.mix(theme.BG, theme.LEAGUE_HUE["Master"], 0.8),
                         theme.LEAGUE_LED["Master"][1], shimmer=shimmer)
                if r is not None:
                    kw = dict(subtitle=r, subtitle_align="left")
                else:
                    line.append("  ").append_text(widgets.gradient(done / ml["n"], 24, theme.mix(theme.BG, theme.LEAGUE_HUE["Master"], 0.8),
                                                           theme.LEAGUE_LED["Master"][1]))
            rows.append(("ML", line))
        me = s.get("meta")
        if st.short == "Meta Explorer" and me:
            n, k = me["n"], me["done"] + me["failed"]
            rows.append(("phase", Text(me["phase"], f"bold {theme.VALUE}")))
            line = Text(f"{me['done']}/{n or '?'} exported", theme.VALUE)
            if me["failed"]:
                line.append(f"  {theme.G_BAD} {me['failed']} failed", f"bold {theme.RED}")
            if me["cur"]:
                line.append(f"  {theme.DOT} now {me['cur']}", theme.DIM)
            if me["n_src"] == "dives" and n:
                line.append("  (total: dives baked; the export logged none)", theme.FAINT)
            rows.append(("blobs", line))
            if me["last"]:
                ts, slug, secs = me["last"]
                rows.append(("last", Text(slug, theme.VALUE).append(f"  {secs:.1f} s" if secs is not None else f"  {theme.G_BAD} failed",
                                                                      theme.DIM if secs is not None else f"bold {theme.RED}")
                             .append(f"  at {ts:%H:%M:%S}", theme.FAINT)))
            if me["mean_s"] is not None:
                pace = Text(f"{me['mean_s']:.1f} s/blob", theme.VALUE)
                if me["remaining_s"] is not None and n and k < n:
                    pace.append("  export ETA ", theme.FAINT).append(f"~{textfmt.fmt_dur(me['remaining_s'])}", f"bold {theme.INK}")
                    pace.append(f" {theme.ARROW} ", theme.FAINT).append(textfmt.fmt_when(now + timedelta(seconds=me["remaining_s"]), now),
                                                                         f"bold {theme.ACC_BRIGHT}")
                    pace.append("  (then the page build, unmeasured)", theme.FAINT)
                rows.append(("pace", pace))
            if n:                                # the bottom border: a rail of blobs done
                r = rail(min(k / n, 1.0), width - 6, f"{k}/{n} blobs", theme.RUN_DARK, theme.RUN_BRIGHT, shimmer=shimmer)
                if r is not None:
                    kw = dict(subtitle=r, subtitle_align="left")
    elif ch["result"] == "none":
        rows.append(("chain", Text(ch["why"], f"bold {theme.RED}")))
    elif s["parser"] is not None and not s["parser"].steps:
        rows.append(("chain", Text("waiting for the first step", theme.FAINT)))
    else:
        rows.append(("chain", Text(f"{ch['result']}: {ch['why'] or 'between steps'}", theme.DIM)))
    return widgets.panel("now", widgets.kv(rows, 7), **kw)


NOISE = ("sweep cache:", "signature dedup", "opponent dedup", "best-buddy:")


def quiet(lines):
    """The log lines minus the per-sweep chatter (sweep cache / dedup / best-buddy column lines)."""
    return [x for x in lines if not any(k in x for k in NOISE)]


def log_lines(lines, n, width):
    t = Text(no_wrap=True, overflow=theme.ELLIP)
    for i, x in enumerate(lines[-n:]):
        if i:
            t.append("\n")
        t.append(x[:width + 1].rstrip(), theme.FAINT)
    return t


def steps_panel(s, compact=False, width=None, cols=1):
    """The chain steps with durations (cols: in one or two columns). compact: one line; when the
    names do not fit, runs of done / pending steps become counts (ok x4, o x3) and the running,
    failed and last steps keep their names."""
    now = s["now"]
    hist = s["history"]["tail"]
    if compact:
        steps = s["steps"]

        def line(collapse):
            t = Text(no_wrap=True, overflow=theme.ELLIP)
            i = 0
            while i < len(steps):
                st = steps[i]
                g, c = step_glyph(st)
                j = i
                if collapse and st.state in ("done", "pending"):
                    while j + 1 < len(steps) - 1 and steps[j + 1].state == st.state:
                        j += 1
                if t.plain:
                    t.append("  ")
                if j > i:
                    t.append(f"{g}x{j - i + 1}", c)
                else:
                    name = st.short if st.state in ("running", "failed", "warn") or i == len(steps) - 1 else st.short.split()[0]
                    t.append_text(hitmap.tag(Text(g + " ", c).append(name, theme.DIM if st.state == "pending" else f"bold {theme.INK}" if st.state == "running"
                                                             else theme.VALUE), "step", st.label))
                i = j + 1
            return t
        t = line(False)
        if width is not None and len(t.plain) > width - 4:
            t = line(True)
        return widgets.panel("chain steps", t)
    g = Table.grid(padding=(0, 1))
    for _ in range(cols):
        g.add_column(no_wrap=True)
        g.add_column(no_wrap=True)
        g.add_column(no_wrap=True, justify="right")
    ml_note = None
    cells = []
    for st in s["steps"]:
        gl, c = step_glyph(st)
        if st.state == "running":
            dur = Text(textfmt.fmt_dur((now - st.start).total_seconds()) if st.start else "", f"bold {theme.RUN_BRIGHT}")
        elif st.secs is not None:
            dur = Text(textfmt.fmt_dur(st.secs), theme.VALUE if st.state == "done" else f"bold {theme.RED}" if st.state == "failed" else theme.WARN)
        elif st.state == "pending" and st.short == "ML IV guides":
            # the Master step: n x mean once ML_MIN_N guides of this bake are measured; until then
            # the history figure is flagged (a warm run's says nothing about a cold bake)
            ml = s.get("ml") or {}
            if ml.get("not_run"):
                dur = Text("not run", theme.FAINT)
            elif ml.get("remaining_s") is not None:
                dur = Text(f"~{textfmt.fmt_dur(ml['remaining_s'])}", theme.FAINT)
            elif ml.get("cold_s") is not None:      # a cold run's step time: measured, said where from
                dur = Text(f"~{textfmt.fmt_dur(ml['cold_s'])}", theme.FAINT)
                ml_note = Text("ML ~ = the last cold bake's run" if ml["cold_from"] == cold_date(s) else   # (the date: the
                               f"ML ~ = cold run, measured {ml['cold_from']}", f"italic {theme.DIM}")           # throughput border)
            else:
                dur = Text("?", theme.FAINT)                       # (no data: the glyph, not a warning)
                ml_note = Text("? = unmeasured" + (f" ({hist_ml_text(ml, True)})" if ml.get("hist_s") is not None
                                                   else " in this bake"), f"italic {theme.DIM}")
        elif st.state == "pending" and st.short in hist:
            dur = Text(f"~{textfmt.fmt_dur(hist[st.short])}", theme.FAINT)
        else:
            dur = Text("")
        name = hitmap.tag(Text(st.short, f"bold {theme.INK}" if st.state == "running" else theme.DIM if st.state == "pending" else theme.VALUE),
                   "step", st.label)
        cells.append((hitmap.tag(Text(gl, c), "step", st.label), name, dur))
    per = -(-len(cells) // cols)
    for r in range(per):
        row = []
        for c in range(cols):
            k = c * per + r
            row += list(cells[k]) if k < len(cells) else ["", "", ""]
            if c:
                row[3 * c] = Text("  ").append_text(row[3 * c]) if isinstance(row[3 * c], Text) else "  "
        g.add_row(*row)
    if ml_note is not None:
        ml_note.no_wrap, ml_note.overflow = True, theme.ELLIP
        return widgets.panel("chain steps", Group(g, ml_note))
    return widgets.panel("chain steps", g)


def step_glyph(st):
    return {"done": (theme.G_OK, theme.OK), "failed": (theme.G_BAD, f"bold {theme.RED}"), "warn": (theme.G_WARN, theme.WARN),
            "running": (theme.G_ON, f"bold {theme.RUN_BRIGHT}")}.get(st.state, (theme.G_OFF, theme.FAINT))


def ml_eta_text(s, dated=True):
    """The Master step for the ETA lines: measured (n x mean) once ML_MIN_N guides finished in this
    bake, else 'unmeasured (3m24s last warm run)'. dated=False: a cold run's date is left out when it
    is the newest cold bake's (the throughput's bottom border names it)."""
    ml = s.get("ml") or {}
    n = ml.get("n")
    t = Text()
    if ml.get("state") in ("done", "warn", "failed"):
        return t.append(f"Master {ml.get('done', 0)}/{n or '?'} done", theme.VALUE)
    if ml.get("not_run"):
        return t.append(f"Master not run (chain {ml.get('chain_result')})", theme.FAINT)
    if ml.get("mean_s") is not None:
        left = max(0, (n or 0) - ml["done"])
        t.append(f"Master {left} x {textfmt.fmt_dur(ml['mean_s'])}", theme.VALUE).append(f" = {textfmt.fmt_dur(ml['remaining_s'])}", theme.DIM)
        t.append(f" (mean of {ml['done']} finished guides", theme.FAINT)
        if ml.get("mean_src", "").startswith("0.1"):
            t.append(", 0.1-min resolution", theme.WARN)
        elif ml.get("mean_src", "").startswith("step time"):
            t.append(", an upper bound: step time / guides done, the 0.1-min figures read 0.0", theme.WARN)
        if ml.get("cache") and ml["cache"][1]:
            t.append(f", cache {cache_pct(*ml['cache'])}", theme.FAINT)
        return t.append(")", theme.FAINT)
    if ml.get("cold_s") is not None:                # measured by a cold run (its own 'ML timing:' line)
        scaled = f"{ml['cold_n']} guides scaled to {n}" if n and ml["cold_n"] != n else ""
        when = "" if not dated and ml["cold_from"] == cold_date(s) else f"measured {ml['cold_from']}"
        inner = ", ".join(x for x in (when, scaled) if x)
        t.append(f"Master {n if n else '?'} guides ~{textfmt.fmt_dur(ml['cold_s'])}", theme.VALUE).append(
            " cold" + (f" ({inner})" if inner else ""), theme.FAINT)
        return t
    t.append(f"Master {n if n else '?'} guides ", theme.VALUE).append("unmeasured", f"bold {theme.WARN}")
    if ml.get("hist_s") is not None:
        t.append(f" ({hist_ml_text(ml)})", theme.FAINT)
    return t


def cache_pct(hit, tot):
    """'188/240 columns hit (78%)'."""
    return f"{hit}/{tot} columns hit ({100 * hit / tot:.0f}%)" if tot else "no cache lines"


def hist_ml_text(ml, short=False):
    """The Master step's history figure: '3m24s last run, 77% cache hits' when that run printed
    its own "ML timing:" line (the hit rate shows warm vs cold), else '3m24s last warm run' from
    the step's [DONE] time and that chain's dive cache ratio."""
    if ml.get("hist_hit") is not None:
        return f"{textfmt.fmt_dur(ml['hist_s'])}{',' if short else ' last run,'} {100 * ml['hist_hit']:.0f}% cache hits"
    return f"{textfmt.fmt_dur(ml['hist_s'])} {'' if short else 'last '}{'warm' if ml.get('hist_warm') else 'cold'}{'' if short else ' run'}"


def model_text(s, warm=True):
    """The ETA model in one line: last cold time x ratio, with the ratio's n and league mix; a
    league predicted with another league's ratio says 'extrapolated'; a warm bake says so."""
    t = s["thr"]
    model = Text()
    if t["calibrated"]:
        model.append("last cold time x ", theme.DIM)
        own = t.get("lg_ratio") or {}
        for i, (lg, (r, k)) in enumerate(own.items()):
            ke = snapshot.k_eff(k)
            model.append(("; " if i else "") + f"{lg} {r:.2f}", theme.VALUE).append(f" (n={k}, +{ke:.3g} pooled)" if ke else f" (n={k}, its own)", theme.FAINT)
        waiting = {lg for lg, k in (t.get("left") or {}).items() if k} - set(own)
        if waiting or not own:
            mix = ", ".join(f"{k} {lg}" for lg, k in sorted((t.get("ratio_lg_n") or {}).items()))
            model.append("; " if own else "").append(f"{'/'.join(sorted(waiting)) or 'all'} {t['ratio']:.2f}", theme.VALUE)
            model.append(f" (n={t['ratio_n']}: {mix}", theme.FAINT)
            if t["ratio_raw"] is not None and t["ratio"] != t["ratio_raw"]:
                model.append(f"; clamped from {t['ratio_raw']:.2f}", theme.WARN)
            model.append(")", theme.FAINT)
            if waiting and set(own) | set(t.get("ratio_lg_n") or {}) - waiting:
                model.append(" extrapolated", theme.WARN)
    else:
        model.append("per dive: last cold time UNSCALED", f"bold {theme.WARN}").append(f"  (n={t['ratio_n']} < {config.SEED_MIN_N}: no calibration yet)", theme.FAINT)
    if t.get("warm") is not None and warm:          # (warm=False: the vs-last lines on screen say it)
        model.append(f"  this bake is WARM ({t['warm']:.0%} cache hits)", f"bold {theme.WARN}")
    return model


def throughput_panel(s, width, brief=False, extra=0, vs_line=True, vs_rows=False):
    """The bake's pace and where it ends, one line per item: ETA (and the EXCLUDES / likely-low
    flags), pace, the per-league ETA lines, when the Ultra block and the Master step start, pace
    against the last cold bake (when the vs-last panel is not shown: vs_line; vs_rows: the vs-last
    panel's own lines under a 'vs last' key, the panel folded in beside the SP gap board), the whole bake's
    time split (one bar), the drift of the predicted end, totals. extra: rows to spare (the row's
    other panels are taller), filled with the ETA model, the output and the slowest dives (not a
    minutes-per-dive strip: the LED strip and the histograms show that). brief: ETA, pace, starts."""
    t = s["thr"]
    now = s["now"]
    inner = width - 4
    val_w = inner - 9
    rows = []
    eta = Text()
    if t["eta_s"] is not None:
        # the ETA itself (duration, clock time) is in the header: here what it is made of
        if t.get("dives_end"):
            eta.append("dives end ", theme.FAINT).append(f"~{textfmt.fmt_when(t['dives_end'], now)}", f"bold {theme.ACC_BRIGHT}")
        if t["tail_known"]:
            mls = t.get("tail_ml_s")
            ml_ = s.get("ml") or {}
            # a Meta Explorer step with no history is in it at its live export rate (said first)
            me_ = (f"Meta Explorer export ~{textfmt.fmt_dur(t['tail_meta_s'])} at its live rate; "
                   if t.get("tail_meta_s") is not None else "")
            if mls:                                  # this bake's measured Master remainder is in it
                eta.append(f" + tail ~{textfmt.fmt_dur(t['tail_s'])} ({me_}Master ~{textfmt.fmt_dur(mls)} measured, rest history)", theme.FAINT)
            elif t.get("tail_ml_cold") is not None:  # a cold run's measured Master step is in it
                when = "" if ml_.get("cold_from") == cold_date(s) else f", measured {ml_.get('cold_from')}"   # (border)
                eta.append(f" + tail ~{textfmt.fmt_dur(t['tail_s'])} ({me_}Master ~{textfmt.fmt_dur(t['tail_ml_cold'])} cold{when}; rest history)",
                           theme.FAINT)
            elif me_:
                eta.append(f" + tail ~{textfmt.fmt_dur(t['tail_s'])} ({me_}rest history)", theme.FAINT)
            else:
                eta.append(f" + tail ~{textfmt.fmt_dur(t['tail_s'])} (history)", theme.FAINT)
        elif t.get("tail_s") is not None:            # some tail steps have history, the rest are named
            eta.append(f" + tail ~{textfmt.fmt_dur(t['tail_s'])} (history; excludes {', '.join(t['tail_missing'])}: no history)",
                       theme.FAINT)
        else:
            eta.append(", excludes the tail steps (no history)", theme.FAINT)
    elif s["chain"]["result"] in ("success", "failed", "dead"):
        eta.append(f"none: chain {s['chain']['result']}", theme.FAINT)
    else:
        eta.append("after the first dive finishes", theme.FAINT)
    rows.append(("ETA", eta))
    if t["eta_s"] is not None and t.get("eta_excl_ml"):
        rows.append(("", Text("EXCLUDES a cold Master bake", f"bold {theme.WARN}")))     # a row of its own: never split
    for lg, (own, used, k, alt) in (t.get("pace_alt") or {}).items():
        # the shrunk league ratio leans on the pooled one: while the league's own pace differs, the
        # end at its own pace is printed (a range); beyond PACE_FLAG in warning colour, "likely low"
        big = snapshot.pace_flagged(own, used)
        head = (Text(f"likely {'low' if alt > t['dives_end'] else 'high'}: ", f"bold {theme.WARN}") if big else Text(""))
        rows.append(("", head.append(f"{lg} runs {own:.2f} vs {used:.2f} used (n={k}); at its own pace dives end "
                                     f"~{textfmt.fmt_when(alt, now)}", theme.WARN if big else theme.DIM)))
    if t["mins"]:
        pace = Text(f"mean {textfmt.fmt_min(t['mean'])}", theme.VALUE).append(f"  median {textfmt.fmt_min(t['median'])}", theme.VALUE)
        if t["last10"] is not None:
            ch = (t["last10"] / t["mean"] - 1) * 100 if t["mean"] else 0
            pace.append(f"  last 10 {textfmt.fmt_min(t['last10'])} ", theme.DIM).append(f"{ch:+.0f}%", theme.WARN if ch > 25 else theme.OK if ch < -10 else theme.DIM)
        if t["n_slept"]:
            pace.append(f"; {t['n_slept']} slept left out", theme.FAINT)
        rows.append(("pace", pace))
    else:
        rows.append(("pace", Text("no dive finished yet", theme.FAINT)))
    if not brief and t["eta_s"] is not None:
        own = t.get("lg_ratio") or {}
        for i, (name, n, est, note) in enumerate(t["eta_parts"]):
            # one aligned grid: the league in the key column, then 'n left x per = total' right-aligned
            # (values VALUE, operators DIM), so the leagues' figures line up under each other
            lg = Text(no_wrap=True)
            if n == 1:                                   # (one dive: no '1 x 4m55s = 4m55s' arithmetic)
                lg.append(f"{'1 left':>7}   {'':>6}   {textfmt.fmt_dur(est * 60):>6}", theme.VALUE)
            else:
                lg.append(f"{n:>3}", theme.VALUE).append(" left x ", theme.DIM).append(f"{textfmt.fmt_min(est):>6}", theme.VALUE)
                lg.append(" = ", theme.DIM).append(f"{textfmt.fmt_dur(n * est * 60):>6}", theme.VALUE)
            # the league's ratio is already in the mean (it scales the last cold times): said as the
            # basis in parentheses, and only for dives that have a last cold time ("1h17m x0.34" read
            # as a product, and for a league at its estimate the ratio entered nothing)
            mixed = re.match(r"(\d+) by last cold bake, ", note)
            hist = note.startswith("last cold bake") or bool(mixed)
            basis = []
            if hist and name in own:
                basis.append((f"{mixed[1] + ' at ' if mixed else ''}last cold x{own[name][0]:.2f} n={own[name][1]}", theme.FAINT))
            elif hist and t["calibrated"] and own:       # predicted with the other league's ratio: said here
                basis.append((f"{mixed[1] + ' at ' if mixed else ''}last cold ", theme.FAINT))
                basis.append(("extrapolated", theme.WARN))     # too (the model row is a spare-row filler)
            if note != "last cold bake" and (note != "last cold bake, unscaled" or not basis):
                basis.append((("; " if basis else "") + league_basis(note, n), theme.FAINT))
            # the basis: a note (italic), after the figures when it fits, else whole on a row of its own
            # (it wrapped mid-parenthesis: 'Ultra 1 x 4m55s = 4m55s (' / 'all 1 with no history ...)')
            note_t = Text(no_wrap=True)
            for txt, st in basis:
                note_t.append(txt, st if st == theme.WARN else f"italic {theme.FAINT}")
            if note_t.plain and lg.cell_len + 3 + note_t.cell_len <= val_w:
                lg.append("   ").append_text(note_t)
                note_t = Text("")
            rows.append((Text(name, f"bold {theme.league_text(name)}"), lg))
            if note_t.plain:
                rows.append(("", note_t))
        mt = ml_eta_text(s, dated=False)
        if not (t.get("eta_excl_ml") and "unmeasured" in mt.plain):
            # (unmeasured: said by the EXCLUDES row above and the chain steps' "?"; a league row of
            # its own was a fourth wording, its history figure a second copy of the steps' note)
            if mt.plain.startswith("Master "):           # the league in the key column, as the rows above
                rows.append((Text("Master", f"bold {theme.league_text('Master')}"), mt[len("Master "):]))
            else:
                rows.append(("league" if not t["eta_parts"] else "", mt))
    ml = s.get("ml") or {}
    starts = Text()
    if t.get("ultra_start") and not t.get("ultra_started"):
        starts.append("Ultra", f"bold {theme.league_text('Ultra')}").append(" block ", theme.FAINT).append(f"~{textfmt.fmt_when(t['ultra_start'], now)}", f"bold {theme.ACC_BRIGHT}")
    ms_ = t.get("master_start")
    if (ml.get("state") == "pending" and not ml.get("not_run") and t["eta_s"] is not None
            and not (ms_ and t.get("dives_end") and abs((ms_ - t["dives_end"]).total_seconds()) < 120)):
        # (its guide count and whether it is measured: the by-league row; not when it is the
        # dives' end, which the ETA row already gives)
        starts.append("   " if starts.plain else "").append("Master", f"bold {theme.league_text('Master')}").append(" step ", theme.FAINT)
        starts.append(f"~{textfmt.fmt_when(t['master_start'], now)}" if t.get("master_start") else "?", f"bold {theme.ACC_BRIGHT}")
    if starts.plain:
        rows.append(("starts", starts))
    v = snapshot.vs_last(s)
    if vs_rows:                                      # (which cold bake: the bottom border says it)
        vl, _ = vs_lines(s, width)
        rows += [("vs last" if not i else "", x) for i, x in enumerate(vl)]
    elif vs_line and v and v[0] and v[1] >= config.SEED_MIN_N:
        rows.append(("vs last", Text(f"pace {v[0]:.2f}x of the last cold bake", theme.VALUE).append(f" ({textfmt.x_faster(v[0])}{'' if v[0] > 1 else ' faster'}, n={v[1]})", theme.FAINT)))
    if not brief:
        tot, n, slept = snapshot.bake_breakdown(s)
        if tot:
            bw = max(10, min(30, val_w // 3))
            rows.append(("time", Text.assemble(stack_bar(tot, bw), "  ", bucket_compact(tot, val_w - bw - 2), no_wrap=True)))
        dr = [x for x in (t.get("drift") or []) if x[3]]          # unscaled early predictions are not a baseline
        if len(dr) >= 2:
            first, last = dr[0], dr[-1]
            mv = (last[1] - first[1]).total_seconds()
            vals = [(x[1] - first[1]).total_seconds() / 60 for x in dr]
            k = 8
            if len(vals) > k:                                    # the whole history, evenly sampled, the newest kept
                vals = [vals[round(i * (len(vals) - 1) / (k - 1))] for i in range(k)]
            line = Text().append_text(widgets.sparkline(vals)).append(" ")
            if abs(mv) < 60:
                line.append("end held (within a minute)", theme.VALUE)
            else:
                line.append(f"end {'+' if mv > 0 else '-'}{textfmt.fmt_dur(abs(mv))}",      # + later, - earlier
                            theme.WARN if mv > 600 else theme.OK if mv < -600 else theme.VALUE)
            # the note whole, shorter, or not at all: never cut to an ellipsis beside blank cells
            for note in (f" since dive {first[2]} (early est.)", f" since dive {first[2]}", ""):
                if cell_len(line.plain + note) <= val_w or not note:
                    line.append(note, theme.FAINT)
                    break
            rows.append(("drift", widgets.fit_spans(line, val_w)))
        to = s["totals"]
        sims = to["sims"]
        # what the count is, always said (pre-fix the label went with the rates: a bare '0 sims' early
        # in a warm bake, whose sweeps were all served from the cache)
        tl = Text(f"{sims / 1e6:,.0f}M sims run" if sims >= 1e8 else f"{textfmt.fmt_big(sims)} sims run" if sims else "no sims run yet",
                  theme.VALUE if sims else theme.DIM)
        tl.append(" (whole bake; sweeps served from the cache in 0.0 s not counted)", theme.FAINT)
        if to["rates"]:
            tl.append(f"  {textfmt.fmt_rate_k(min(to['rates']))}-{textfmt.fmt_rate_k(max(to['rates']))}/s", theme.DIM).append(
                f" (rounds >= {logparse.RATE_MIN_S:.0f} s)", theme.FAINT)
        if to["dedup"]:
            tl.append(f"  dedup {to['dedup'][0]:.0f}x ({textfmt.short_slug(to['dedup'][1])})", theme.DIM)   # (one phrase: never split)
        for i, piece in enumerate(widgets.wrap_spans(tl, val_w)):     # (wrapped between its phrases, never cut)
            rows.append(("totals" if not i else "", piece))
    warm_said = vs_rows or not vs_line               # the vs-last lines (here or their own panel) say WARM: once
    for _ in range(max(0, extra)):
        if not brief and t["eta_s"] is not None and s["history"].get("slugs") and not any(k == "model" for k, _ in rows) \
                and (not t["calibrated"] or (t.get("warm") is not None and not warm_said) or
                     (t["ratio_raw"] is not None and t["ratio"] != t["ratio_raw"])):
            rows.append(("model", model_text(s, warm=not warm_said)))   # (only what the league rows do not say:
            # unscaled, clamped, warm)
        elif not brief and not any(k == "output" for k, _ in rows):
            rows.append(("output", Text(f"{t['pages']} page{'s' if t['pages'] != 1 else ''}", theme.VALUE).append(f", {t['html_mb']:,.0f} MB HTML", theme.DIM)))
        elif not brief and not any(k == "slowest" for k, _ in rows) and s["chain"]["result"] not in ("success", "failed"):
            # (final: the finish banner lists the slowest dives; the table sorted by time does too)
            # slept dives are left out (their minutes include the sleep), and said so
            done = sorted((d for d in s["dives"] if d.minutes is not None and not d.slept), key=lambda d: -d.minutes)
            if len(done) < 2:
                break
            sl = Text(no_wrap=True, overflow=theme.ELLIP)
            for i, d in enumerate(done[:3]):                     # whole entries only, as many as fit
                piece = ("   " if i else "") + f"{textfmt.fmt_secs(snapshot.dive_secs(d))} {textfmt.short_slug(d.slug)}"
                if i and len(sl.plain) + len(piece) > val_w:
                    break
                sl.append(("   " if i else "") + f"{textfmt.fmt_secs(snapshot.dive_secs(d))} ", theme.VALUE).append(textfmt.short_slug(d.slug), theme.DIM)
            if t["n_slept"] and len(sl.plain) + len(f"   ({t['n_slept']} slept left out)") <= val_w:
                sl.append(f"   ({t['n_slept']} slept left out)", theme.FAINT)
            rows.append(("slowest", sl))
        else:
            break
    # a row longer than the panel breaks between its phrases (wrap_spans), never inside one ("(18 mean"
    # / "(n=17, its own))" was a mid-phrase fold when the panel sat beside the histograms)
    rows = [(k if i == 0 else "", piece) for k, v in rows
            for i, piece in enumerate(widgets.wrap_spans(v, val_w) if isinstance(v, Text) else [v])]
    g = widgets.kv(rows, 7)                                  # (the latest sims/s is in the header)
    g.columns[1].no_wrap, g.columns[1].overflow = False, "fold"
    # the provenance once, in the top border's note (the bottom border may be the board's top, joined):
    # which cold bake the predictions and the vs-last figures rest on
    cd = cold_date(s)
    n_old = len({logparse.stamp_label(x) for x in s["history"].get("slug_logs", [])}) - 1
    note = next((x for x in (f"vs cold bake {cd} (+{n_old} older)" if n_old > 0 else "", f"vs cold bake {cd}", f"vs {cd}")
                 if x and len(x) + len(" throughput ") + 10 <= width), "") if cd else ""
    return widgets.panel("throughput", g, note=note)


def league_basis(note, n):
    """How a league's waiting dives are predicted, for its ETA row: '19 with no history: league
    estimate', or (all of them) 'no history: league estimate' (the estimate's own basis is the ETA
    model's business, not this row's)."""
    if note.startswith("last cold bake"):
        return note.replace("last cold bake, ", "")
    m = re.match(r"(\d+) by last cold bake, (\d+) by ", note)
    return f"{int(m[2])} with no history: league estimate" if m else "no history: league estimate"


def short_note(note):
    """An ETA-by-league basis, shorter: 'last cold bake' -> 'hist', "this bake's mean" -> 'mean'."""
    note = re.sub(r" \(n=\d+, \+\d+ pooled: [^)]*\)", "", note)       # the pool's basis: the model row says it, and
    # the row's own "x0.27 n=9" the league's ratio
    return note.replace("by last cold bake", "hist").replace("by this bake's mean", "mean").replace("this bake's mean", "mean")


def bucket_compact(parts, width):
    """'M 40%  P 30%  O 13%': the buckets with time, biggest first, as many WHOLE items as fit."""
    total = sum(parts.values()) or 1
    t = Text(no_wrap=True)
    col = theme.bucket_colours(parts)
    for k in sorted((k for k, _ in logparse.BUCKETS if parts.get(k)), key=lambda k: -parts[k]):
        piece = Text.assemble((logparse.BUCKET_L[k], Style(color=col[k][1] if not (theme.ASCII or theme.MONO) else None,
                                                  bgcolor=None if theme.ASCII or theme.MONO else col[k][0], bold=True)),
                              (f" {100 * parts[k] / total:.0f}%", theme.VALUE))
        if len(t.plain) + 2 * bool(t.plain) + len(piece.plain) > width:
            break
        t.append("  " if t.plain else "").append_text(piece)
    return t


def ev_glyph(kind):
    """(glyph, colour) of an event kind; looked up at call time so --ascii applies."""
    return {"done": (theme.G_OK, theme.OK), "fail": (theme.G_BAD, theme.RED), "step": (theme.G_ON, theme.ACCENT), "stepdone": (theme.G_OK, theme.ACCENT),
            "warn": (theme.G_WARN, theme.WARN), "sleep": (theme.G_WARN, theme.WARN), "success": (theme.G_OK, theme.OK)}.get(kind, (theme.G_OFF, theme.FAINT))


def log_panel(s, n, width, step=None):
    """The newest n lines of the wrapper log, minus the sweep / dedup chatter; step (a clicked chain
    step's label): that step's own lines instead (the newest 200 the parser kept)."""
    p = s["parser"]
    st = next((x for x in s.get("steps", []) if x.label == step), None) if step else None
    lines = quiet(st.tail if st is not None else p.tail) if p else []
    t = log_lines(lines, n, width - 4) if lines else Text("no lines kept for this step (it has not run in this log)"
                                                           if st is not None else "empty", theme.FAINT)
    if st is not None:
        return widgets.panel(f"log: {st.short}", t, note="its own lines; esc: the whole log")
    note = f"{Path(s['log']).name}, {s['log_mb']:.1f} MB, sweep/dedup chatter hidden" if s["log"] else ""
    return widgets.panel("log", t, note=note)


def stack_bar(parts, width):
    """A bar of `width` cells split between BUCKETS by seconds (largest remainder), each segment
    in its bucket colour with the bucket letter at its start; letters only in --ascii / no colour."""
    width = max(1, width)
    total = sum(parts.values())
    t = Text(no_wrap=True, overflow="crop")
    if total <= 0:
        return t.append((theme.EMPTY if theme.ASCII or theme.MONO else " ") * width, Style(color=theme.BORDER, bgcolor=None if theme.MONO else theme.TROUGH))
    raw = [(k, parts.get(k, 0.0) / total * width) for k, _ in logparse.BUCKETS]
    cells = {k: int(v) for k, v in raw}
    for k, v in sorted(raw, key=lambda kv: -(kv[1] - int(kv[1])))[:width - sum(cells.values())]:
        cells[k] += 1
    col = theme.bucket_colours(parts)
    for k, _ in logparse.BUCKETS:
        n = cells[k]
        if not n:
            continue
        fill, ink = col.get(k, (theme.BORDER, theme.INK))
        if theme.ASCII or theme.MONO:
            t.append(logparse.BUCKET_L[k] * n, Style(color=None if theme.MONO else fill, bold=True))
        else:
            t.append(logparse.BUCKET_L[k] if n >= 2 and k != "other" else " ", Style(color=ink, bgcolor=fill, bold=True))
            t.append(" " * (n - 1), Style(bgcolor=fill))
    return t


def bucket_legend(parts, width, top=None):
    """'S screening 12% 0m23s   M mirror slayer + P2 1 ...' for the buckets with time, biggest first,
    folded onto as many lines as the width needs (a list of Text)."""
    total = sum(parts.values()) or 1
    items = sorted((k for k, _ in logparse.BUCKETS if parts.get(k)), key=lambda k: -parts[k])[:top]
    lines, cur = [], Text(no_wrap=True, overflow=theme.ELLIP)
    col = theme.bucket_colours(parts)
    for k in items:
        label = dict(logparse.BUCKETS)[k]
        piece = Text.assemble((f"{logparse.BUCKET_L[k]}", Style(color=col[k][1] if not (theme.ASCII or theme.MONO) else None,
                                                        bgcolor=None if theme.ASCII or theme.MONO else col[k][0], bold=True)),
                              (f" {label} ", theme.DIM), (f"{100 * parts[k] / total:.0f}%", f"bold {theme.VALUE}"),
                              (f" {textfmt.fmt_dur(parts[k])}", theme.FAINT))
        if cur.plain and len(cur.plain) + 3 + len(piece.plain) > width:
            lines.append(cur)
            cur = Text(no_wrap=True, overflow=theme.ELLIP)
        if cur.plain:
            cur.append("   ")
        cur.append_text(piece)
    if cur.plain:
        lines.append(cur)
    return lines


def dive_time_line(d, s, took=True):
    """Duration against the prediction: 'took 2m36s, predicted ~2m54s (last cold 12m36s x 0.23)'.
    took=False: without a finished dive's 'took' (the details' time rule carries it)."""
    t = s["thr"]
    pm, src = t.get("pred", {}).get(d.slug, (None, None))
    out = Text()
    if d.state == "done" and d.minutes is not None:
        if took:
            out.append(f"took {textfmt.fmt_secs(snapshot.dive_secs(d))}", theme.VALUE)            # (fmt_secs: the dive's one duration on screen;
                                                                            # not bold: the SP gap card holds the hero)
    elif d.state == "running" and d.start:
        out.append(f"running {textfmt.fmt_dur((s['now'] - d.start).total_seconds())}", f"bold {theme.RUN_BRIGHT}")
    elif d.state == "failed":
        out.append("failed", f"bold {theme.RED}")
    else:
        out.append("waiting", theme.FAINT)
    r = (t.get("lg_ratio") or {}).get(d.league, (t["ratio"], 0))[0]     # the ratio pred() used for this league
    pm_t = snapshot.pred_shown(d, s)                          # (the product of the printed operands)
    if pm is not None and d.state in ("waiting", "running"):
        how = f"last cold x{r:.2f}" if src == "last cold x ratio" else src
        out.append(f"   predicted ~{pm_t}", theme.VALUE).append(f" ({how})", theme.FAINT)
    elif pm is not None and src == "last cold x ratio":
        # a finished dive's "prediction" is today's model applied in hindsight: said so
        out.append(f"   at today's ratio ~{pm_t}", theme.VALUE).append(f" (last cold x{r:.2f})", theme.FAINT)
    if d.slept:
        out.append(f"   {theme.G_WARN} includes a sleep gap", theme.WARN)
    if not took and out.plain.startswith("   "):
        out = out[3:]
    return out


def vs_last_line(d, s, new=True):
    """The last cold bake's time for this dive, then (new) this bake's, the speed-up and the time
    saved. new=False: without this bake's time (the details column prints it once, on the "took"
    line above); the ratio and the saving are still of the printed figures."""
    h = s["history"].get("slugs", {}).get(d.slug)
    out = Text()
    if not h:
        return out.append("not in the last cold bake (new, or warm runs only)", theme.FAINT)
    # the old time, the new one and the difference all to the second under an hour (22m - 2m48s
    # printed "saved 19m": 22m was 21m58s rounded): the printed difference is the printed operands'
    a, b = int(round(h[0] * 60)), int(round(d.minutes * 60)) if d.minutes is not None else None
    out.append("last cold bake ", theme.FAINT).append(textfmt.fmt_secs(a), theme.VALUE).append(f" ({logparse.stamp_label(h[1])})", theme.FAINT)
    if h[2]:
        out.append(f" {theme.G_WARN} slept then", theme.WARN)
    sp = snapshot.speedup(d, s)
    if sp and b is not None and a > 0:
        r = b / a                                    # (of the printed seconds: the printed ratio agrees)
        if new:
            out.append(f"  {theme.ARROW} ", theme.FAINT).append(textfmt.fmt_secs(b), theme.VALUE)
        out.append("  ").append(textfmt.x_faster(r), f"bold {theme.OK if r <= 1 else theme.WARN}")
        out.append(f"  saved {textfmt.fmt_secs(a - b)}" if a >= b else f"  lost {textfmt.fmt_secs(b - a)}", theme.DIM)
    return out


def screening_rows(d, width, n=5):
    """The dive's first Phase 1 result: a title line and its top n movesets with average scores."""
    if not d.screens:
        return []
    b = d.screens[0]
    more = [x["label"] for x in d.screens[1:] if x["label"]]
    right = f"{b['secs']:.1f}s" + (f" {theme.DOT} {b['pruned']} more pruned" if b["pruned"] else "")
    out = [widgets.section_rule_fit("screening", width, right + (f" {theme.DOT} + {', '.join(more)}" if more else ""), right)]
    best = max((r[2] for r in b["rows"]), default=0)
    for rank, mv, avg in b["rows"][:n]:
        out.append(Text.assemble((f"{rank:>2} ", theme.FAINT), (f"{avg:>4}", f"bold {theme.OK}" if avg == best else theme.VALUE),
                                 "  ", pokedata.moves_text(mv, theme.DIM), no_wrap=True, overflow=theme.ELLIP))
    return out


VS_MIN_W = 46            # the vs-last panel's narrowest width: below it the slugs, not the numbers, would be cut


def vslast_panel(s, width, n=8):
    """This bake against the last cold bake, headline only: the overall factor, the time saved, n,
    what was left out and why (no per-dive list: the selected dive's own speed-up is in its details).
    n: unused (the panel's rows are padded by its row)."""
    lines, note = vs_lines(s, width)
    out = []
    for t in lines:                                  # whole phrases per line, never cut mid-word
        out += widgets.wrap_spans(t, max(10, width - 4))
    return widgets.panel("vs last cold bake", Group(*out), note=note)


def cold_date(s):
    """The newest cold bake the history compares against ('2026-12-05'), or None: the throughput's
    bottom border names it once; other rows drop it when theirs is the same bake."""
    srcs = sorted({logparse.stamp_label(x) for x in s["history"].get("slug_logs", [])})
    return srcs[-1] if srcs else None


def vs_lines(s, width=99):
    """(lines, note) of the vs-last figures: the headline (factor, time saved, n), what was left out
    and why; note: which cold bake it is measured against."""
    pairs = [(d, snapshot.speedup(d, s)) for d in s["dives"] if d.state == "done"]
    have = [(d, sp) for d, sp in pairs if sp and not d.slept and not sp[2]]
    head = Text(no_wrap=True, overflow=theme.ELLIP)
    new_n = sum(1 for d, sp in pairs if not sp)
    if have:
        old = sum(sp[0] for _, sp in have)
        new = sum(d.minutes for d, _ in have)
        head.append(textfmt.x_faster(new / old) if old else "-", f"bold {theme.OK if new <= old else theme.WARN}").append(" overall", theme.DIM)
        head.append(f"   saved {textfmt.fmt_min(old - new)}" if old >= new else f"   lost {textfmt.fmt_min(new - old)}", f"bold {theme.VALUE}")
        head.append(f"   n={len(have)}", theme.FAINT)
    elif not s["history"].get("slugs"):
        head.append("no cold-bake history found (older overnight_*.log with dive times)", theme.FAINT)
    else:
        head.append("no finished dive with a last cold time yet", theme.FAINT)
    lines = [head]
    if s["thr"].get("warm") is not None:
        lines.append(Text.assemble((f"WARM bake ({s['thr']['warm']:.0%} cache hits):", f"bold {theme.WARN}"),    # two phrases: a
                                   (" speed-up mostly cache, not engine", theme.WARN)))                         # wrap at the colon
    lines += [Text(x, f"italic {theme.DIM}") for x in slept_out(pairs)]    # (a note: what was left out, not a warning)
    if new_n:
        lines.append(Text(f"{new_n} new or warm-only: no history", theme.FAINT))
    srcs = sorted({logparse.stamp_label(x) for x in s["history"].get("slug_logs", [])})
    note = f"vs {srcs[-1]}" + (f" (+{len(srcs) - 1} older)" if len(srcs) > 1 and width >= 56 else "") if srcs else ""
    return lines, note


def slept_out(pairs):
    """The left-out wording of a vs-last figure, by cause: dives that slept in THIS bake and dives
    whose LAST COLD run slept (a clock jump or a log gap: either time is not the engine's)."""
    this = sum(1 for d, sp in pairs if sp and d.slept)
    old = sum(1 for d, sp in pairs if sp and sp[2] and not d.slept)
    out = []
    if this:
        out.append(f"{this} that slept this bake, left out")
    if old:
        out.append(f"{old} whose last cold run slept, left out")
    return out


# 3-row digits from half and full blocks (each glyph 3 cells wide, 'm' 5, ':' 1): the header's hero
# when the screen is at least HERO_H rows (shed on a smaller one: the plain ETA stays on line 1).
HERO_H, HERO_W = 70, 150


def hero(s, now):
    """The big ETA block: the time left in 3-row digits (a gradient, bright on top), beside it the
    finish clock and the same qualifiers as line 1 in plain text. None when there is no ETA."""
    t = s["thr"]
    if t["eta_s"] is None or s["chain"]["result"] not in ("running", "stalled"):
        return None
    big = widgets.big_text("~" + textfmt.fmt_dur(t["eta_s"]))
    cols = [theme.ACC_BRIGHT, theme.ACCENT, theme.ACC_DARK] if not theme.MONO else [None] * 3
    when = textfmt.fmt_when(now + timedelta(seconds=t["eta_s"]), now) if t["eta_s"] < 6 * 86400 else "-"
    side = [Text("ETA ", theme.FAINT).append(f"{theme.ARROW} ", theme.FAINT).append(when, f"bold {theme.ACC_BRIGHT}"),
            Text("time left: the dives" + (" + the tail steps" if t["tail_known"] else
                                           f" + the tail steps ({', '.join(t['tail_missing'])}: no history)" if t.get("tail_s") is not None
                                           else " (no tail history)"), theme.FAINT),
            Text("excl. Master" if t.get("eta_excl_ml") else "", f"italic {theme.DIM}")]
    # under it: the same time by part, each in its row's colour (a part with no history: "?")
    split = Text()
    for name, secs in t.get("eta_split") or []:
        split.append(" + " if split.plain else "", theme.FAINT)
        split.append(name, theme.DIM if name == "tail" else f"bold {theme.league_text(name)}")
        split.append(f" {textfmt.fmt_dur(secs)}" if secs is not None else " ?", theme.VALUE if secs is not None else theme.WARN)
    if split.plain:
        side[2] = split.append("   " if side[2].plain else "").append_text(side[2])
    if any(a > t["dives_end"] and snapshot.pace_flagged(o, u) for o, u, _, a in (t.get("pace_alt") or {}).values()):
        side[2].append("  low?" if side[2].plain else "low?", f"bold {theme.WARN}")
    w = max(len(r) for r in big)
    return [Text(" ").append(b.ljust(w), f"bold {c}" if c else "bold").append("   ").append_text(x) for b, c, x in zip(big, cols, side)]


def oneline(s):
    ch, t = s["chain"], s["thr"]
    parts = [f"bake {s['n_done']}/{s['n_total']}" + (f" ({100 * s['n_done'] / s['n_total']:.0f}%)" if s["n_total"] else "")
             + (f" + ML {s['ml']['done']}/{s['ml']['n'] or '?'}" if s.get("ml") and s["parser"] is not None else "")]
    if s["n_failed"]:
        parts.append(f"{s['n_failed']} FAILED")
    if s["live"]:
        d = s["live"]
        el = (s["now"] - d.start).total_seconds() if d.start else 0
        if d.phase2 and d.p2_lo is None and not d.phase.startswith(POST_P2):
            ph = f" P2 {d.phase2[0]}/{d.phase2[1]}"
        else:
            ph = f" {d.phase}" if d.phase else ""
        parts.append(f"{d.slug} {textfmt.fmt_dur(el)}{ph}")
    elif ch["step"] is not None:
        parts.append(f"step {ch['step'].short}")
    if ch["result"] in ("success", "failed"):
        parts.append(ch["result"].upper())
    elif t["eta_s"] is not None:
        parts.append(f"ETA {textfmt.fmt_when(s['now'] + timedelta(seconds=t['eta_s']), s['now'])} ({textfmt.fmt_dur(t['eta_s'])}{'' if t['tail_known'] else '+tail'}"
                     f"{' excl. Master' if t.get('eta_excl_ml') else ''})")
    elif t.get("waiting_list"):
        parts.append("ETA: waiting for the dive list")
    if t["sims_s"] and s["live"]:
        parts.append(f"{textfmt.fmt_rate(t['sims_s'])} sims/s")
    red = [a for sev, a in s["alerts"] if sev == "red"]
    yel = [a for sev, a in s["alerts"] if sev == "yellow"]
    parts.append(f"!! {red[0]}" if red else f"! {oneline_alert(yel[0])}" if yel else "ok")
    return " | ".join(parts)


ONELINE_ALERT = 64               # --oneline: a yellow alert's room


def oneline_alert(msg, n=ONELINE_ALERT):
    """A yellow alert for --oneline: whole when it fits; else without its parenthesised details
    (file lists, figures), so the actionable half after them stays ("sprite cache: 2 stub files:
    delete before a dive embeds them"); only then cut, between phrases."""
    if len(msg) <= n:
        return msg
    m = re.sub(r" \([^()]*\)", "", msg)
    return m if len(m) <= n else widgets.fit_units(m, n)


def summaries_note(s):
    """--watch with the chart helper on, while summaries are missing: ' summaries 12/72 ' (finished
    dives whose chart summary is built / all finished dives with a replay blob), and why the
    building waits when it does (memory, another dashboard's helper, a stop). Else an empty Text."""
    J = summary._JOBS
    n = sum(1 for d in s["dives"] if d.state == "done" and d.replay)
    if not J["on"] or not J["left"] or not n:
        return Text("")
    why = (f": paused, memory {J['paused']}% free" if J.get("paused") is not None else
           ": another dashboard's helper runs" if J.get("other") else ": stopped (see the chart panel)" if J.get("halt") else
           ", building" if J.get("proc") is not None else "")
    return Text(f" summaries {max(0, n - J['left'])}/{n}{why} ", f"italic {theme.DIM}")
