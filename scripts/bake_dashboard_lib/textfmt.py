"""Plain-text formatting: durations, rates, slugs, a padded markdown table. No Rich, no colour."""
from rich.cells import cell_len


def fmt_dur(sec):
    """A duration; a negative one (clock skew, a clock set back) reads "?", not "-6964s"."""
    if sec is None:
        return "-"
    if sec < -1:
        return "?"
    sec = max(0, int(round(sec)))
    if sec < 60:
        return f"{sec}s"
    if sec >= 595:                                   # shown to the minute: rounded, not cut (10m59s is "11m"),
        sec = int(round(sec / 60.0)) * 60            # so printed operands and their difference agree
    m, s_ = divmod(sec, 60)
    if m < 60:
        return f"{m}m{s_:02d}s" if m < 10 else f"{m}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h{m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d{h:02d}h"


def fmt_when(dt, now):
    if dt is None:
        return "--:--"
    return f"{dt:%H:%M}" if dt.date() == now.date() else f"{dt:%a %H:%M}"


def fmt_rate(r):
    if r is None:
        return "-"
    return f"{r / 1000:.0f}k" if r >= 10000 else f"{r:,}"


def fmt_rate_k(r):
    """A rate in one format whatever its size (a range '7.3k-402k', never '7,303-402k'); under 50 /s
    the number itself ('31'), never '0.0k' (which reads as none)."""
    return f"{r}" if r < 50 else f"{r / 1000:.1f}k" if r < 10000 else f"{r / 1000:.0f}k"


def short_slug(slug):
    return slug[:-len("-league")] if slug.endswith("-league") else slug


def fmt_min(m):
    """Minutes as a duration ("2m36s", "1h12m"); '-' for None."""
    return "-" if m is None else fmt_dur(m * 60)


def fmt_big(n):
    for div, suf in ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k")):
        if n >= div:
            return f"{n / div:.2f}{suf}"
    return f"{n:,.0f}"


def x_faster(r):
    """A new/old ratio as "3.2x" faster, or "1.3x slower"."""
    if r is None or r <= 0:
        return "-"
    return f"{1 / r:.1f}x" if r <= 1 else f"{r:.1f}x slower"


def printed_secs(sec):
    """The seconds fmt_dur prints for sec (to the second under 595 s, else to the minute)."""
    sec = max(0, int(round(sec)))
    return sec if sec < 595 else int(round(sec / 60.0)) * 60


def fmt_dur_diff(a, b):
    """a - b (seconds, a >= b) as the difference of the two durations AS fmt_dur prints them, so
    'elapsed 5m19s of ~5m08s' reads '+11s', never '+10s' (each operand is rounded on its own)."""
    d = printed_secs(a) - printed_secs(b)
    if d % 60 == 0 or d < 60:
        return fmt_dur(d)
    return fmt_secs(d) if d < 3600 else f"{d // 3600}h{d % 3600 // 60:02d}m{d % 60:02d}s"


def fmt_secs(sec):
    """A duration to the second under an hour ("21m58s"; fmt_dur rounds 10 min and up to the minute),
    for figures whose printed difference must add up; an hour and over as fmt_dur."""
    sec = int(round(sec))
    return f"{sec // 60}m{sec % 60:02d}s" if 60 <= sec < 3600 else fmt_dur(sec)


QUALIFIERS = {"shadow", "mega", "alolan", "galarian", "hisuian", "paldean"}


QUAL_SHORT = {"shadow": "sh", "mega": "m", "alolan": "al", "galarian": "gal", "hisuian": "hi", "paldean": "pal"}


def cut_at_hyphen(name, width):
    """name in at most `width` cells: whole hyphen-separated words from the left ('zygarde-complete-
    forme' -> 'zygarde-complete'). When only a qualifier ('shadow') or nothing would be left, the
    qualifier is shortened instead ('shadow-ninetales' -> 'sh-ninetales'; a bare 'shadow' would name
    another dive, and a cut 'shadow-ninetale' reads as a typo); only a width too small even for that
    crops the name."""
    if cell_len(name) <= width:
        return name
    parts, out = name.split("-"), ""
    for p in parts:
        nxt = f"{out}-{p}" if out else p
        if cell_len(nxt) > width:
            break
        out = nxt
    if out and out not in QUALIFIERS:
        return out
    if parts[0] in QUAL_SHORT and len(parts) > 1:
        q = QUAL_SHORT[parts[0]]
        rest = cut_at_hyphen("-".join(parts[1:]), width - len(q) - 1)
        if rest and cell_len(rest) <= width - len(q) - 1 and rest.split("-")[0] == parts[1]:
            return f"{q}-{rest}"
    return name[:max(0, width)]


def md_table(head, rows, right=()):
    """A markdown pipe table padded so the columns line up in plain text (the format_md.py
    layout: '| a   | b |', right-aligned columns '---:')."""
    w = [max([len(h), 4 if i in right else 3] + [len(r[i]) for r in rows]) for i, h in enumerate(head)]

    def line(cells):
        return "| " + " | ".join(c.rjust(w[i]) if i in right else c.ljust(w[i]) for i, c in enumerate(cells)) + " |"
    sep = "| " + " | ".join("-" * (w[i] - 1) + ":" if i in right else "-" * w[i] for i in range(len(head))) + " |"
    return [line(head), sep] + [line(r) for r in rows]


def fmt_tick(sec):
    """An axis label in min / sec: 45s, 1m, 1m30, 12m, 1h, 1h30."""
    sec = int(round(sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        m, r = divmod(sec, 60)
        return f"{m}m" if not r else f"{m}m{r:02d}"
    h, r = divmod(sec // 60, 60)
    return f"{h}h" if not r else f"{h}h{r:02d}"


def chunk(text, width, n):
    """text hard-split into at most n lines of `width` characters, the last one ending in an
    ellipsis when text was longer (so a long command line costs a known number of rows)."""
    width = max(8, width)
    parts = [text[i:i + width] for i in range(0, len(text), width)] or [""]
    if len(parts) > n:
        parts = parts[:n]
        parts[-1] = parts[-1][:width - 3] + "..."
    return "\n".join(parts)


def fmt_pct(a, b):
    pct = 100 * a / b if b else 0
    return "<1%" if 0 < pct < 1 else f"{pct:.0f}%"
