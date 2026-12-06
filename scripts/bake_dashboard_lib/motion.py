"""Animation state: running effects (fx), easing, the LED and chart draw-in styles."""
import time

from rich.cells import cell_len
from rich.style import Style

from . import theme


# Every effect is short, starts from an event the live loop saw (a selection change, a click, a dive
# finishing, the chain ending) and is a pure function of its progress 0..1 on ANIM["clock"] (tests
# inject it), so a slow frame drops frames instead of queueing them. While one runs the loop draws at
# most FX_FPS frames a second, else it ticks at 1 Hz. Nothing animates outside --watch, under
# --ascii / no colour, with --no-anim or BAKE_DASHBOARD_NO_ANIM=1, or after the a key.
ANIM = {"on": True, "watch": False, "clock": time.monotonic}
_FX = {}                                             # name -> (start, duration, data)
FX_FPS = 15                                          # frames a second at most while an effect runs (watch() also spaces
                                                     # them >= 2.5x the last frame's cost: the loop stays mostly idle)
FX_DUR = {"draw": 0.30, "ripple": 0.70, "click": 0.25, "glide": 0.25, "finish": 1.40}
FAST_S = 0.35                                        # selection changes closer than this (a held arrow): no draw-in, no glide
GLIDE_MIN = 8                                        # a jump of at least this many LEDs glides


def anim_on():
    return ANIM["on"] and ANIM["watch"] and not theme.ASCII and not theme.MONO


def fx_start(name, data=None, now=None, dur=None):
    if anim_on():
        _FX[name] = (ANIM["clock"]() if now is None else now, dur or FX_DUR[name], data)


def fx(name, now=None):
    """(progress 0..1, data) of a running effect, else None (over, or animation off)."""
    e = _FX.get(name)
    if e is None or not anim_on():
        return None
    t = (ANIM["clock"]() if now is None else now) - e[0]
    return (t / e[1], e[2]) if 0 <= t < e[1] else None


def fx_active(now=None):
    """Any effect still running (finished ones are dropped)."""
    now = ANIM["clock"]() if now is None else now
    for k in [k for k, (t0, dur, _) in _FX.items() if now - t0 >= dur]:
        del _FX[k]
    return bool(_FX) and anim_on()


def ease_out(p):
    return 1 - (1 - max(0.0, min(1.0, p))) ** 3


def _hexof(color, default=theme.INK):
    c = getattr(color, "triplet", None)
    return c.hex if c is not None else default


def led_fx(x, i, st, order, lg):
    """An LED cell's style under the running effects: a finished dive's cell fades in and a ripple
    runs out along the strip from it; a long selection jump leaves a glide trail; the finish sweep
    runs across the whole strip in each league's colour. i: the cell's place in `order`."""
    r = fx("ripple")
    if r is not None and r[1] in order:
        p, k = r[0], order[r[1]]
        if x == r[1]:
            st = st + Style(color=theme.mix(theme.BG, _hexof(st.color), 0.25 + 0.75 * ease_out(p)))
        else:
            front = ease_out(p) * 14
            if abs(abs(i - k) - front) < 1.2:
                st = st + Style(bgcolor=theme.mix(theme.BG, theme.LEAGUE_LED.get(lg, (theme.ACCENT, theme.ACC_BRIGHT))[1], 0.55 * (1 - p)))
    g = fx("glide")
    if g is not None and g[1][0] in order and g[1][1] in order and x != g[1][1]:
        a, b = order[g[1][0]], order[g[1][1]]
        if i == round(a + (b - a) * ease_out(g[0])):
            st = st + Style(bgcolor=theme.mix(theme.BG, theme.ACC_BRIGHT, 0.6 * (1 - g[0])))
    f = fx("finish")
    if f is not None:
        front = f[0] * (len(order) + 8)
        if 0 <= front - i < 8:
            k = 1 - (front - i) / 8
            st = st + Style(bgcolor=theme.mix(theme.BG, theme.LEAGUE_HUE.get(lg, theme.ACCENT), 0.85 * k))
    return st


def reveal(rows, p, lead=5):
    """Plot rows drawn in from the left (the chart's draw-in): each row cut at `lead` + p of the rest,
    padded back to its width."""
    out = []
    for r in rows:
        n = cell_len(r.plain)
        k = lead + int(max(0.0, min(1.0, p)) * max(0, n - lead))
        if k >= n:
            out.append(r)
            continue
        c = r[:k]
        c.append(" " * (n - k))
        out.append(c)
    return out
