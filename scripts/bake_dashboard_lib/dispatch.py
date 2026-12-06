"""Events to UI state: handle_event (keys, mouse against the hit map). Pure; side effects are actions."""
import dataclasses
import math
import time

from . import textfmt, keymap, input, motion, hitmap, snapshot, uistate, summary, spgap, ordering, finder, compare, ledstrip, gapviews, layout


def browse_key(ui, key, s):
    """handle_key for browse mode (pure): a plain list in the current sort order."""
    rep = dataclasses.replace
    order = [d.slug for d in ordering.tick_sorted(s, ui.sort)]
    if key in ("up", "down", "left", "right", "j", "k", "g", "G") and order:
        if key == "g":
            return rep(ui, sel=order[0], ms=0)
        if key == "G":
            return rep(ui, sel=order[-1], ms=0)
        i = order.index(ui.sel) if ui.sel in order else 0    # nothing selected: the screen shows row 0
        step = 1 if key in ("down", "right", "j") else -1      # (browse_shown), so the first Down goes to row 1
        i = max(0, min(len(order) - 1, i + step))
        return rep(ui, sel=order[i], ms=0 if order[i] != ui.sel else ui.ms)
    if key == "s":
        return rep(ui, sort=spgap.BROWSE_SORTS[(spgap.BROWSE_SORTS.index(ui.sort) + 1) % len(spgap.BROWSE_SORTS)] if ui.sort in spgap.BROWSE_SORTS
                   else spgap.BROWSE_SORTS[0])
    if key in ("\r", "\n"):
        sel = ui.sel if ui.sel in order else (order[0] if order else None)
        return rep(ui, sel=sel, focus=bool(sel))
    if key in ("x", "o") and order and ui.sel not in order:   # act on the row the screen shows
        return uistate.mark_or_open(rep(ui, sel=order[0]), key, s)
    return None                                      # the shared keys (handle_key)


def grid_move(s, sel, key, width=None, col=None, fold=False):
    """(new selection, its column) on the LED strip as a grid (led_layout at this width): left /
    right step through the current league's cells (clamped at its ends); up / down move one
    screen line to the column `col` (the one Up / Down started from, remembered by the caller;
    else the current one), clamped to that line's length only, so Great -> Ultra -> Master and
    back returns to the same cell, and a league that wraps behaves like a grid at any width.
    fold: the page folds finished leagues to a meter (finished_leagues), so up / down skip their
    lines (not drawn) unless the selection is on one."""
    lines = ledstrip.led_layout(s, width or 200)["lines"]
    pos = next(((r, c) for r, (_, ids) in enumerate(lines) for c, x in enumerate(ids) if x == sel), None)
    if pos is None:
        return sel, col
    r, c = pos
    if key in ("up", "down"):
        gone = ledstrip.finished_leagues(s) if fold else set()
        seen = [i for i, (lg, _) in enumerate(lines) if lg not in gone or i == r]
        k = seen.index(r)
        ids = lines[seen[max(0, min(len(seen) - 1, k + (1 if key == "down" else -1)))]][1]
        want = c if col is None else col
        return ids[min(want, len(ids) - 1)], want
    row = [x for lg, ids in lines if lg == lines[r][0] for x in ids]
    return row[max(0, min(len(row) - 1, row.index(sel) + (1 if key == "right" else -1)))], None


def hit_span(hits, x, y):
    """(x0, x1, target) of the hit-map run at cell (x, y), or None."""
    for sp in (hits or {}).get(y, ()):
        if sp[0] <= x < sp[1]:
            return sp
    return None


STEP_KEYS = ("left", "right", "up", "down", "j", "k")   # adjacent steps: they never set Tab's target (ui.prev)


