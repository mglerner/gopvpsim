"""Terminal input: key and mouse report parsing (SGR / X10), click detection, raw reads."""
import dataclasses
import os
import re
import select
import time


ESC_SEQ = {"[A": "up", "[B": "down", "[C": "right", "[D": "left", "OA": "up", "OB": "down", "OC": "right", "OD": "left"}
CASE_KEYS = "gGmMnN"             # keys whose case is kept (the rest are lower-cased)


# Modes: 1000 (press / release, and the wheel as buttons 64 / 65), 1002 (motion while a button is
# held: drags) and 1006 (SGR encoding: ESC [ < Cb ; Cx ; Cy M|m, decimal, no 223-column cap, and a
# release that keeps its button). 1003 (motion with no button: hover) is asked for too; Terminal.app
# is believed NOT to report it (unverified here: no terminal in the sandbox), so hover is an extra
# that degrades to nothing: a drag still moves the hover (and the chart crosshair). 1006 is sent
# before 1000; should an X10 report (ESC [ M + three raw bytes) still come (1006 not honoured, a mode
# left over), parse_keys decodes it (x10_event) instead of reading its bytes as keys ("q" = quit).
# The disable string turns off every mode either encoding could have left on, in reverse order.
MOUSE_ON = "\x1b[?1006h\x1b[?1000h\x1b[?1002h\x1b[?1003h"     # 1006 first: no report in the X10 form
MOUSE_OFF = "\x1b[?1006l\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?1015l"
SGR_RE = re.compile(r"\[<(\d+);(\d+);(\d+)([Mm])$")
DOUBLE_S = 0.4                   # two clicks on the same target within this many s: a double-click
WHEEL_MAX = 3                    # a wheel burst in one read moves at most this many dives


@dataclasses.dataclass(frozen=True)
class MouseEv:
    """One mouse event, 0-based cell coordinates. kind: press | release | drag | move | wheel |
    click | double; btn: 0 left, 1 middle, 2 right (wheel: the signed step, -1 up / +1 down, summed
    over a burst); mods: the Shift 4 / Meta 8 / Ctrl 16 bits (unreliable in Terminal.app)."""
    kind: str
    x: int
    y: int
    btn: int = 0
    mods: int = 0
    tgt: tuple = None                # a double-click: its first click's hit target (Clicker), used instead of the cell's


def sgr_event(params, final):
    """The MouseEv of one SGR report ('<Cb;Cx;Cy' and 'M' / 'm'), or None if it is not one."""
    m = SGR_RE.match("[" + params + final)
    if not m:
        return None
    cb, x, y = int(m[1]), int(m[2]) - 1, int(m[3]) - 1
    mods = cb & 28
    if cb & 64:                                      # wheel: 64 up / 66 left: back, 65 down / 67 right: on (no release)
        return MouseEv("wheel", x, y, -1 if cb & 3 in (0, 2) else 1, mods)
    btn = cb & 3
    if cb & 32:                                      # motion: with a button held (1002) a drag, else (1003) a move
        return MouseEv("move" if btn == 3 else "drag", x, y, btn, mods)
    return MouseEv("release" if final == "m" else "press", x, y, btn, mods)


def x10_event(raw):
    """The MouseEv of a normal (X10-encoded) report's three bytes Cb Cx Cy (each value + 32; read
    with errors='surrogateescape', so a byte >= 128 arrives as U+DC80..U+DCFF), or None."""
    v = [ord(c) - 0xDC00 if 0xDC80 <= ord(c) <= 0xDCFF else ord(c) for c in raw]
    if len(v) != 3 or any(not 32 <= b <= 255 for b in v):
        return None
    cb, x, y = v[0] - 32, v[1] - 32, v[2] - 32
    if x < 1 or y < 1:
        return None
    rel = cb & 3 == 3 and not cb & 96                # X10: a release is button 3 (which button is not said)
    return sgr_event(f"<{cb};{x};{y}", "m" if rel else "M")


def coalesce(events):
    """One read's events with the floods folded: a run of moves (or of drags) keeps its last one,
    a run of wheel steps becomes one net step (summed, THEN clamped to WHEEL_MAX each way, so 40 up
    and 40 down is no step; a burst netting 0 is dropped); keys and presses / releases stay as they
    are, in order."""
    out = []
    for e in events:
        p = out[-1] if out else None
        if isinstance(e, MouseEv) and isinstance(p, MouseEv):
            if e.kind in ("move", "drag") and p.kind == e.kind:
                out[-1] = e
                continue
            if e.kind == "wheel" and p.kind == "wheel":
                out[-1] = dataclasses.replace(e, btn=p.btn + e.btn)
                continue
        out.append(e)
    return [dataclasses.replace(e, btn=max(-WHEEL_MAX, min(WHEEL_MAX, e.btn))) if isinstance(e, MouseEv) and e.kind == "wheel" else e
            for e in out if not (isinstance(e, MouseEv) and e.kind == "wheel" and e.btn == 0)]


