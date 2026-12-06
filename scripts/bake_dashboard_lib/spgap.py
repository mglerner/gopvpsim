"""The stat-product gap of a dive: how far the best spreads are from SP rank 1 (numbers only)."""
import math

from rich.text import Text

from . import theme, hitmap, summary


# The stat-product (SP) gap of a finished dive, from its cached chart summary, PRIMARY moveset only
# (index 0, the page's first; the chart's m / M do not change it): avg gap = the best average battle
# score minus SP rank 1's average (chart 1's definition: opp_iv_modes[0], all 9 shield scenarios x
# every opponent, L50); wins gap = the most matchups won minus SP rank 1's (chart 2's: 'pvpoke'
# opponent IVs, score > 500). Both >= 0 by construction. A dive whose summary is not built shows a
# dash, never 0. SP top-100 overlap (top_hit): of the TOP_N spreads at SP rank <= TOP_N, how many
# average at or above the TOP_N-th best average (tie-inclusive: deterministic); TOP_N means SP's top
# holds every one of the best averages, 0 that none of them is there. A moveset with fewer than
# 2 x TOP_N spreads has none (top_n None: a dash, never 0). Where the avg gap measures one outlier,
# this measures the top of the cloud (a +0.0 dive can still hold few of the best averages). SP fit
# (sp_fit) measures the whole cloud: Spearman's rank correlation of SP order with average score.
_GAPS = {}                       # (summary path, its mtime_ns, blob key) -> gap dict or None
NO_GAP = "-"                     # no value (no summary yet, too few spreads): never 0
SORTS = ("bake", "time", "avg", "wins", "rank")
SORT_NAMES = {"bake": "bake order", "time": "duration", "avg": "avg gap", "wins": "wins gap", "name": "species",
              "miss": "SP top-100 misses", "fit": "SP fit (lowest first)", "rank": "best spread's SP rank"}
BROWSE_SORTS = ("avg", "wins", "rank", "fit", "name")
STRIPS = ("time", "avg", "wins", "rank", "miss", "fit")
STRIP_NAMES = {"time": "duration", "avg": "avg gap", "wins": "wins gap", "miss": "SP top-100 misses", "fit": "SP fit",
               "rank": "best spread's SP rank"}
RANK_NOISE = 1.0                 # pts: a best spread deep in SP order with an avg gap under this is noise, not a find
                                 # (the 'rank' order puts it after the rest, drawn faint; never hidden)
TOP_N = 100                      # the SP top-100 overlap's N
FIT_MIN_N = 200                  # SP fit: a moveset with fewer spreads shows the dot
ALT_MIN = {"avg": 1.0, "wins": 3}  # a later moveset whose gap beats the primary's by this much gets a star
MSG_S = 10                       # s a footer message (o / w) stays up


def sp_gap(sm, mi=0):
    """The SP gap of moveset mi of a summary (see the section comment): {moveset, n, avg_gap,
    wins_gap, rows: {sp1 | best | most: (IVs, SP rank, avg, won)}, mode, n_cells, species, shadow,
    league}. The best-avg row is tie-safe (tie_safe: the best SP rank among the tied spreads)."""
    summary.tie_safe(sm)
    a, ms = sm["arrays"], sm["movesets"][mi]
    avg, wins, rank = a[f"avg{mi}"], a[f"wins{mi}"], a[f"rank{mi}"]
    rows = {k: (ms["labels"].get(str(ms[k]), "?"), int(rank[ms[k]]), float(avg[ms[k]]), int(wins[ms[k]]))
            for k in ("sp1", "best", "most")}
    tied = {"sp1": ms.get("sp1_tied", 0), "best": ms.get("best_tied", 0), "most": ms.get("most_tied", 0)}
    return {"moveset": ms.get("pretty") or ms.get("label", ""), "n": ms["n"], "rows": rows, "tied": tied,
            **dict(zip(("avg_gap", "wins_gap"), _gaps_of(rows))),
            "mode": ms.get("mode_avg"), "mode_wins": ms.get("mode_wins"), "n_cells": sm["n_scen"] * sm["n_opp"],
            "n_opp": sm["n_opp"], "n_scen": sm["n_scen"], "species": sm.get("species"),
            "shadow": sm.get("shadow"), "league": sm.get("league"), "n_movesets": len(sm["movesets"]),
            **dict(zip(("n_beat_avg", "n_beat_wins", "n_spreads"), beat_counts(sm, mi))),
            **dict(zip(("top_hit", "top_n"), top_overlap(sm, mi))), "fit": sp_fit(sm, mi)}


def _gaps_of(rows):
    """(avg gap, wins gap) from sp_gap's rows. The avg gap is that of the PRINTED operands (avg to
    .1f): "best 501.7, SP#1 496.9" then reads +4.8, never the +4.7 of the unrounded difference
    (501.74 - 496.86 = 4.88 -> 4.9 is wrong too)."""
    return (round(float(f"{rows['best'][2]:.1f}") - float(f"{rows['sp1'][2]:.1f}"), 1), rows["most"][3] - rows["sp1"][3])