def handle_event(ui, ev, s, hits=None, width=None, fold=False, now=None, tables=None):
    """One input event -> new UI: a key (handle_key) or a MouseEv (handle_mouse, against the hit
    map of the frame on screen). Pure: the clock comes in as `now`. A selection change by a JUMP
    (anything but STEP_KEYS and the wheel; Tab sets it itself) remembers the old selection in
    ui.prev for Tab; while "/" is typing the selection follows the prompt, and accepting it
    remembers where the search started."""
    if isinstance(ev, input.MouseEv):
        if ui.fin_up:                                # the finish banner: a click / press / wheel dismisses it,
            if ev.kind in ("click", "double", "press", "wheel"):     # and nothing reaches the page under it
                return dataclasses.replace(ui, fin_up=False, drag=None)
            return ui
        new = handle_mouse(ui, ev, s, hits, width, fold, now, tables)
        sp = hit_span(hits, ev.x, ev.y)              # (a click on an arrow's footer cap is a step too)
        step = ev.kind == "wheel" or bool(sp and sp[2][0] == "key" and sp[2][1] in STEP_KEYS)
    else:
        new = handle_key(ui, ev, s, width, fold)
        step = ev in STEP_KEYS or ev == "\t"
    if ui.search is not None:                        # "/": typing moves the selection; accepting is the jump
        if new.search is None and ui.search_from and new.sel != ui.search_from:
            new = dataclasses.replace(new, prev=ui.search_from)
        return new
    if not step and new.sel != ui.sel and ui.sel is not None and new.search is None:
        new = dataclasses.replace(new, prev=ui.sel)
    return new


def tab_flip(ui, s):
    """Tab: swap the selection and ui.prev (the dive jumped from); a message when there is none (or
    it is no longer in this snapshot: a new bake log)."""
    ids = snapshot.nav_ids(s)
    if not ui.prev or ui.prev not in ids:
        return dataclasses.replace(ui, prev=None, msg="tab: no earlier dive to flip to", msg_at=time.time())
    return dataclasses.replace(ui, sel=ui.prev, prev=ui.sel, ms=0, cell=None, zoom=None, col=None)


def _step_sel(ui, s, delta, table=False):
    """The selection moved `delta` dives: through the dive table's order (table) or the bake's."""
    ids = [d.slug for d in ordering.tick_sorted(s, ui.sort, ui.sort_rev)] if table else snapshot.nav_ids(s)
    if not ids:
        return ui
    if ui.sel in ids:
        i = max(0, min(len(ids) - 1, ids.index(ui.sel) + delta))
    elif s.get("browse"):                            # browse shows row 0 when nothing is selected (browse_shown)
        i = max(0, min(len(ids) - 1, delta))
    else:
        live = s["live"].slug if s.get("live") else None
        i = ids.index(live) if live in ids else 0
    return dataclasses.replace(ui, sel=ids[i], ms=0 if ids[i] != ui.sel else ui.ms, cell=None, zoom=None)


def board_step(ui, s, delta):
    """[ / ] and the wheel over the SP gap board: the selection moves `delta` rows in the board's
    order (board_order for the strip mode), clamped at the ends; from the top when the selection is
    not on the board."""
    ids = [d.slug for d in gapviews.board_order(s, gapviews.board_kind(ui.strip))]
    if not ids:
        return dataclasses.replace(ui, msg="[ ]: no chart summary yet (the SP gap board is empty)", msg_at=time.time())
    i = max(0, min(len(ids) - 1, ids.index(ui.sel) + delta)) if ui.sel in ids else 0
    return dataclasses.replace(ui, sel=ids[i], ms=0 if ids[i] != ui.sel else ui.ms, cell=None, zoom=None)


def zoom_from(geo, c0, c1):
    """The SP-rank span (lo, hi) the plot columns c0..c1 cover (geometry from scatter_rows). A rank
    is drawn in pixel rint((rhi - rank) / span * (PX - 1)), so pixel p holds the ranks within half
    a pixel of its centre: the edges widen by that half pixel (else the outermost columns' spreads
    fall outside the zoom), clamped to the plot's own span."""
    a, b = min(c0, c1) * geo["sx"], max(c0, c1) * geo["sx"] + geo["sx"] - 1
    span = max(1.0, geo["rhi"] - geo["rlo"])
    hi = min(geo["rhi"], geo["rhi"] - (a - 0.5) / max(1, geo["PX"] - 1) * span)
    lo = max(geo["rlo"], geo["rhi"] - (b + 0.5) / max(1, geo["PX"] - 1) * span)
    lo_i = max(1, int(math.ceil(lo - 1e-9)))         # (whole ranks inside the widened span)
    return lo_i, max(int(math.floor(hi + 1e-9)), lo_i + 1)


