"""UI: the immutable state of the live screen, and the selection helpers that read it."""
import dataclasses
import time

from . import textfmt


@dataclasses.dataclass(frozen=True)
class UI:
    sel: str = None                   # a dive slug, or "ml:i" (the i-th Master guide)
    focus: bool = False
    helping: bool = False
    log_mode: str = "small"           # small (3 lines) | large | off: the l key cycles them
    show_thr: bool = True
    chart: int = 1                    # 1 avg score | 2 matchups won: the c key
    ms: int = 0                       # moveset shown in the chart (taken modulo the dive's count): m / M
    table: bool = False               # d: the dive table in the bottom row's place
    hist_log: bool = True             # b: log-spaced histogram bins, else evenly spaced
    sort: str = "bake"                # s: the table order (SORTS; browse: BROWSE_SORTS)
    strip: str = "time"               # v: what the LED strip's brightness encodes (STRIPS)
    marks: frozenset = frozenset()    # x: marked dive slugs (in memory only); w writes them
    col: int = None                   # the LED column Up / Down keep (grid_move); None: the current one
    action: str = None                # o / w: a side effect for do_action ('open' | 'write')
    msg: str = None                   # the footer message of the last action
    msg_at: float = 0.0
    quit: bool = False
    reread: bool = False
    # pass 4: mouse, ribbon, search, popups
    mouse: bool = True                # u: mouse reporting on (clicks, wheel) / off (the terminal selects text)
    hover: tuple = None               # the hit target under the pointer (moves while a button is held)
    hbin: tuple = None                # a clicked histogram bar: (league, bin, nb, member ids, k = the one selected)
    cell: tuple = None                # a clicked chart cell: (slug, moveset, kind, row, col, spread indices)
    zoom: tuple = None                # the chart's x zoom: (slug, moveset, kind, rank lo, rank hi)
    drag: tuple = None                # a drag on the plot: ((slug, moveset, kind), start col, current col)
    flash: tuple = None               # a legend marker flashing: (key, until time.time())
    popup: tuple = None               # the comparison popup: (slug, moveset, spread index, vs index, scroll)
    search: str = None                # "/": the prompt's text while it is open
    search_from: str = None           # the selection before "/" (Esc restores it)
    query: str = None                 # the last accepted search (n / N)
    swap: bool = False                # i: the histograms in the chart's place (short screens)
    burn: bool = False                # e (focus view): the burn-down chart forced on
    log_step: str = None              # a clicked chain step: the log panel shows its lines
    sort_rev: bool = False            # a second click on a table header reverses the order
    help_page: int = 0                # the help overlay's page when it is paginated (space / down: next)
    # pass B
    anim: bool = True                 # a: animation on / off (also --no-anim, BAKE_DASHBOARD_NO_ANIM=1)
    gains: str = None                 # +: the details column lists what the best-avg ("best") / most-won ("most")
                                      #    spread gains and loses against SP rank 1; None: off
    fin_up: bool = False              # the finish banner is over the screen (--watch sets it once; any key: off)
    # encore 2
    prev: str = None                  # Tab's target: the selection before the last jump (STEP_KEYS / the wheel
                                      #    do not count as jumps, so a nudge after a jump keeps it)


LOG_MODES = ("small", "large", "off")
LOG_SMALL = 3


def mark_or_open(ui, key, s):
    """x: toggle the mark on the selected dive (else the one the selected-dive block shows); o / w:
    ask do_action for the side effect (open the page / write the marks)."""
    rep = dataclasses.replace
    if key == "o":
        return rep(ui, action="open")
    if key == "w":
        return rep(ui, action="write")
    if (ui.sel or "").startswith("ml:"):
        return rep(ui, msg="Master guides have no chart summary: nothing to mark", msg_at=time.time())
    d = (next((x for x in s["dives"] if x.slug == ui.sel), None) if s.get("browse") else block_pick(s, ui.sel))
    if d is None:
        return ui
    if d.state != "done" and d.slug not in ui.marks:  # a mark is for its numbers: an unfinished dive has none
        return rep(ui, msg=f"{textfmt.short_slug(d.slug)} is not finished: nothing to mark yet", msg_at=time.time())
    return rep(ui, sel=d.slug, marks=ui.marks ^ {d.slug})


def dive_pick(s, sel):
    """The dive a selection-dependent panel shows: the selected one, else the live one, else the newest finished one."""
    d = next((x for x in s["dives"] if x.slug == sel), None) if sel else None
    return d or s["live"] or next((x for x in reversed(s["dives"]) if x.state in ("done", "failed")), None)


def block_pick(s, sel):
    """The dive the selected-dive block (and the histograms' marker) shows: the selected one, else
    the newest finished one (with its chart: the now panel already shows the live dive), else the
    live one."""
    d = next((x for x in s["dives"] if x.slug == sel), None) if sel else None
    return d or next((x for x in reversed(s["dives"]) if x.state in ("done", "failed")), None) or s["live"]