def ms_gaps(sm, mi):
    """(avg gap, wins gap) of moveset mi, as sp_gap computes them, without its other figures (the
    identity card's strip and the starred moveset need only these, for every moveset)."""
    a, ms = sm["arrays"], sm["movesets"][mi]
    avg, wins = a[f"avg{mi}"], a[f"wins{mi}"]
    return _gaps_of({k: (None, None, float(avg[ms[k]]), int(wins[ms[k]])) for k in ("sp1", "best", "most")})


def sp_fit(sm, mi):
    """SP fit of moveset mi: Spearman's rank correlation between stat-product order (the summary's SP
    rank, 1 = best; SP ties broken by IV sum as the rank is) and average battle score (tied averages
    share their mean rank), over every spread. 1.0: SP order is the score order; near 0: SP says
    little about the score. None with fewer than FIT_MIN_N spreads. ~0.2 ms (numpy), cached with
    the gap."""
    import numpy as np
    a = sm["arrays"]
    avg, rank = np.asarray(a[f"avg{mi}"], dtype=np.float64), np.asarray(a[f"rank{mi}"], dtype=np.float64)
    n = len(avg)
    if n < FIT_MIN_N:
        return None
    _, inv, cnt = np.unique(avg, return_inverse=True, return_counts=True)
    ra = (np.cumsum(cnt) - (cnt - 1) / 2.0)[inv]            # ascending average ranks of the scores
    rs = n + 1 - rank                                       # SP rank 1 -> n (higher = better, as ra)
    ra, rs = ra - ra.mean(), rs - rs.mean()
    den = math.sqrt(float((ra * ra).sum() * (rs * rs).sum()))
    return None if den == 0 else float((ra * rs).sum() / den)


def top_overlap(sm, mi, n=None):
    """(hit, n) of moveset mi: of the spreads at SP rank <= n, how many average at or above the n-th
    best average (tie-inclusive); (None, None) with fewer than 2n spreads."""
    import numpy as np
    n = n or TOP_N
    a = sm["arrays"]
    avg, rank = np.asarray(a[f"avg{mi}"]), np.asarray(a[f"rank{mi}"])
    if len(avg) < 2 * n:
        return None, None
    thr = np.partition(avg, len(avg) - n)[len(avg) - n]          # the n-th best average
    return int((avg[rank <= n] >= thr).sum()), n


def gap_val(g, kind):
    """The number a gap kind sorts and shades by: 'avg' / 'wins' gap, 'miss' = TOP_N - top_hit (the
    best averages outside SP's top), 'rank' = the best-avg spread's SP rank; None when unknown."""
    if g is None:
        return None
    if kind == "miss":
        return None if g.get("top_n") is None else g["top_n"] - g["top_hit"]
    if kind == "fit":                                # 1 - fit: larger = SP explains less (sorts, shades first)
        return None if g.get("fit") is None else 1.0 - g["fit"]
    if kind == "rank":                               # the best-avg spread's SP rank (tie-safe: sp_gap's rows)
        return best_row(g)[1]
    return g["avg_gap" if kind == "avg" else "wins_gap"]


def beat_counts(sm, mi):
    """(spreads with a higher average than SP rank 1, with more matchups won, spreads) of moveset mi:
    exact counts on the summary's arrays, strict > (ties with SP rank 1 do not count)."""
    a, k = sm["arrays"], sm["movesets"][mi]["sp1"]
    avg, wins = a[f"avg{mi}"], a[f"wins{mi}"]
    return int((avg > avg[k]).sum()), int((wins > wins[k]).sum()), int(len(avg))


def gap_for_blob(blob):
    """sp_gap of a blob's summary (primary moveset), or None while there is none (or it is an
    error summary). Cached on the summary's and the blob's stat, so a table of 150 dives costs two
    stats a dive per frame, not 150 npz reads."""
    if blob is None:
        return None
    p = summary.summary_path(blob)
    st0 = summary._fstat(p)
    if st0 is None:
        return None
    key = (str(p), st0.st_mtime_ns, summary._blob_key(blob))
    if key not in _GAPS:
        sm = summary.load_summary(blob)
        try:
            g = sp_gap(sm) if sm and not sm.get("error") and sm.get("movesets") else None
            if g is not None:
                g["alt"] = alt_sets(sm)
        except (KeyError, IndexError, ValueError):
            g = None
        if len(_GAPS) > 4000:
            _GAPS.clear()
        _GAPS[key] = g
    return _GAPS[key]


def alt_sets(sm):
    """{kind: (moveset index, its gap) or None} for 'avg' / 'wins': the later moveset with the largest
    gap when it beats the primary's by ALT_MIN[kind] or more (the overview is primary-only; this is
    what puts a star beside a dive whose biggest gap hides on another moveset)."""
    out = {}
    pairs = []                                       # (not moveset_gaps: its cache would pin ~150 summaries in memory)
    for i in range(len(sm["movesets"])):
        try:
            pairs.append(ms_gaps(sm, i))
        except (KeyError, IndexError, ValueError):
            pairs.append((None, None))
    for k, kind in enumerate(("avg", "wins")):
        gs = [p[k] for p in pairs]
        rest = [(v, i) for i, v in enumerate(gs) if i and v is not None]
        out[kind] = None
        if rest and gs[0] is not None:
            v, i = max(rest, key=lambda x: (x[0], -x[1]))
            if v - gs[0] >= ALT_MIN[kind] - 1e-9:
                out[kind] = (i, v)
    return out