def geo_key(sid, tables=None):
    """(slug, moveset, chart kind) of a plot id's geometry, or None: what a drag is keyed on. A plot
    gets a new id each time its block is redrawn (a hover redraws it), so a drag spanning several
    frames must not be keyed on the id."""
    tables = hitmap._FRAME if tables is None else tables
    g = tables["scatter"].get(sid) or tables["prev_scatter"].get(sid)
    return (g["slug"], g["mi"], g["kind"]) if g and g.get("slug") else None


def geo_find(key, tables=None):
    """The current frame's geometry of the plot geo_key() named (the previous frame's if gone), or None."""
    tables = hitmap._FRAME if tables is None else tables
    for tab in (tables["scatter"], tables["prev_scatter"]):
        for g in reversed(list(tab.values())):
            if g.get("slug") and (g["slug"], g["mi"], g["kind"]) == key:
                return g
    return None


def handle_mouse(ui, ev, s, hits, width=None, fold=False, now=None, tables=None):
    """A mouse event against the frame's hit map (what each cell is) -> new UI. See the MOUSE_HELP
    table: click selects, double-click opens, the wheel steps, a drag on the plot zooms. Pure.
    With the "/" prompt open, a mouse action that moves the selection or opens the focus view
    accepts the search first (as Enter would): the prompt never stays open behind it, and a later
    Esc does not undo the click."""
    new = _handle_mouse(ui, ev, s, hits, width, fold, now, tables)
    if ui.search is not None and new.search is not None and (new.sel != ui.sel or new.focus != ui.focus):
        new = dataclasses.replace(new, search=None, search_from=None, query=ui.search or None)
    return new