class Clicker:
    """Turns press / release pairs into clicks: a release on the press's cell (or a press with no
    release seen) is a click; a second click within DOUBLE_S s on the same target (hit_at's
    meta, else the same cell) OR on the same cell (+-1 column) is a double-click, and it carries
    the FIRST click's target (MouseEv.tgt): the first click can move what is under the pointer
    (the ribbon re-centres on the new selection, the dive table moves when the selected block
    changes height), and a double-click means the thing first clicked. A press then a release
    elsewhere is a drag's end (kind 'release' passes through). clock: injectable (tests)."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.down, self.last = clock, None, None

    def feed(self, ev, target=None):
        """The events one raw event turns into (a list): the press itself, then on its release
        'click' or 'double'; everything else as it came."""
        if not isinstance(ev, MouseEv):
            return [ev]
        if ev.kind == "press":
            self.down = (ev, target)
            return [ev]
        if ev.kind == "release":
            down, self.down = self.down, None
            if down is None or abs(down[0].x - ev.x) > 1 or down[0].y != ev.y:
                return [ev]
            t = self.clock()
            key = target if target is not None else (ev.x, ev.y)
            p = down[0]
            if self.last and t - self.last[0] <= DOUBLE_S and \
                    (self.last[1] == key or (abs(self.last[2] - p.x) <= 1 and self.last[3] == p.y)):
                first = self.last[1]
                self.last = None
                tg = first if isinstance(first, tuple) and first and isinstance(first[0], str) and first[0] != "plot" else None
                return [ev, dataclasses.replace(p, kind="double", tgt=tg)]
            self.last = (t, key, p.x, p.y)
            return [ev, dataclasses.replace(p, kind="click")]
        return [ev]


def parse_keys(data):
    """(key events, unfinished tail) of one read's text: arrows (ESC [ A..D, ESC O A..D) become
    'up' / 'down' / 'right' / 'left', an SGR mouse report (ESC [ < b ; x ; y M|m) a MouseEv, other
    escape sequences are dropped, an ESC followed by anything else is a lone ESC; case is kept for
    CASE_KEYS (g G, m M, n N), the rest lower-cased. A trailing ESC, or a sequence cut short, is
    returned as the tail (the rest may still come)."""
    out, i = [], 0
    while i < len(data):
        ch = data[i]
        if ch != "\x1b":
            out.append(ch if ch in CASE_KEYS else ch.lower())
            i += 1
            continue
        if i + 1 >= len(data):
            return out, data[i:]
        if data[i + 1] == "O":
            if i + 2 >= len(data):
                return out, data[i:]
            out.append(ESC_SEQ.get("O" + data[i + 2], ""))
            i += 3
        elif data[i + 1] == "[":
            j = i + 2
            while j < len(data) and not "@" <= data[j] <= "~" and data[j] != "\x1b":   # CSI parameters up to the final byte
                j += 1
            if j >= len(data):
                return out, data[i:]
            if data[j] == "\x1b":                     # a sequence cut short by a new one: dropped, never read as keys
                i = j
                continue
            if j == i + 2 and data[j] == "M":           # a normal / X10 mouse report: ESC [ M + three raw bytes
                if i + 6 > len(data):                # (mode 1006 not honoured, or a report from before it took):
                    return out, data[i:]             # decoded, its bytes never read as keys ("q" = quit)
                out.append(x10_event(data[i + 3:i + 6]) or "")
                i += 6
                continue
            if data[i + 2:i + 3] == "<":
                out.append(sgr_event(data[i + 2:j], data[j]) or "")
            else:
                out.append(ESC_SEQ.get("[" + data[i + 2:j + 1], ""))
            i = j + 1
        else:
            out.append("\x1b")
            i += 1
    return [k for k in out if k], ""


_TAIL = ["", 0.0]                # an escape sequence cut short by a read that timed out (kept for the next read),
                                 # and when a lone ESC was last read by timing out


def read_keys(fd, wait=0.015):
    """Every key event waiting on fd, as a list (a held arrow key coalesces several sequences into
    one read: all of them count). A trailing ESC waits `wait` s for the rest of a sequence (Terminal.app
    writes a sequence whole, so this is short: Esc is the common dismiss); if nothing comes it is a
    lone ESC. A longer sequence still cut short is kept (_TAIL) and finished by the next read, never
    read as keys (an 'M' of a mouse report would be 'previous moveset')."""
    data = os.read(fd, 4096).decode(errors="surrogateescape")   # (an X10 report's bytes >= 128 survive)
    if _TAIL[1] and time.monotonic() - _TAIL[1] < 0.3 and data[:1] in ("[", "O") and len(data) > 1:
        data = "\x1b" + data                         # the rest of a sequence whose ESC was read as Esc: not keys
    keys, rest = parse_keys(_TAIL[0] + data)
    _TAIL[0], _TAIL[1] = "", 0.0
    while rest or select.select([fd], [], [], 0)[0]:          # a flood (wheel, drag): all of it now
        if rest and not select.select([fd], [], [], wait)[0]:
            if rest == "\x1b":
                _TAIL[1] = time.monotonic()
                return keys + ["\x1b"]
            _TAIL[0] = rest
            return keys
        more = os.read(fd, 4096).decode(errors="surrogateescape")
        if not more:
            break
        k2, rest = parse_keys(rest + more)
        keys += k2
    return keys


def _write_seq(out, seq):
    """A terminal control sequence straight to the terminal (Rich's Live wraps sys.stdout in a proxy
    that would print it as text); never raises."""
    if out is None:
        return
    try:
        out.write(seq)
        out.flush()
    except Exception:
        pass


ALT_ON = "\x1b[?1049h\x1b[?25l"   # the alternate screen, the cursor hidden (as Rich's Live(screen=True) leaves it)
ALT_OFF = "\x1b[?25h\x1b[?1049l"  # back: the cursor shown, the shell's screen


IDLE_S = 1.0                     # the idle frame interval: the clock, the live LED's breathing
IDLE_WORK_S = 0.04               # an event frame's deferred work (exact layout, a sprite) runs once input pauses this long