def alt_of(g, kind):
    """(moveset index, gap) of g's starred later moveset for `kind` (the board's miss / fit / rank
    orders use the avg one), or None."""
    return ((g or {}).get("alt") or {}).get("avg" if kind in ("miss", "fit", "rank") else kind)


def best_row(g):
    """g's best-avg row (IVs, SP rank, avg, won), or (None,) x 4 for a gap dict without rows."""
    return ((g or {}).get("rows") or {}).get("best") or (None, None, None, None)


def rank_noisy(g):
    """True when g's best spread beats SP rank 1 by under RANK_NOISE pts: its SP rank is not a find."""
    return g is not None and g["avg_gap"] < RANK_NOISE


def alt_mark(g, kind, slug, ctx):
    """The star after a gap figure: ACC_BRIGHT, its own hit target ('alt', slug, moveset index, ctx):
    a click selects the dive showing that moveset. '' when no later moveset gaps more."""
    a = alt_of(g, kind)
    if a is None:
        return Text("")
    return Text("*", hitmap.hot("bold" if theme.MONO else f"bold {theme.ACC_BRIGHT}", "alt", slug, a[0], ctx))


def fmt_alt(g, kind="avg"):
    """'m4 +3.8' (the starred moveset and its gap) or ''."""
    a = alt_of(g, kind)
    if a is None:
        return ""
    return f"m{a[0] + 1} +{a[1]:.1f}" if kind in ("avg", "miss", "fit", "rank") else f"m{a[0] + 1} +{a[1]}"


def gap_cached(s, d):
    """dive_gap from memory only (_GAPS), or None: never reads a summary (the hover caption)."""
    if d is None or d.state != "done" or (b := summary.dive_blob(s, d)) is None:
        return None
    p = summary.summary_path(b)
    st0 = summary._fstat(p)
    return None if st0 is None else _GAPS.get((str(p), st0.st_mtime_ns, summary._blob_key(b)))


def dive_gap(s, d):
    """The SP gap of a finished dive, or None (not finished, no blob, no summary yet)."""
    if d is None or d.state != "done":
        return None
    m = _bmemo(s)
    if m is None:
        return gap_for_blob(summary.dive_blob(s, d))
    if d.slug not in m["gap"]:
        m["gap"][d.slug] = gap_for_blob(summary.dive_blob(s, d))
    return m["gap"][d.slug]


def fmt_gap(g, kind):
    """'+1.0' (avg gap, battle-score points) / '+2' (wins gap, matchups); NO_GAP ('-') when unknown."""
    if g is None:
        return NO_GAP
    if kind == "miss":
        v = gap_val(g, kind)
        return NO_GAP if v is None else f"{v}"
    if kind == "fit":
        return NO_GAP if g.get("fit") is None else f"{g['fit']:.2f}"
    if kind == "rank":
        return NO_GAP if best_row(g)[1] is None else f"{best_row(g)[1]}"
    return f"+{g['avg_gap']:.1f}" if kind == "avg" else f"+{g['wins_gap']}"


def gap_shade(s, mode):
    """({slug: 0..1}, top): the LED brightness for strip mode 'avg' / 'wins' / ...: each finished
    dive's gap over the bake's largest (linear, 0 = no gap; 'rank': log(SP rank) over log(the
    deepest), so SP rank 1 is 0); dives without a summary are left out."""
    vals = {}
    for d in s["dives"]:
        v = gap_val(dive_gap(s, d), mode)
        if v is not None:
            vals[d.slug] = max(0.0, v)
    top = max(vals.values(), default=0.0)
    if mode == "rank":
        lt = math.log(top) if top > 1 else 0.0
        return {k: (math.log(max(1.0, v)) / lt if lt > 0 else 0.0) for k, v in vals.items()}, top
    return {k: (v / top if top > 0 else 0.0) for k, v in vals.items()}, top


# --watch, browse: each row's flag and gap, once per (snapshot, tick). The sort, the table, the header
# and the key handler each read all ~150 of them, and page_path resolves and stats a path per row:
# without this a j / k frame spent ~25 ms of its ~80 there (190x88, load ~20). Only while _STAT is
# on (inside a --watch frame or tick_sorted), so a one-shot render or a test reads afresh.
_BMEMO = {"k": None, "flag": {}, "gap": {}}


def _bmemo(s):
    if not summary._STAT["on"] or not s.get("browse"):
        return None
    k = (id(s["dives"]), s.get("at"), summary._STAT["gen"])
    if _BMEMO["k"] != k:
        _BMEMO.update(k=k, flag={}, gap={})
    return _BMEMO