def _handle_mouse(ui, ev, s, hits, width=None, fold=False, now=None, tables=None):
    rep = dataclasses.replace
    tables = hitmap._FRAME if tables is None else tables
    now = time.time() if now is None else now
    if not ui.mouse:
        return ui
    sp = hit_span(hits, ev.x, ev.y)
    t = sp[2] if sp else None
    if ev.tgt is not None:                           # a double-click: the target its FIRST click hit (the
        t, sp = ev.tgt, None                         # first click may have moved the page under the pointer)
    if t and t[0] == "plot":                         # (plot, scatter id, row) + the column
        t = t + (ev.x - sp[0],)
    k = ev.kind
    if k in ("move", "drag"):
        new = rep(ui, hover=t) if t != ui.hover else ui
        if k == "drag" and ui.drag and t and t[0] == "plot" and geo_key(t[1], tables) == ui.drag[0]:
            new = rep(new, drag=(ui.drag[0], ui.drag[1], t[3]))
        return new
    if ui.helping:                                   # a click closes the help, like a key
        return rep(ui, helping=False, help_page=0) if k in ("click", "double") else ui
    if k == "press":
        if t and t[0] == "plot" and not ui.popup and geo_key(t[1], tables):    # may start a zoom drag
            return rep(ui, drag=(geo_key(t[1], tables), t[3], t[3]), hover=t)
        return ui
    if k == "release":
        d = ui.drag
        if d is None:
            return ui
        new = rep(ui, drag=None)
        g = geo_find(d[0], tables)
        if abs(d[2] - d[1]) >= 2 and g is not None:
            lo, hi = zoom_from(g, d[1], d[2])
            new = rep(new, zoom=(g["slug"], g["mi"], g["kind"], lo, hi), cell=None, drag=None, hover=None)
        return new
    if k == "wheel":
        if ui.popup:
            p = ui.popup
            return rep(ui, popup=p[:4] + (max(0, p[4] + ev.btn),))
        kind = t[0] if t else None
        if kind in ("row", "sort") or (kind == "panel" and str(t[1]).startswith("dive table")) or \
                (s.get("browse") and kind == "panel" and str(t[1]).startswith("dives")):   # (browse: its table order)
            return _step_sel(ui, s, ev.btn, table=True)
        if kind == "board" or (kind == "alt" and t[3] == "board") or (kind == "panel" and str(t[1]).startswith("SP gap board")):
            return board_step(ui, s, ev.btn)
        if kind == "alt":                            # (a table's star: the table's order)
            return _step_sel(ui, s, ev.btn, table=True)
        if kind in ("led", "rib", "plot", "charttitle", "legend", "zoomnote", "item", "spread", "ms") or \
                (kind == "panel" and str(t[1]).startswith(("dives", "chart", "details", "selected", "live"))):
            return _step_sel(ui, s, ev.btn)
        return ui
    if k not in ("click", "double"):
        return ui
    dbl = k == "double"
    kind = t[0] if t else None
    if ui.popup:                                     # the popup: its own targets; a click outside closes it
        box = tables.get("popup")                    # (x0, y0, w, h) as drawn: its title / border are inside too
        inside = kind == "pop" or (box is not None and box[0] <= ev.x < box[0] + box[2] and box[1] <= ev.y < box[1] + box[3])
        if dbl and not inside:                       # (the second half of the double-click that opened it, as a rule)
            return ui
        if inside:
            if kind == "pop" and t[1:2] == ("close",):
                return rep(ui, popup=None)
            return ui                                # (an opponent row: registered for a later "open that matchup")
        return rep(ui, popup=None)
    if kind in ("led", "rib", "item", "row", "board"):
        x = t[1]
        new = rep(ui, sel=x, ms=0 if x != ui.sel else ui.ms, cell=None if x != ui.sel else ui.cell,
                  zoom=None if x != ui.sel else ui.zoom)
        if kind == "item" and ui.hbin and x in ui.hbin[3]:
            new = rep(new, hbin=ui.hbin[:4] + (ui.hbin[3].index(x),) + ui.hbin[5:])
        if dbl and not x.startswith("ml:"):
            new = rep(new, focus=True)
        return new
    if kind == "sort":
        key = t[1]
        return rep(ui, sort=key, sort_rev=not ui.sort_rev if ui.sort == key else False)
    if kind == "bin":
        info = tables["bins"].get(t[1:])
        if not info:
            return ui
        ids = tuple(x for x, _ in info[2]) + tuple(x for x, _ in info[3])
        if not ids:
            return rep(ui, hbin=None)
        # the same bar: keyed on its league and time range (not its index: a bar whose geometry moved
        # still cycles when the click lands on the range it showed)
        same = ui.hbin is not None and ui.hbin[0] == t[1] and info[0] <= (ui.hbin[5] * ui.hbin[6]) ** 0.5 < info[1] \
            and ui.hbin[3] == ids
        j = (ui.hbin[4] + 1) % len(ids) if same else 0
        return rep(ui, hbin=(t[1], t[2], t[3], ids, j, info[0], info[1]), sel=ids[j], ms=0 if ids[j] != ui.sel else ui.ms,
                   cell=None)
    if kind == "plot":
        geos = tables["scatter"]
        if not geos.get(t[1], {}).get("slug"):
            return ui
        g = geos[t[1]]
        r, c = t[2], t[3]
        d = next((x for x in s["dives"] if x.slug == g["slug"]), None)
        if d is None:
            return ui
        if (r, c) in g["placed"]:                    # a highlight marker: the comparison popup
            return compare.open_popup(ui, s, d, g["mi"], g["placed"][(r, c)])
        import numpy as np
        idx = tuple(int(i) for i in g["sub"][np.nonzero((g["r"] == r) & (g["c"] == c))[0]])
        if not idx:                                  # empty space: clears the list
            return rep(ui, cell=None)
        return rep(ui, cell=(g["slug"], g["mi"], g["kind"], r, c, idx))
    if kind == "spread":
        d = uistate.block_pick(s, ui.sel) if not s.get("browse") else ordering.browse_shown(s, ui)
        if d is None or not ui.cell:
            return ui
        return compare.open_popup(ui, s, d, ui.cell[1], t[1])
    if kind == "legend":
        if dbl:
            d = uistate.block_pick(s, ui.sel) if not s.get("browse") else ordering.browse_shown(s, ui)
            st, sm = summary.chart_state(s, d) if d is not None else ("none", None)
            if st == "ok":
                mi = ui.ms % len(sm["movesets"])
                if t[1] == "slayer":                 # the slayer spreads as a list (as a clicked cell's)
                    sl = tuple(int(i) for i in sm["arrays"].get(f"slayer{mi}", ()))
                    return rep(ui, flash=None, cell=(d.slug, mi, ui.chart, -1, -1, sl)) if sl else ui
                return compare.open_popup(rep(ui, flash=None), s, d, mi, sm["movesets"][mi][t[1]])
            return ui
        return rep(ui, flash=(t[1], now + FLASH_S))
    if kind == "ms":                                 # the identity card's gap strip: show that moveset
        return rep(ui, ms=t[1], cell=None, zoom=None)
    if kind == "alt":                                # a star: that dive, showing the moveset that gaps more
        new = rep(ui, sel=t[1], ms=t[2], cell=None, zoom=None)
        return rep(new, focus=True) if dbl else new
    if kind == "zoomnote":
        return rep(ui, zoom=None)
    if kind == "charttitle":
        return rep(ui, action="open") if dbl else ui
    if kind == "key":
        key = t[1]
        if key == "\r" and ui.focus:
            return ui
        if ui.search is not None:                    # a toolbar click while "/" is open: the prompt is accepted
            ui = rep(ui, search=None, search_from=None, query=ui.search or None)    # first, the key then acts
        return handle_key(ui, key, s, width, fold)
    if kind == "step":
        if ui.log_step == t[1]:
            return rep(ui, log_step=None)
        return rep(ui, log_step=t[1], log_mode="small" if ui.log_mode == "off" else ui.log_mode)
    if kind == "chip":
        hit = chip_dive(s, t[1], ui.sel)
        if isinstance(hit, tuple):                   # a step's chip: that step's log
            return rep(ui, log_step=hit[1], log_mode="small" if ui.log_mode == "off" else ui.log_mode)
        return rep(ui, sel=hit, ms=0) if hit else ui
    if kind == "panel":
        title = str(t[1])
        if title.startswith("log"):
            return rep(ui, log_step=None) if ui.log_step else handle_key(ui, "l", s, width, fold)
        if title == "dive durations":
            return handle_key(ui, "b", s, width, fold)
        return ui
    return rep(ui, cell=None, hbin=None) if (ui.cell or ui.hbin) and kind is None else ui


