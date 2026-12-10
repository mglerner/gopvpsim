"""The page: which blocks fit a console (compaction levels), the cross-frame block cache, frame()."""
import dataclasses
import itertools
import os
import time
from datetime import datetime

from rich.console import Group
from rich.table import Table
from rich.text import Text

from . import textfmt, keymap, theme, motion, hitmap, frames, snapshot, uistate, summary, spgap, finder, plots, compare, ledstrip, panels, gapviews, details, divetable, histograms, focusview, help, finish, browser


def grid_col(W):
    """The screen's one vertical grid line from the right (150 columns or more): the selected-dive
    block's details column (W - chart_width), which the chain steps and the bottom band's right
    column share, so the seams of the bands stack (76 at 190)."""
    return W - plots.chart_width(W)


def band_widths(W):
    """(histograms, throughput, SP gap board) widths of the bottom band when the board is in it: the
    board on the grid line (grid_col: 76 at 190, full slugs fit), the histograms and the throughput
    splitting the rest 53:47 (60 and 54 at 190). Under 150 columns: the board a third."""
    bw = grid_col(W) if W >= 150 else max(panels.VS_MIN_W, min(63, W // 3))
    hw = (W - bw) * 53 // 100
    return hw, W - bw - hw, bw


def band_split(W, board, stack):
    """(histograms, throughput) widths in the bottom band: beside the board as band_widths; with no
    board, or the board under the throughput, the throughput on the grid line's column."""
    hw, tw, bw = band_widths(W)
    return (hw, tw) if board and not stack else (W - bw, bw)


def band_board(s, W, lv):
    """The SP gap board is in the bottom band: a wide screen, a level that keeps it, a summary."""
    return bool(lv.get("board") and W >= gapviews.BOARD_MIN_W and
                any(d.state == "done" and spgap.dive_gap(s, d) is not None for d in s["dives"]))


def board_stacked(s, console, W, lv, ui):
    """The SP gap board goes under the throughput (one column beside the histograms) rather than in a
    third column at the band's full height when that column would be more than 2 rows blank: early
    in a bake, a few summaries beside a 15-row throughput."""
    if not (band_board(s, W, lv) and ui.show_thr and lv["thr"]):
        return False

    def build(w, e):
        tw = band_widths(W)[1]
        th = _height(console, panels.throughput_panel(s, tw, lv["thr"] == "brief", 8,
                                               vs_rows=bool(lv["vslast"] and snapshot.vs_unusual(s))), tw)
        return th - (gapviews.n_summarised(s) + 1 + 2) > 2
    return _memo(("bstack", W, lv["thr"], lv["vslast"]), build)(W, 0)
CHART_GROW = 22                       # ... and its spare rows at most (one height for every selection)
CHART_H = 20                          # the selected-dive block's height before spare rows (190 x 88: grows)


def _lv(prev=None, **kw):
    out = dict(prev or dict(log=uistate.LOG_SMALL, legend=True, footer=True, thr="full", vslast=True, screen=True,
                            now="full", steps="full", hist=6, fold=False, chart=CHART_H, ribbon=True, board=True))
    out.update(kw)
    return out


# Compaction levels, mildest first; each sheds one more thing: the SP gap board, the log, the hints (legend, footer
# keys), the throughput details, the throughput (and the vs-last panel), the now panel's Phase 1
# column, the now panel to its key rows and the chain steps to one line, the histograms (smaller,
# then gone), finished league rows fold to a meter, the chain steps, the now panel; then the chart
# (the selected-dive block) shrinks, to the smallest plot (CHART_MIN), and last to 8 rows. In the
# large log mode the log is not shed (the user asked for it).
LEVELS = [_lv()]
for _kw in (dict(board=False), dict(log=0), dict(legend=False, footer=False), dict(thr="brief"), dict(thr=None, vslast=False),
            dict(screen=False), dict(now="brief", steps="compact"), dict(hist=3), dict(hist=0), dict(fold=True),
            dict(steps=None), dict(now=None), dict(chart=16), dict(ribbon=False), dict(chart=summary.CHART_MIN[1] + 3), dict(chart=8)):
    LEVELS.append(_lv(LEVELS[-1], **_kw))
_LAYOUT = {}
# --watch with the mouse on: the footer is measured into every level before this one (the first to
# shrink the chart); past it, it is spare-row only again
FOOT_KEEP_TO = next(i for i, lv in enumerate(LEVELS) if lv["chart"] != LEVELS[0]["chart"])


def frame(s, console, ui, refresh_in=None, shimmer=False, fit=None):
    """(lines, hit map, tables) of one --watch frame: the page (render) rendered to at most
    console.height screen lines, the comparison popup laid over it (it has its own hit targets, and
    a click outside it closes it), the hit map read off those lines, and the side tables the hit
    targets point into (hitmap.new_tables: this frame's own, left installed as hitmap._FRAME)."""
    tables = hitmap._FRAME = hitmap.new_tables(hitmap._FRAME)
    ui = ui or uistate.UI()
    r = render(s, console, ui, refresh_in, shimmer, fit)
    lines = console.render_lines(r, console.options.update(height=None))[:console.height]
    if ui.popup:
        pop = compare.popup_render(s, console, ui)
        if pop is not None:
            top, x0, y0 = pop
            lines = hitmap.overlay(lines, top, x0, y0)
            tables["popup"] = (x0, y0, max((sum(g.cell_length for g in ln) for ln in top), default=0), len(top))
    if finish.finish_up(s, ui):                             # the finish banner over the screen until a key, under the
        top, x0, y0 = finish.finish_render(s, console, ui)  # LED strip (its sweep plays there), over whole panels:
        strip = [y for y, sp in hitmap.hit_map(lines).items() if any(x[2][:1] in (("led",), ("rib",)) for x in sp)]
        text = ["".join(g.text for g in ln).lstrip() for ln in lines]
        tops = [y for y, t in enumerate(text) if t[:1] in ("╭", "┌", "+")]      # each panel's top border row
        y0 = next((y for y in tops if y > max(strip)), max(strip) + 2) if strip else y0
        y0 = min(y0, max(0, len(lines) - len(top)))
        end = next((y for y in tops if y >= y0 + len(top)), len(lines))   # down to the next panel's top
        if end - y0 > len(top):
            top = finish.finish_render(s, console, ui, end - y0)[0]
        lines = hitmap.overlay(lines, top, x0, y0)
    return lines, hitmap.hit_map(lines), tables


_MEMO = {}                                           # one render's side panels and their heights (see _memo)


def _memo(key, build):
    """build(w, e), remembered for the rest of this render (render() clears it): the layout search
    builds the same side panels at level after level. A remembered panel gets its own height back
    (_columns pads a column's last panel by setting it)."""
    def b(w, e):
        k = key + (w, e)
        if k not in _MEMO:
            r = build(w, e)
            _MEMO[k] = (r, getattr(r, "height", None))
        r, h0 = _MEMO[k]
        if hasattr(r, "height"):
            r.height = h0
        return r
    return b


# --watch, across frames: the final page's blocks as rendered lines, kept while nothing they draw
# can have changed (_XC["base"]: the snapshot, the second on the clock, the screen, the layout, the
# UI minus the pointer, _GEN). A pointer move then re-renders only the block that draws it
# (HOVER_KINDS): an LED hover redraws the strip, a plot hover the chart, nothing else. A running
# effect redraws only the block it is in (fx_draws), so animation does not switch the cache off.
# Measured event -> frame on screen at 190x88 on the December bake (148 dives, 87 with summaries;
# load 23-30 on 18 cores; events every 60 ms on a real-time model of this loop, so the figures
# include waiting for an effect frame or deferred work already in flight), median / max ms:
#   anim ON,  default view: LED hover 16/53, plot hover 29/35, LED click 41/88, arrow 43/72, wheel 42/75
#   anim ON,  dive table:   LED hover 29/57, LED click 52/85, arrow 56/79, sort click 48/110
#   anim OFF, dive table:   LED hover 14/46, LED click 54/90, arrow 51/103, sort click 43/67
# (at a human pace, 200 ms apart, default view, anim on: every event under 70 ms). A selection
# change keeps the previous layout; the exact one is computed once input pauses (IDLE_WORK_S).
_XC = {"base": None, "blocks": {}, "cbase": None, "common": {}}   # common: the blocks that do not read the UI
HOVER_KINDS = {"leds": ("led", "rib", "item", "board", "alt"), "sel": ("plot",), "bottom": ("bin", "sort", "row"), "foot": ("key",)}


class Pre:
    """Lines rendered earlier (a cached block) as a renderable of known height; .height (as on a
    Panel: _columns pads a column with it) adds blank lines of the lines' width."""

    def __init__(self, lines, width=None, grow=None):
        self.lines = lines
        self._h = len(lines)
        self.width = width
        self.height = None
        self.grow = grow                             # grow(height): the lines drawn that tall (a panel: its border moves)

    def __rich_console__(self, console, options):
        from rich.segment import Segment
        lines = self.lines
        if self.height and self.height > len(lines) and self.grow is not None:
            lines = self.grow(self.height)
        for line in lines:
            yield from line
            yield Segment.line()
        for _ in range((self.height or 0) - len(lines)):
            yield Segment(" " * (self.width or options.max_width))
            yield Segment.line()


def _xpanel(xc, console, key, build):
    """build(w, e) for _columns, its panel rendered once per (key, w, e) and kept in the cross-frame
    cache's UI-free part (a panel that reads no UI field); without the cache, build itself."""
    if xc is None:
        return build

    def b(w, e):
        def lines(h=None):
            k = ("panel",) + key + (w, e, h)
            got = xc["common"].get(k)
            if got is None or fx_draws("panel", got[1]):
                r = build(w, e)
                if h is not None:
                    r.height = h
                ls = console.render_lines(r, console.options.update(width=w, height=None))
                got = (ls, {t for sp in hitmap.hit_map(ls).values() for _, _, t in sp})
                if not fx_draws("panel", got[1]):
                    xc["common"][k] = got
            return got[0]
        return Pre(lines(), w, grow=lines)
    return b


def _xblock(xc, console, name, ui, build, deps=None, width=None):
    """build() (a renderable), or with the cross-frame cache on (xc) its lines, rendered once per
    (name, the pointer as far as this block draws it). deps (a tuple): the block reads no UI field
    but these, so it is kept across UI changes too (a new selection does not redraw the log). The
    geometry a block adds to _FRAME (plots, bins) is kept with it and put back on a hit, so the hit
    map's ids stay the same. width: the block's (default the console's; name it in deps or name)."""
    if xc is None:
        return build()
    if deps is not None:
        store, k = xc["common"], (name, deps)
    else:
        kinds = HOVER_KINDS.get(name.split(":")[0], ())
        store, k = xc["blocks"], (name, ui.hover if ui.hover and ui.hover[0] in kinds else None)
    hit = store.get(k)
    if hit is not None and not fx_draws(name, hit[3]):
        lines, sc, bins, _ = hit
        hitmap._FRAME["scatter"].update(sc)
        hitmap._FRAME["bins"].update(bins)
        return Pre(lines)
    r = build()
    lines = console.render_lines(r, console.options.update(height=None) if width is None else
                                 console.options.update(width=width, height=None))
    sc, bins, tset = {}, {}, set()
    for spans in hitmap.hit_map(lines).values():            # the geometry its targets point into (built now or earlier)
        for _, _, t in spans:
            tset.add(t)
            if t[0] == "plot" and t[1] in hitmap._FRAME["scatter"]:
                sc[t[1]] = hitmap._FRAME["scatter"][t[1]]
            elif t[0] == "bin" and t[1:] in hitmap._FRAME["bins"]:
                bins[t[1:]] = hitmap._FRAME["bins"][t[1:]]
    if not fx_draws(name, tset):                     # a frame of an effect is never kept (it would outlive it)
        store[k] = (lines, sc, bins, tset)
    return Pre(lines)


FX_BLOCKS = {"ripple": ("leds",), "glide": ("leds",), "finish": ("leds",), "draw": ("sel",)}


def fx_draws(name, targets):
    """A running effect draws in this block, so it is drawn afresh (and not kept): the strip's ripple,
    glide and finish sweep in 'leds', the chart's draw-in in 'sel', the click flash in whichever
    block holds the clicked target. Every other block stays cached while an effect runs."""
    if not motion._FX:
        return False
    base = name.split(":")[0]
    for e, blocks in FX_BLOCKS.items():
        if base in blocks and motion.fx(e) is not None:
            return True
    f = motion.fx("click")
    return f is not None and f[1] in targets


def _xdrop(name):
    """Forget the cached lines of one block (a sprite it drew as a placeholder has been decoded)."""
    _XC["blocks"] = {k: v for k, v in _XC["blocks"].items() if k[0] != name}


def _xcache(s, console, ui, refresh_in, shimmer, choice, bonus):
    """The cross-frame block cache for the final page of a --watch frame (or None: not watching).
    It stays on while an effect runs: fx_draws() redraws only the block the effect is in."""
    if refresh_in is None or not _XC.get("on"):
        return None
    cbase = (s["at"], id(s["dives"]), console.width, console.height, console.color_system, theme.ASCII, theme.MONO,
             int(time.time()), max(0, int(refresh_in)), shimmer, choice, bonus, hitmap._GEN[0])
    base = cbase + (bool(ui.msg and time.time() - ui.msg_at < spgap.MSG_S), bool(ui.flash and ui.flash[1] > time.time()),
                    dataclasses.replace(ui, hover=None))
    if _XC["cbase"] != cbase:
        _XC.update(cbase=cbase, common={})
    if _XC["base"] != base:
        _XC.update(base=base, blocks={})
    return _XC


def _height(console, r, w):
    k = ("h", id(r), w, getattr(r, "height", None))
    if k in _MEMO and _MEMO[k][0] is r:
        return _MEMO[k][1]
    n = len(console.render_lines(r, console.options.update(width=w, height=None)))
    if any(v[0] is r for kk, v in _MEMO.items() if kk[0] != "h" and len(kk) > 2):
        _MEMO[k] = (r, n)                            # only remembered panels: an id is not reused while they live
    return n


def _columns(console, cols, weights, W):
    """Columns of stacked panels, side by side, all one height. cols: lists of (build, fill);
    build(width, extra) returns a Panel; the fill item of a column (at most one) is rebuilt with
    the extra rows that make its column as tall as the tallest, else the last panel is padded."""
    tot = sum(weights)
    widths = [W * w // tot for w in weights]
    widths[-1] = W - sum(widths[:-1])
    built = []
    for col, w in zip(cols, widths):
        ps = [[b(w, 0), b, fill] for b, fill in col]
        hs = [_height(console, p[0], w) for p in ps]
        hs[-1] -= frames.vstack_joins(console, [p[0] for p in ps], w) if len(ps) > 1 else 0   # (VStack: one rule per join)
        built.append((ps, hs, w))
    target = max(sum(hs) for _, hs, _ in built)
    g = Table.grid(expand=True, padding=0)
    for w in widths:
        g.add_column(width=w)
    cells = []
    for ps, hs, w in built:
        short = target - sum(hs)
        k = next((i for i, p in enumerate(ps) if p[2]), None)
        if short and k is not None:
            ps[k][0] = ps[k][1](w, short)
            hs[k] = _height(console, ps[k][0], w) - (k == len(ps) - 1 and len(ps) > 1 and
                                                      frames.vstack_joins(console, [p[0] for p in ps], w))
            short = target - sum(hs)
        if short > 0:
            ps[-1][0].height = _height(console, ps[-1][0], w) + short
            hs[-1] += short
        cells.append(frames.VStack([p[0] for p in ps]) if len(ps) > 1 else ps[0][0])
    g.add_row(*cells)
    f = frames.Fused(g, list(itertools.accumulate(widths[:-1], initial=-1))[1:])
    f._h = max(sum(hs) for _, hs, _ in built)        # known height (see _pair)
    return f


def steps_width(s, cols):
    """The chain-steps panel's width for one or two columns of steps."""
    name = max((len(st.short) for st in s["steps"]), default=12)
    return 4 + cols * (name + 9) + 2 * (cols - 1)


ELLIP_CH = "…"                                       # Rich's ellipsis (overflow="ellipsis")


def now_steps(console, s, W, lv, shimmer):
    """[now | chain steps] side by side, one height. When the now panel is the shorter by more than
    2 rows (a quiet chain: 'waiting', a finished summary), the steps take one more column; when
    that still leaves blank rows, the now panel stands alone with the steps on one line under it
    (no panel padded with blank rows)."""
    brief = lv["now"] == "brief"
    cols = 2 if W >= 150 else 1

    def now_lines(w):
        return console.render_lines(panels.now_panel(s, w, brief, shimmer, lv["screen"]), console.options.update_width(w))
    for c in (cols, cols + 1):
        sw = steps_width(s, c)
        gw = grid_col(W)
        if c == cols and W >= 150 and sw < gw and W - gw >= 60:
            # on the screen's grid line (the details column's seam below) when the now panel loses
            # nothing to it: no text cut, no row more (else the steps' blank cells would sit beside a cut)
            a, b = now_lines(W - gw), now_lines(W - sw)
            if len(a) <= len(b) and not any(ELLIP_CH in seg.text for ln in a for seg in ln):
                sw = gw
        if c > cols and W - sw < 60:
            break
        right = panels.steps_panel(s, cols=c)
        left = panels.now_panel(s, W - sw, brief, shimmer, lv["screen"])
        hl = len(console.render_lines(left, console.options.update_width(W - sw)))
        hr = len(console.render_lines(right, console.options.update_width(sw)))
        if hr - hl <= 2:
            return frames._pair(console, left, right, sw)
    left = panels.now_panel(s, W, brief, shimmer, lv["screen"])
    right = panels.steps_panel(s, compact=True, width=W)
    g = Group(left, right)
    g._h = sum(len(console.render_lines(x, console.options.update_width(W))) for x in (left, right))
    return g


def has_plot(s, ui):
    """The selected-dive block holds a chart (a finished dive's, or its loading / error message
    in the chart's place) rather than text only (a waiting, live or failed dive, a Master guide)."""
    if (ui.sel or "").startswith("ml:"):
        return False
    d = uistate.block_pick(s, ui.sel)
    return d is not None and summary.chart_state(s, d)[0] not in ("none", "missing")




def band_hist_max(s, console, lv, ui):
    """The histograms' most plot rows. On a wide screen (150 columns or more, with or without the SP
    gap board) the band is as tall as its tallest real content: the histograms grow no taller than the throughput's full height (with
    its spare-row fillers and the folded vs-last lines), so the throughput is never padded with
    blank rows; the board fills whatever height the band has. Else HIST_MAX."""
    W = console.width
    if ui.table or ui.swap or not (ui.show_thr and lv["thr"] and lv["hist"]) or W < 150:
        return HIST_MAX
    stack = board_stacked(s, console, W, lv, ui)
    hw, tw = band_split(W, band_board(s, W, lv), stack)   # (no board, or under it: the grid line's column)
    th = _height(console, panels.throughput_panel(s, tw, lv["thr"] == "brief", 8, vs_rows=bool(lv["vslast"] and snapshot.vs_unusual(s))), tw)
    if stack:                                        # the board under it: its rows, a label row, its bottom
        th += gapviews.n_summarised(s) + 1 + 1                # border (its top border is the throughput's bottom: VStack)
    # the histogram panel's rows past its plot (border, title, axis, ticks, notes: 7, more with a wrapped
    # note); below the level's own plot rows too when the column beside it is shorter (down to HIST_FLOOR)
    fixed = _height(console, histograms.hist_panel(s, hw, lv["hist"], ui.sel, ui.hist_log, ui), hw) - lv["hist"]
    return max(HIST_FLOOR, min(HIST_MAX, th - fixed))
HIST_MAX = 30                                        # the histograms' plot rows at most (then the log grows)
HIST_FLOOR = 4                                       # ... and at least, when the band's other column is short


def selected_block(s, W, height, ui):
    """The selected dive's (or Master guide's) block: dive_chart_slot / guide_slot, `height` lines."""
    if ui.sel and ui.sel.startswith("ml:"):
        r = details.guide_slot(s, int(ui.sel[3:]), W, height)
    else:
        r = details.dive_chart_slot(s, uistate.block_pick(s, ui.sel), W, height, ui.chart, ui.ms, ui)
    r._h = height
    return r


def page(s, console, lv, ui, shimmer, watch, refresh_in, bonus=(0, 0, 0, False), xc=None):
    """The blocks of the main page at one compaction level; bonus = (extra chart rows, extra
    histogram rows, extra log lines, footer) from the lines left over. xc: the cross-frame block
    cache (_xblock; the final page of a --watch frame only)."""
    W, H = console.width, console.height
    chart_x, hist_x, log_x, foot_b = bonus
    msg = ui.msg if watch and ui.msg and time.time() - ui.msg_at < spgap.MSG_S else None
    footer = watch and (lv["footer"] or foot_b or bool(msg) or ui.search is not None)
    # the blocks that do not change between two levels are built once per render (_memo)
    hint = watch and not footer
    big = H >= panels.HERO_H                                # a tall screen: the ETA in big digits (header)
    sts = bool(lv["steps"])
    head = _memo(("head", hint, big, sts), lambda w, e: panels.header(s, w, refresh_in, hint=hint, big=big, steps_shown=sts))(W, 0)
    if big and (hist_x or log_x):                    # the hero's extra header rows: from the histograms (then the
        flat = _memo(("head", hint, False, sts), lambda w, e: panels.header(s, w, refresh_in, hint=hint, steps_shown=sts))(W, 0)   # log), never the chart
        extra = sum(getattr(x, "_rows", 1) for x in head) - len(flat)
        take = min(max(0, extra), hist_x)
        hist_x, log_x = hist_x - take, max(0, log_x - (extra - take))
    lit = finder.lit_ids(s, ui)

    def leds(w, e):
        rib = ledstrip.ribbon(s, w - 4, ui.sel, lit, ui.hover, ui.prev) if lv["ribbon"] else None
        cap = ledstrip.led_caption(s, ui)
        if cap is None:                              # the strip's bottom border says what was shed elsewhere: the
            cap = Text()                             # live dive's name (no now panel), the mouse off (no footer)
            if not lv["now"] and s.get("live"):
                d = s["live"]
                cap.append(f" {theme.LIVE_G} {textfmt.short_slug(d.slug)} ", f"bold {theme.RUN_BRIGHT}")
                if d.start:
                    cap.append(f"{textfmt.fmt_dur((s['now'] - d.start).total_seconds())} ", theme.DIM)
            if watch and not footer and not ui.mouse:
                cap.append(" mouse off (u) ", f"bold {theme.WARN}")
            if watch:
                cap.append_text(panels.summaries_note(s))
            cap = cap if cap.plain else None
        return ledstrip.leds_panel(s, w, ui.sel, shimmer, fold=lv["fold"], legend=lv["legend"], strip=ui.strip, marks=ui.marks,
                          lit=lit, rib=rib, caption=cap, prev=ui.prev, meta=big)
    blocks = [_xblock(xc, console, "leds", ui, lambda: _memo(("leds", lv["fold"], lv["legend"], lv["ribbon"], shimmer, lv["now"], footer, big),
                                                             leds)(W, 0))]
    if not watch and s["chain"]["result"] in ("success", "failed"):     # print once / --html: the finish banner on top
        blocks.insert(0, _memo(("finish",), lambda w, e: finish.finish_panel(s, w))(W, 0))
    if lv["now"] and lv["steps"] == "full" and W >= 110:
        blocks.append(_xblock(xc, console, "pair", ui, lambda: _memo(("pair", lv["now"], lv["screen"], shimmer),
                                                                     lambda w, e: now_steps(console, s, w, lv, shimmer))(W, 0), ()))
    else:
        if lv["now"]:
            blocks.append(_xblock(xc, console, "now", ui, lambda: panels.now_panel(s, W, lv["now"] == "brief", shimmer, lv["screen"]), ()))
        if lv["steps"]:
            blocks.append(_xblock(xc, console, "steps", ui, lambda: panels.steps_panel(s, compact=True, width=W), ()))
    if s["dives"] or (ui.sel or "").startswith("ml:"):
        base = lv["chart"]
        ch = base + chart_x                          # one height for every selection: a text block fills it (fill_rows)
        if ui.swap and ch >= 10:                     # i: the histograms in the chart's place (short screens)
            def swapped():
                sw = histograms.hist_panel(s, W, ch - 7, ui.sel, ui.hist_log, ui)
                sw.height = ch
                sw._h = ch
                return sw
            blocks.append(_xblock(xc, console, "bottom:swap", ui, swapped))
        else:
            blocks.append(_xblock(xc, console, "sel", ui, lambda: _memo(("sel", ch), lambda w, e: selected_block(s, w, ch, ui))(W, 0)))
    hist_h = lv["hist"] + hist_x if lv["hist"] and not ui.swap else 0
    if hist_h and not ui.table:                      # no taller than the column beside it (band_hist_max)
        hist_h = min(hist_h, _memo(("hmax", lv["hist"], lv["thr"], lv["vslast"], lv["board"]),
                                   lambda w, e: band_hist_max(s, console, lv, ui))(W, 0))
    if ui.table and s["dives"]:                      # d: the dive table takes the bottom row's place (asked
        n_t = hist_h + 3 if hist_h else 3            # for: 3 rows after the row is shed)
        tw = divetable.table_width(s)
        if ui.show_thr and lv["thr"] and W - tw >= 56:     # the throughput beside it, not blank columns
            th = (lambda w, e: panels.throughput_panel(s, w, lv["thr"] == "brief", e), True)
            right = [th]
            bd_ = band_board(s, W, lv)
            if bd_:                                  # the SP gap board under it takes the rows the table leaves
                th = (lambda w, e: panels.throughput_panel(s, w, lv["thr"] == "brief", 3), False)   # (its spare-row lines too)
                right = [th, (lambda w, e: gapviews.gap_board(s, w, 2 + e, ui.sel, ui.strip), True)]

            def right_h(w, e):                       # the column's own height: the table grows no taller (no blank
                h = _height(console, panels.throughput_panel(s, w, lv["thr"] == "brief", 3 if bd_ else 8), w)   # rows under the board)
                return h + (gapviews.n_summarised(s) + 1 + 2 if bd_ else 0)

            def t_fixed(w, e):                       # the table's rows past its dive rows (border, header)
                return _height(console, divetable.dive_table(s, w, 3, ui.sel, ui.sort, ui.marks, ui.sort_rev), w) - 3
            n_t = max(3, min(n_t, _memo(("tbl_rh", lv["thr"], bd_), right_h)(W - tw, 0)
                             - _memo(("tbl_fx", ui.sort, ui.sort_rev), t_fixed)(tw, 0)))
            tb = (lambda w, e: divetable.dive_table(s, w, n_t + e, ui.sel, ui.sort, ui.marks, ui.sort_rev, ui.hover), True)
            blocks.append(_xblock(xc, console, "bottom:table", ui, lambda: _columns(console, [[tb], right], [tw, W - tw], W)))
        else:
            blocks.append(_xblock(xc, console, "bottom:table", ui,
                                  lambda: divetable.dive_table(s, W, n_t, ui.sel, ui.sort, ui.marks, ui.sort_rev, ui.hover)))
    else:
        P = {}
        if hist_h:
            P["hist"] = (lambda w, e: histograms.hist_panel(s, w, hist_h + e, ui.sel, ui.hist_log, ui), True)
        # the SP gap board: the third column at the band's full height, wide screens only (and only once a
        # dive has a chart summary: an empty board would take the histograms' width for nothing)
        board = band_board(s, W, lv)
        # the vs-last panel only when unusual, and (on one row with the others) only when it gets
        # VS_MIN_W columns with >= 100 left for the histograms and the throughput; else its one line
        # in the throughput panel. Beside the board its lines fold into the throughput (a 'vs last' key)
        # On a wide screen without the board they fold too: a 3-line panel beside the tall histograms
        # was mostly blank rows (the band is as tall as its tallest column)
        unusual = lv["vslast"] and snapshot.vs_unusual(s)
        fold_vs = bool(unusual and (board or W >= 150 and ui.show_thr and lv["thr"]))
        show_vs = unusual and not fold_vs and (W < 150 or W - max(panels.VS_MIN_W, W * 7 // 29) >= 100)
        if ui.show_thr and lv["thr"]:
            P["thr"] = (lambda w, e: panels.throughput_panel(s, w, lv["thr"] == "brief", e, vs_line=not show_vs, vs_rows=fold_vs),
                        True)
        if show_vs:
            P["vs"] = (lambda w, e: panels.vslast_panel(s, w, 6 + e), True)
        P = {k: (_memo((k, lv["thr"], lv["vslast"], hist_h, show_vs, fold_vs), b), f) for k, (b, f) in P.items()}
        for k in ("thr", "vs"):                      # (they read no UI: drawn once a second, not per selection)
            if k in P:
                P[k] = (_xpanel(xc, console, (k, lv["thr"], show_vs, fold_vs), P[k][0]), True)
        stack = board and W >= 150 and "thr" in P and board_stacked(s, console, W, lv, ui)
        if board:                                    # (kept across hovers: rebuilt for a new selection, strip mode
            bsel = getattr(uistate.block_pick(s, ui.sel), "slug", None)     # or summary count only)
            nsum = gapviews.n_summarised(s)
            if stack:                                # under the throughput: its own rows, no fill
                bb = _memo(("board", bsel, ui.strip, nsum, 1), lambda w, e: gapviews.gap_board(s, w, nsum + 1, ui.sel, ui.strip))
            else:
                bb = _memo(("board", bsel, ui.strip, nsum), lambda w, e: gapviews.gap_board(s, w, 2 + e, ui.sel, ui.strip))
            P["board"] = (_xpanel(xc, console, ("board", bsel, ui.strip, nsum, stack), bb), not stack)
        weights = {"hist": 12, "thr": 9, "vs": 7}
        if W >= 150 and "board" in P:                # histograms ~70, the board ~56 (190 columns), the throughput the rest
            spec = [list(P)]
            hw, tw_, bw = band_widths(W)
            weights = {"hist": hw if "thr" in P else W - bw, "thr": tw_ if "hist" in P else W - bw, "board": bw}
            if stack:                                # (the board under the throughput: two columns, on the grid line)
                weights = {"hist": W - bw, "thr": bw} if "hist" in P else {"thr": W}
            if "hist" not in P and "thr" not in P:
                weights["board"] = W
        elif W >= 150:
            spec = [list(P)]
            if "hist" in P and "thr" in P and "vs" not in P:   # the throughput on the grid line's column
                hw, tw_ = band_split(W, False, False)
                weights = {"hist": hw, "thr": tw_}
            if "vs" in P:                            # exact widths: the third column's floor, 12:9 for the rest
                vw = max(panels.VS_MIN_W, W * 7 // 29)
                rest = W - vw
                weights = {"hist": rest * 12 // 21, "thr": rest - rest * 12 // 21, "vs": vw, "board": vw}
                if "hist" not in P:
                    weights["thr"] = rest
                if "thr" not in P:
                    weights["hist"] = rest
        elif W >= 110:
            ks = list(P)
            spec = [ks[:2], ks[2:]]
        else:
            spec = [[k] for k in P]
        if W >= 150 and "hist" in P and "thr" not in P:
            # t (the throughput hidden): a column much shorter than the histograms beside it (the 3-line
            # vs-last panel; a board of a few summaries) would be mostly blank rows: it goes under the
            # histograms instead, full width, at its own height
            short = [k for k in ("vs", "board") if k in P and (k == "vs" or nsum + 4 < hist_h + 6)]
            if short:
                if "board" in short:
                    P["board"] = (_xpanel(xc, console, ("board", bsel, ui.strip, nsum, "under"),
                                          _memo(("board", bsel, ui.strip, nsum, 1),
                                                lambda w, e: gapviews.gap_board(s, w, nsum + 1, ui.sel, ui.strip))), False)
                keep = [k for k in P if k not in short]
                spec = [keep] + [[k] for k in short]
                bw = band_widths(W)[2]
                weights = {"hist": W - bw if "board" in keep else W, "board": bw if "hist" in keep else W, "vs": W}
                if "board" in short:
                    weights["board"] = W
        for j, ks in enumerate(spec):
            if ks:
                cols = [[P[k]] for k in ks if k != "board"]
                if "board" in ks:                    # under the vs-last panel or the throughput, or a column of its own
                    if "vs" in ks:
                        cols[ks.index("vs")].append(P["board"])
                    elif stack:
                        cols[[k for k in ks if k != "board"].index("thr")].append(P["board"])
                    else:
                        cols.append([P["board"]])
                blocks.append(_xblock(xc, console, f"bottom:{j}", ui,
                                      lambda ks=ks, cols=cols: _columns(console, cols, [weights[k] for k in ks if k != "board" or
                                                                                         "vs" not in ks and not stack], W)))
    if ui.log_mode == "off":
        n_log = 0
    elif ui.log_mode == "large":
        n_log = max(uistate.LOG_SMALL, H // 3) + log_x
    else:                                            # (a shed log comes back on rows nothing else can use)
        n_log = lv["log"] + log_x if lv["log"] else log_x if log_x >= uistate.LOG_SMALL else 0
    if n_log:
        blocks.append(_xblock(xc, console, "log", ui, lambda: panels.log_panel(s, n_log, W, ui.log_step), (n_log, ui.log_step)))
    foot = [_xblock(xc, console, "foot", ui, lambda: _memo(("foot", bool(n_log), msg), lambda w, e: panels.footer_row(
        refresh_in, w, log_shown=bool(n_log), msg=msg, table=ui.table, ui=ui, s=s))(W, 0))] if footer else []
    if xc is not None:
        head = [_xblock(xc, console, "head", ui, lambda: Group(*head), (hint, big, sts))]
    return head, blocks, foot


def _fits(console, renderable, H):
    return len(console.render_lines(renderable, console.options.update(height=None))) <= H


def render_focus(s, console, ui, refresh_in, watch, fit, H):
    """The focus view (_render_focus), with the bake's burn-down chart under it when the rows
    are there (it left the main page; it is shed here first)."""
    if ui.burn and s["dives"]:                       # e: the burn-down forced on, its rows taken from the details
        bh = max(9, min(15, H // 5))                 # (the panel: plot rows + 5)
        g = _render_focus(s, console, ui, refresh_in, watch, fit, H - bh) if fit else \
            _render_focus(s, console, ui, refresh_in, watch, fit, H)
        return Group(g, histograms.burndown_panel(s, console.width, bh - 5))
    g = _render_focus(s, console, ui, refresh_in, watch, fit, H)
    if not s["dives"] or isinstance(g, frames.Crop):
        return g
    used = len(console.render_lines(g, console.options.update(height=None)))
    room = H - used - 5 if fit else 8                # 5: the burn-down's border, axis, legend and drift rows
    if room >= 4:
        return Group(g, histograms.burndown_panel(s, console.width, min(10, room)))
    return g


_FOCUS_SHED = {}                 # (snapshot, size, selection, chart, ...) -> the focus view's shed count


def _render_focus(s, console, ui, refresh_in, watch, fit, H):
    """Enter: a finished dive's large chart above its details. The chart has priority: when both
    do not fit, the details shed (focus_panel's order), then shrink to their key rows, then go;
    with no room for even the smallest chart, the details say so ('chart needs >= N rows')."""
    W = console.width
    head = panels.header(s, W, refresh_in, hint=watch)
    d = next((x for x in s["dives"] if x.slug == ui.sel), None)
    st_, why_ = summary.chart_state(s, d) if d is not None else ("none", "")
    # (missing: print-once with no summary, nothing will build it: no empty plot frame, the reason)
    has = st_ not in ("none", "missing")
    min_ch = summary.CHART_MIN[1] + 3

    def lines(*parts):
        return len(console.render_lines(Group(*parts), console.options.update(height=None)))

    def chart(h):
        return [details.chart_panel(s, d, W, h, ui.chart, ui.ms, ui=ui)] if has and h else []
    if not fit:
        return Group(*head, *chart(28), focusview.focus_panel(s, ui.sel, W, ui=ui, note=None if has or st_ != "missing" else
                                                    str(why_).partition("\n")[0]))
    avail = H - lines(*head)
    want = max(min_ch, min(40, avail * 45 // 100)) if has else 0
    # the shed count found for this frame's inputs (a hover redraws with the same): one render, not up to 6
    sk = (s["at"], id(s["dives"]), W, H, ui.sel, ui.chart, ui.ms, ui.gains, watch, has, theme.ASCII, theme.MONO, hitmap._GEN[0])
    if has and avail >= min_ch:
        shed = _FOCUS_SHED.get(sk, 0)
        for _ in range(6):                           # the full details under a 45 % chart
            g = Group(*head, *chart(want), focusview.focus_panel(s, ui.sel, W, shed, ui=ui))
            over = lines(g) - H
            if over <= 0:
                if len(_FOCUS_SHED) > 64:
                    _FOCUS_SHED.clear()
                _FOCUS_SHED[sk] = shed
                return g
            shed += over
        brief = focusview.focus_panel(s, ui.sel, W, brief=True)
        ch = min(40, avail - lines(brief))
        if ch >= min_ch:                             # key rows only; the chart takes the rest
            return Group(*head, *chart(ch), brief)
        return Group(*head, *chart(min(40, avail)))  # the chart alone (its note names the dive)
    note = f"needs >= {min_ch} rows; {max(0, avail)} here" if has else \
        str(why_).partition("\n")[0] if st_ == "missing" else None
    shed = 0
    for _ in range(6):
        g = Group(*head, focusview.focus_panel(s, ui.sel, W, shed, note=note, ui=ui))
        over = lines(g) - H
        if over <= 0:
            return g
        shed += over
    g = Group(*head, focusview.focus_panel(s, ui.sel, W, brief=True, note=note))
    return g if lines(g) <= H else frames.Crop(g, H)


def render(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    """The page (see _render); under --ascii every character on it is ASCII."""
    r = _render(s, console, ui, refresh_in, shimmer, fit)
    return theme.Asciify(r) if theme.ASCII else r


def _render(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    _MEMO.clear()
    try:
        return _render1(s, console, ui, refresh_in, shimmer, fit)
    finally:
        _MEMO.clear()


def _render1(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    details.SCREEN["w"], details.SCREEN["tc"] = console.width, console.color_system == "truecolor"
    if s.get("browse"):
        return browser.render_browse(s, console, ui or uistate.UI(sort="avg"), refresh_in, fit)
    return _render_bake(s, console, ui, refresh_in, shimmer, fit)


def layout_shape(s, console, ui, watch):
    """What a page's layout depends on besides the data (_render_bake's search is kept per shape)."""
    return (console.width, console.height, ui.log_mode, ui.show_thr, ui.table, s["log"], watch, theme.ASCII,
            bool(watch and ui.msg and time.time() - ui.msg_at < spgap.MSG_S),
            ui.search is not None, ui.swap, bool(ui.marks), ui.strip)     # (the LED legend's rows: marks, strip mode)


def _render_bake(s, console, ui=None, refresh_in=None, shimmer=False, fit=None):
    """The page that fits the console: the lowest compaction level whose line count is within
    the height (fit=None: trust the height only for a real terminal or LINES), its spare lines
    given to the footer keys (watch), then the log (large mode) or the histograms and the chart;
    if even the last level is too tall, it is cut from the bottom."""
    theme.MONO = console.color_system is None
    ui = ui or uistate.UI()
    watch = refresh_in is not None
    if watch:                                        # elapsed times tick with the clock, not the 5 s snapshot
        s = dict(s, now=datetime.now())
    if fit is None:
        fit = console.is_terminal or bool(os.environ.get("LINES"))
    H = console.height
    if ui.helping:
        head = panels.header(s, console.width, refresh_in, hint=False)
        for level in range(3):
            g = Group(*head, help.help_panel(ui, s, console.width, level))
            if not fit or _fits(console, g, H):
                return g
        per = 1
        for n in range(min(len(keymap.KEYS), max(1, H - 6)), 0, -1):    # the most keys a page that every page fits
            if all(_fits(console, Group(*head, help.help_panel(ui, s, console.width, 2, page=(f, n))), H)
                   for f in range(0, len(keymap.KEYS), n)):
                per = n
                break
        n_pages = -(-len(keymap.KEYS) // per) + 1
        first = (ui.help_page % n_pages) * per       # the last page: the legend and the mouse
        _LAYOUT["help_paged"] = True
        g = Group(*head, help.help_panel(ui, s, console.width, 2, page=(first, per)))
        return g if _fits(console, g, H) else frames.Crop(g, H)
    if ui.focus and ui.sel:
        return render_focus(s, console, ui, refresh_in, watch, fit, H)

    def n_lines(parts):
        """The page's height: blocks that know theirs (_pair, _columns, the selected block) are
        not rendered again; the rest are."""
        head, blocks, foot = parts
        known = sum(b._h for b in blocks if hasattr(b, "_h"))
        rest = [b for b in blocks if not hasattr(b, "_h")]
        return known + len(console.render_lines(Group(*head, *rest, *foot), console.options.update(height=None)))

    if not fit:
        head, blocks, foot = page(s, console, LEVELS[0], ui, shimmer, watch, refresh_in)
        return Group(*head, *blocks, *foot)
    p = s["parser"]
    shape = layout_shape(s, console, ui, watch)
    key = shape + (ui.sel, s["at"], p.offset if p else None, s["n_done"], len(s["alerts"]))
    shapes = _LAYOUT.get("shapes") or {}             # the last layout of each screen shape seen (a chart dive and a
    prev = _LAYOUT.get("last")                       # text-only one alternate: neither re-runs the search)
    if prev and prev[0] != shape and shape in shapes:
        prev = (shape,) + shapes[shape]
    # --watch, on input, a screen shape not seen yet (the first d of a session: the search for the
    # table's layout is ~6 page renders, 120-170 ms at 190x88): the last layout drawn as an
    # approximation too, never kept; the search runs once input pauses
    unseen = bool(refresh_in is not None and _XC.get("on") and not _XC.get("exact"))
    if key not in _LAYOUT and prev and (prev[0] == shape or unseen):
        # new data or a new selection, same screen: the last layout usually still fills it exactly
        # (one render instead of a search; the search runs again when it does not). Its blocks are
        # rendered into the cross-frame cache, so when it holds the page below is not drawn twice.
        xc0 = _xcache(s, console, ui, refresh_in, shimmer, prev[1], prev[2])
        n0 = n_lines(page(s, console, LEVELS[prev[1]], ui, shimmer, watch, refresh_in, prev[2], xc=xc0))
        if n0 == H and prev[0] == shape:
            _LAYOUT.clear()
            _LAYOUT[key], _LAYOUT["last"], _LAYOUT["shapes"] = prev[1:], prev, shapes
        elif xc0 is not None and not _XC.get("exact"):
            # --watch, on input: this frame keeps the last layout (a few rows short or cut at the
            # bottom: the search costs several page renders); the loop draws the exact one as soon
            # as no input is waiting (_XC["approx"])
            _XC["approx"] = True
            head, blocks, foot = page(s, console, LEVELS[prev[1]], ui, shimmer, watch, refresh_in, prev[2], xc=xc0)
            g = Group(*head, *blocks, *foot)
            return g if n0 <= H else frames.Crop(g, H)
    if key not in _LAYOUT:
        _LAYOUT.clear()
        _LAYOUT["shapes"] = shapes
        # --watch with the mouse on: the footer is the mouse's toolbar (a key toggled by a click must
        # stay under the pointer to be clicked back), so it is measured in, not given from what is
        # left over; only when no level fits with it does it go back to being spare-row only
        need_foot = bool(watch and ui.mouse)
        size = {}

        def fits(i):
            if i not in size:
                size[i] = n_lines(page(s, console, LEVELS[i], ui, False, watch, refresh_in, (0, 0, 0, need_foot)))
            return size[i] <= H

        def search():
            # the levels shrink monotonically: the full page first (a tall screen's usual case, one
            # render), else bisect, then confirm
            lo, hi = (0, 0) if fits(0) else (1, len(LEVELS) - 1)
            while lo < hi:
                mid = (lo + hi) // 2
                if fits(mid):
                    hi = mid
                else:
                    lo = mid + 1
            while lo < len(LEVELS) - 1 and not fits(lo):
                lo += 1
            return lo
        choice = search()
        if need_foot and (not fits(choice) or choice >= FOOT_KEEP_TO):
            # (on a short screen it does not cost the chart rows or the ribbon: kept only when the
            # page without it is no fuller)
            with_foot, need_foot = choice, False
            size.clear()
            choice = search()
            if choice == with_foot and fits(choice) and \
                    n_lines(page(s, console, LEVELS[choice], ui, False, watch, refresh_in, (0, 0, 0, True))) <= H:
                need_foot = True
                size[choice] = n_lines(page(s, console, LEVELS[choice], ui, False, watch, refresh_in, (0, 0, 0, True)))
        lv = LEVELS[choice]
        spare = H - size[choice] if choice in size else H - n_lines(page(s, console, lv, ui, False, watch, refresh_in))
        foot = need_foot or (watch and not lv["footer"] and spare >= 1)
        spare -= foot and not need_foot
        cx = hx = lg = 0
        # the selected block's height is the same for every selection (a chart, a waiting or live dive's
        # text, a Master guide: the page below never jumps, a bar stays under the pointer); the
        # shorter content is filled with the dive's own rows (fill_rows), never blank ones
        can_h = bool(lv["hist"])                    # (with d on: the dive table takes these rows)
        cap = CHART_GROW                             # (a fixed cap: the rows past it go to the histograms, then the log)
        hist_max = band_hist_max(s, console, lv, ui)   # beside the SP gap board: no taller than the throughput
        if ui.log_mode == "large":
            lg = max(0, spare)
        elif spare > 0:
            # rows left over grow the histograms (a third, up to 10) and the selected block (the rest,
            # up to CHART_GROW, whatever is selected: a text block fills them with its own rows), then
            # the histograms up to HIST_MAX rows, then the log. Not to a burn-down: that is in the
            # focus view only (its drift and end repeat the throughput's).
            # The fill below measures what is left.
            hx = max(0, min(10, spare // 3, hist_max - lv["hist"])) if can_h else 0
            cx = min(cap, spare - hx)
        bonus = (cx, hx, lg, foot)
        while (any(bonus[:3]) or bonus[3] and not need_foot) and \
                n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            cx, hx, lg, foot = bonus
            bonus = ((cx, hx, lg - 1, foot) if lg > 0 else (cx, hx - 1, 0, foot) if hx > 0 else
                     (cx - 1, 0, 0, foot) if cx > 0 else (0, 0, 0, need_foot))
        # The fill: a histogram row adds a page row only once the histograms are the bottom row's
        # tallest column, so the guess above can leave rows over. Measure, then hand what is left
        # to the chart (to its cap), the histograms (a step that added nothing doubles the next:
        # they are catching up with a taller neighbour; an overshoot is taken back below), then
        # the log; a few rounds at most.
        step, prev_n = 1, None
        for _ in range(10):
            n = n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus))
            short = H - n
            if short <= 0:
                break
            step = step * 2 if n == prev_n else 1
            prev_n = n
            cx, hx, lg, foot = bonus
            n_log = ui.log_mode == "large" or (ui.log_mode == "small" and lv["log"])
            if cx < cap:
                cx += min(short, cap - cx)
            elif can_h and lv["hist"] + hx < hist_max:
                hx = min(hist_max - lv["hist"], hx + short * step)
            elif n_log:
                lg += short
            elif ui.log_mode == "small" and not lv["log"] and short >= uistate.LOG_SMALL + 2:
                lg += short - 2                      # last: the shed log, on rows nothing else uses (+ its border)
            else:
                break
            bonus = (cx, hx, lg, foot)
        while any(bonus[:2]) and n_lines(page(s, console, lv, ui, False, watch, refresh_in, bonus)) > H:
            cx, hx, lg, foot = bonus                     # an overshoot of the fill: histogram rows back
            bonus = (cx, hx - 1, lg, foot) if hx > 0 else (cx - 1, hx, lg, foot)
        _LAYOUT[key] = (choice, bonus)
        _LAYOUT["last"] = (shape, choice, bonus)
        shapes[shape] = (choice, bonus)
        while len(shapes) > 16:                      # (the current shape and its prewarmed alternates)
            shapes.pop(next(iter(shapes)))
    choice, bonus = _LAYOUT[key]
    xc = _xcache(s, console, ui, refresh_in, shimmer, choice, bonus)   # --watch: blocks the pointer does not touch are reused
    head, blocks, foot = page(s, console, LEVELS[choice], ui, shimmer, watch, refresh_in, bonus, xc=xc)
    g = Group(*head, *blocks, *foot)
    return g if choice < len(LEVELS) - 1 or n_lines((head, blocks, foot)) <= H else frames.Crop(g, H)