def chip_dive(s, msg, cur=None):
    """What an attention chip's click selects: the dive it names (its slug or short name), else the
    dives its kind is about (a sprite fetch that failed: the dives whose log had it; warnings: the
    dives with a real warning; FAILED; a sleep: the dives that slept; a quiet / stalled log: the
    live dive), the next one after cur when several are; a step's chip: ("step", label); else None."""
    dives = s["dives"]
    hit = next((d.slug for d in dives if d.slug in msg), None) or \
        next((d.slug for d in dives if textfmt.short_slug(d.slug) in msg), None)
    if hit:
        return hit
    if msg.startswith("step FAILED"):
        st = next((x for x in s["steps"] if x.state == "failed"), None)
        return ("step", st.label) if st is not None else None
    p = s.get("parser")
    if msg.startswith("sprite fetch failed"):
        ids = list(dict.fromkeys(w[2] for w in (p.warnings if p else []) if w[2] and "sprite for" in w[1]))
    elif "warning" in msg:
        ids = [d.slug for d in dives if snapshot.real_warnings(d)]
    elif "FAILED" in msg:
        ids = [d.slug for d in dives if d.state == "failed"]
    elif msg.startswith("sleep?"):
        ids = [d.slug for d in dives if d.slept]
    elif msg.startswith(("log quiet", "log stalled", "slow dive")) and s.get("live") is not None:
        ids = [s["live"].slug]
    else:
        ids = []
    if not ids:
        return None
    return ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else ids[-1 if msg.startswith("sprite") else 0]


FLASH_S = 1.0                    # a clicked legend entry's marker flashes this long


def key_flash(key, now, last):
    """The footer cap a pressed key flashes, ('key', key), or None: not a footer key, or under
    FAST_S after the last key (a held arrow never animates). Enter arrives as \\n in cbreak mode."""
    if not isinstance(key, str) or not key or now - last < motion.FAST_S:
        return None
    k = "\r" if key == "\n" else key
    caps = {keymap.KEY_OF.get(x, x) for uni, asc, *_ in keymap.KEYS for x in (uni.split() + asc.split())}
    return ("key", k) if k in caps else None


def handle_key(ui, key, s, width=None, fold=False):
    """(UI, key, snapshot, LED strip width, the page folds finished leagues) -> new UI. Pure, so
    the key map is testable without a terminal (o and w only set ui.action; do_action runs them).
    Arrow keys arrive as 'up' / 'down' / 'left' / 'right' (read_keys). Browse mode (s["browse"]):
    browse_key first. ui.col, the column Up / Down keep, is forgotten by any other move."""
    new = _handle_key(ui, key, s, width, fold)
    if key not in ("up", "down") and new.sel != ui.sel and new.col is not None:
        new = dataclasses.replace(new, col=None)
    if new.focus and (new.sel or "").startswith("ml:"):
        new = dataclasses.replace(new, focus=False)   # a Master guide has no focus view: its slot, main page
    return new


def _handle_key(ui, key, s, width=None, fold=False):
    rep = dataclasses.replace
    ui = rep(ui, reread=False)
    if not key:
        return ui
    if ui.fin_up:                                    # the finish banner: any key dismisses it, and only that
        return rep(ui, fin_up=False)
    if ui.helping:                                   # any key closes the help and does nothing else
        if key in (" ", "down") and layout._LAYOUT.get("help_paged"):     # (paginated: space / down turn the page)
            return rep(ui, help_page=ui.help_page + 1)
        return rep(ui, helping=False, help_page=0)
    if ui.search is not None:                        # "/" prompt: letters go to it, not to commands
        if key == "\x1b":
            return rep(ui, search=None, sel=ui.search_from, search_from=None)
        if key in ("\r", "\n"):
            return rep(ui, search=None, search_from=None, query=ui.search or None)
        if key in ("\x7f", "\x08"):
            q = ui.search[:-1]
        elif len(key) == 1 and key.isprintable():
            q = ui.search + key
        else:
            return ui                                # arrows etc. do nothing while typing
        hits = finder.search_hits(s, q)
        return rep(ui, search=q, sel=hits[0] if hits else ui.search_from, ms=0)
    if ui.popup is not None:                         # the comparison popup: its keys, any other closes it
        if key in ("\x1b", "q"):
            return rep(ui, popup=None)
        if key in ("up", "down", "k", "j"):
            return rep(ui, popup=ui.popup[:4] + (max(0, ui.popup[4] + (1 if key in ("down", "j") else -1)),))
        if key == "p":
            return compare.popup_cycle(ui, s)
        ui = rep(ui, popup=None)
    if s.get("browse"):
        r = browse_key(ui, key, s)
        if r is not None:
            return r
        if key in ("left", "right", "up", "down", "j", "k", "g", "G", "f", "b", "d", "t", "l", "v"):
            return ui                                # bake-view keys mean nothing here
    if key in ("h", "?"):
        return rep(ui, helping=True, help_page=0)
    if key == "\t":
        return tab_flip(ui, s)
    if key == "q":
        return rep(ui, focus=False) if ui.focus else rep(ui, quit=True)
    if key == "\x1b":                                # back out one thing at a time
        if ui.cell or ui.hbin or ui.log_step or ui.query:
            return rep(ui, cell=None, hbin=None, log_step=None, query=None)
        if ui.zoom:
            return rep(ui, zoom=None)
        return rep(ui, focus=False) if ui.focus else rep(ui, sel=None)
    if key == "/":
        if ui.focus:                                 # the focus view draws no prompt: typing into it would be blind
            return rep(ui, msg="/: search from the bake view (esc first)", msg_at=time.time())
        return rep(ui, search="", search_from=ui.sel)
    if key in ("n", "N"):
        hits = finder.search_hits(s, ui.query) if ui.query else []
        if not hits:
            return rep(ui, msg="no search to repeat: / searches" if not ui.query else f"/{ui.query}: no match", msg_at=time.time())
        i = hits.index(ui.sel) if ui.sel in hits else (-1 if key == "n" else 0)
        return rep(ui, sel=hits[(i + (1 if key == "n" else -1)) % len(hits)], ms=0)
    if key == "u":
        return rep(ui, mouse=not ui.mouse, hover=None, drag=None)
    if key == "a":
        return rep(ui, anim=not ui.anim)
    if key == "+":
        return compare.gains_cycle(ui, s)
    if key == "p":
        return compare.popup_cycle(ui, s)
    if key == "i":
        return rep(ui, swap=not ui.swap)
    if key == "e":
        if not ui.focus:
            return rep(ui, msg="e: the burn-down chart, in the focus view (enter)", msg_at=time.time())
        return rep(ui, burn=not ui.burn)
    if key == "r":
        return rep(ui, reread=True)
    if key == "l":
        return rep(ui, log_mode=uistate.LOG_MODES[(uistate.LOG_MODES.index(ui.log_mode) + 1) % len(uistate.LOG_MODES)])
    if key == "t":
        return rep(ui, show_thr=not ui.show_thr)
    if key == "c":
        return rep(ui, chart=2 if ui.chart == 1 else 1)
    if key in ("m", "M"):
        return rep(ui, ms=ui.ms + (1 if key == "m" else -1))
    if key == "b":
        return rep(ui, hist_log=not ui.hist_log)
    if key == "d":
        return rep(ui, table=not ui.table)
    if key == "s":
        return rep(ui, sort=spgap.SORTS[(spgap.SORTS.index(ui.sort) + 1) % len(spgap.SORTS)] if ui.sort in spgap.SORTS else spgap.SORTS[0], sort_rev=False)
    if key == "v":
        return rep(ui, strip=spgap.STRIPS[(spgap.STRIPS.index(ui.strip) + 1) % len(spgap.STRIPS)])
    if key in ("x", "o", "w"):
        return uistate.mark_or_open(ui, key, s)
    if key in ("[", "]"):                            # hunt: step through the SP gap board's order
        return board_step(ui, s, 1 if key == "]" else -1)
    ids = snapshot.nav_ids(s)
    slugs = [d.slug for d in s["dives"]]
    if not ids:
        return ui
    live = s["live"].slug if s["live"] else None
    start = live if live in ids else None
    if key in ("j", "k") and ui.table and (ui.sort != "bake" or ui.sort_rev):
        ids = [d.slug for d in ordering.sort_dives(s, ui.sort, ui.sort_rev)]   # the dive table is on and sorted: follow it
    if key in ("j", "k"):
        if ui.sel in ids:
            i = (ids.index(ui.sel) + (1 if key == "j" else -1)) % len(ids)
        else:
            i = ids.index(start) if start else (0 if key == "j" else len(ids) - 1)
        return rep(ui, sel=ids[i], ms=0)
    if key in ("up", "down", "left", "right"):
        if ui.sel not in ids:
            return rep(ui, sel=start or ids[0], ms=0)
        new, col = grid_move(s, ui.sel, key, width, ui.col, fold)
        return rep(ui, sel=new, col=col, ms=0 if new != ui.sel else ui.ms)
    if not slugs:
        return ui
    if key == "g":
        return rep(ui, sel=slugs[0], ms=0)
    if key == "G":
        return rep(ui, sel=slugs[-1], ms=0)
    if key == "f":
        bad = next((d.slug for d in s["dives"] if d.state == "failed"), None)
        return rep(ui, sel=bad, ms=0) if bad else ui
    if key in ("\r", "\n"):
        if (ui.sel or "").startswith("ml:"):         # a Master guide has no focus view
            return ui
        sel = ui.sel or live or slugs[0]
        return rep(ui, sel=sel, focus=bool(sel))
    return ui
