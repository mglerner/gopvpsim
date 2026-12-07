"""Reference meta analysis over decoded .pgdx export files (never over blobs).

Input: CORE files decoded by ``meta_export.read_core``. For every (focal file,
meta opponent, scenario, mode) cell it reports win / tie counts, the
reference spreads' scores, and -- for contested cells -- the best
single-stat threshold for pre-shadow attack, defense and HP, plus the
charge-move-priority (CMP) label. CMP = charge-move priority: when both
sides throw a charged move on the same turn, the higher pre-shadow attack
goes first. ``compile_meta_report`` returns plain JSON-serializable data;
rendering is someone else's job.

Pinned rules (a JavaScript port must reproduce them exactly):

* A spread WINS a cell when its score is > 500 (a tie at 500 is not a win).
* Contested cell: ``50 * wins >= n`` and ``50 * wins <= 49 * n`` (2% .. 98%
  of the n spreads win), integer arithmetic.
* ``best_split``: see its docstring for the candidate rules and tie-breaks.
* CMP label: the attack rule is ``atk >= t`` and ``t`` is EXACTLY (float64
  equality, no rounding) the smallest focal pre-shadow attack strictly
  above the opponent's pre-shadow attack under the mode's opponent-IV
  setting.
* Robust threshold: in both opponent-IV settings (same focal-bait flag) the
  cell is contested, the rule has the same direction, and
  ``100 * correct >= 97 * n``.
* Display: accuracies are carried as integer ``correct`` and ``n``;
  ``display_pct`` rounds half UP in integer arithmetic (numpy's round is
  half-even and JavaScript's Math.round is half-up toward +inf, so neither
  float rounding is used). Thresholds display via ``display_fixed``: the
  exact binary value, half up (what JavaScript's ``toFixed`` does for
  positive numbers).
"""
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
from meta_export import compatibility_problems  # noqa: E402

REPORT_FORMAT, REPORT_VERSION = 'pgdx-meta-report', 1
STATS = ('atk', 'def', 'hp')                  # pre-shadow attack, effective defense, HP
STAT_COLUMN = {'atk': 'raw_atk', 'def': 'def', 'hp': 'hp'}
ROBUST_MIN_PCT = 97


def best_split(x, wins):
    """Best one-threshold rule on stat ``x`` predicting ``wins`` (bool).

    Candidates: ``x >= v`` (direction +1) and ``x <= v`` (direction -1) for
    every distinct value v of x. Returns ``(correct, threshold, direction)``
    with ``correct`` the integer number of spreads the rule classifies right.

    Tie-breaking (deterministic): the largest ``correct`` wins; among equal
    counts direction +1 beats -1; within a direction the smallest threshold
    wins. (This is vegas.py's argmax-first order.)
    """
    x = np.asarray(x, np.float64)
    w = np.asarray(wins, bool)
    n = len(x)
    o = np.argsort(x, kind='stable')
    xs, ws = x[o], w[o].astype(np.int64)
    cw = np.concatenate([[0], np.cumsum(ws)])
    tot = int(cw[-1])
    starts = np.flatnonzero(np.r_[True, xs[1:] != xs[:-1]])
    ge = (starts - cw[starts]) + (tot - cw[starts])
    i = int(np.argmax(ge))
    best = (int(ge[i]), float(xs[starts[i]]), 1)
    ends = np.r_[starts[1:], n]
    le = cw[ends] + ((n - ends) - (tot - cw[ends]))
    j = int(np.argmax(le))
    if le[j] > best[0]:
        best = (int(le[j]), float(xs[ends[j] - 1]), -1)
    return best


def is_contested(wins, n):
    return 50 * wins >= n and 50 * wins <= 49 * n


def cmp_label(raw_atk, threshold, direction, opp_raw_atk):
    """True when the attack rule is exactly 'outrank the opponent's attack'."""
    raw_atk = np.asarray(raw_atk, np.float64)
    above = raw_atk[raw_atk > opp_raw_atk]
    return bool(direction == 1 and len(above) and threshold == float(above.min()))


def display_pct(correct, n, decimals=1):
    """``100 * correct / n`` as a string, rounded half up, integer arithmetic."""
    scale = 10 ** decimals
    q = (2 * 100 * scale * correct + n) // (2 * n)
    whole, frac = divmod(q, scale)
    return f'{whole}.{frac:0{decimals}d}' if decimals else str(whole)


def display_fixed(x, decimals=2):
    """Exact binary value of ``x`` rounded half up to ``decimals`` places."""
    return str(Decimal(x).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP))


def _split_record(correct, t, d, n):
    return {'correct': correct, 'n': n, 'accuracy': correct / n,
            'accuracy_display': display_pct(correct, n), 'threshold': t,
            'threshold_display': display_fixed(t), 'direction': d}


def analyze_cell(core, mode_index, opp_index, scen_index):
    """Per-(mode, opponent, scenario) record for one decoded CORE file."""
    h, sp = core['header'], core['spreads']
    n = h['n_spreads']
    mode = h['modes'][mode_index]
    win = core['win'][mode_index, opp_index, scen_index]
    nw = int(win.sum())
    rec = {'mode': mode['name'], 'n': n, 'wins': nw,
           'ties': int(core['notloss'][mode_index, opp_index, scen_index].sum()) - nw,
           'ref_scores': {r['name']: (None if r['row'] is None else
                                      int(core['ref_scores'][ri, mode_index, opp_index, scen_index]))
                          for ri, r in enumerate(h['references'])},
           'contested': is_contested(nw, n)}
    if rec['contested']:
        rec['splits'] = {s: _split_record(*best_split(sp[STAT_COLUMN[s]], win), n) for s in STATS}
        opp = h['opponents'][opp_index]['by_iv_setting'][mode['opp_iv_setting']]
        a = rec['splits']['atk']
        rec['opp_raw_atk'] = opp['raw_atk']
        rec['cmp'] = cmp_label(sp['raw_atk'], a['threshold'], a['direction'], opp['raw_atk'])
    return rec


def robustness(cell_modes, modes):
    """Thresholds that hold under both opponent-IV settings (per focal-bait flag)."""
    out = []
    for baits in (True, False):
        pair = sorted((m for m in modes if m['focal_baits'] is baits),
                      key=lambda m: m['opp_iv_setting'])
        if len(pair) != 2:
            continue
        a, b = (cell_modes[m['name']] for m in pair)
        if not (a['contested'] and b['contested']):
            continue
        for s in STATS:
            x, y = a['splits'][s], b['splits'][s]
            if x['direction'] != y['direction'] or \
                    100 * x['correct'] < ROBUST_MIN_PCT * x['n'] or \
                    100 * y['correct'] < ROBUST_MIN_PCT * y['n']:
                continue
            rec = {'focal_baits': baits, 'stat': s, 'direction': x['direction'],
                   'modes': [m['name'] for m in pair],
                   'thresholds': [x['threshold'], y['threshold']],
                   'correct': [x['correct'], y['correct']], 'n': x['n']}
            if s == 'atk':
                k = int(a['cmp']) + int(b['cmp'])
                rec['cmp'] = ('both', 'one', 'none')[2 - k]
            out.append(rec)
    return out


def compile_meta_report(files, opponents):
    """Meta report over decoded CORE files.

    ``files``: list of ``read_core`` results (one per focal / moveset /
    variant). ``opponents``: the meta's opponent names, in display order.
    Raises ValueError when the files must not be combined
    (``compatibility_problems``)."""
    headers = [f['header'] for f in files]
    probs = compatibility_problems(headers)
    if probs:
        raise ValueError('incompatible export files: ' + '; '.join(probs))
    report = {'format': REPORT_FORMAT, 'version': REPORT_VERSION,
              'league': headers[0]['league'] if headers else None,
              'stamps': headers[0]['stamps'] if headers else None,
              'opponents': [{'name': o} for o in opponents],
              'rules': {'win': 'score > 500', 'contested': '50*wins >= n and 50*wins <= 49*n',
                        'robust_min_pct': ROBUST_MIN_PCT, 'stats': dict(STAT_COLUMN)},
              'focals': []}
    for f in files:
        h = f['header']
        name = h['species'] + (' (Shadow)' if h['shadow'] else '')
        idx = {o: i for i, o in enumerate(h['opponent_names'])}
        sp = f['spreads']
        refs = [{'name': r['name'], 'ivs': r['ivs'], 'row': r['row'],
                 'sp_rank': None if r['row'] is None else int(sp['sp_rank'][r['row']]),
                 'raw_atk': None if r['row'] is None else float(sp['raw_atk'][r['row']])}
                for r in h['references']]
        foc = {'name': name, 'slug': h['slug'],
               'moveset_index': h['moveset']['index'], 'moveset_label': h['moveset']['label'],
               'level_cap_variant': h['level_cap']['variant'],
               'form_change': h['focal']['form_change'], 'references': refs,
               'missing_opponents': [o for o in opponents if o not in idx], 'cells': []}
        for o in opponents:
            if o not in idx:
                continue
            oi = idx[o]
            caveat = h['focal']['form_change'] or h['opponents'][oi]['form_change']
            for si, sc in enumerate(h['scenarios']):
                modes = {m['name']: analyze_cell(f, m['index'], oi, si) for m in h['modes']}
                foc['cells'].append({'opponent': o, 'scenario': sc['label'],
                                     'form_change_caveat': caveat, 'modes': modes,
                                     'robust': robustness(modes, h['modes'])})
        report['focals'].append(foc)
    return report


# ------------------------------------------------- charge-move priority pairs
#
# Pure stat arithmetic over the CORE files' spread tables, independent of
# every simulated score: CMP (charge-move priority) goes to the higher
# pre-shadow attack, an exact tie is decided at random. One entry per meta
# Pokemon (first file per display name: attack does not depend on the
# moveset), every ordered pair including the mirror.

CMP_FORMAT, CMP_VERSION = 'pgdx-cmp-pairs', 1
CMP_BIN_WIDTHS = (0.25, 0.5, 1.0, 2.0, 5.0, 10.0)
CMP_MAX_BINS = 25
CMP_TOP_N = 200     # the "top spreads": this many lowest stat-product ranks


def _cmp_outcome(a, b):
    if a is None or b is None:
        return None
    return 'wins' if a > b else ('ties' if a == b else 'loses')


def cmp_bins(xa, xb):
    """Shared histogram bins for two attack distributions: the smallest width
    in CMP_BIN_WIDTHS with (hi - lo) / width <= CMP_MAX_BINS over the union
    range; bin k holds values v with floor(v / width) == start + k."""
    xa, xb = np.asarray(xa, np.float64), np.asarray(xb, np.float64)
    lo, hi = float(min(xa.min(), xb.min())), float(max(xa.max(), xb.max()))
    w = next((w for w in CMP_BIN_WIDTHS if (hi - lo) / w <= CMP_MAX_BINS), CMP_BIN_WIDTHS[-1])
    k0 = int(np.floor(lo / w))
    nb = int(np.floor(hi / w)) - k0 + 1
    return {'width': w, 'start': k0, 'n': nb,
            'count': lambda x: [int(c) for c in np.bincount(np.floor(x / w).astype(np.int64) - k0, minlength=nb)]}


def _cmp_stats(xa, xb, rb1, rbd):
    """CMP of population xa against population xb (and against xb's owner's
    reference attacks rb1 / rbd, None when absent)."""
    xbs = np.sort(xb)
    left, right = np.searchsorted(xbs, xa, 'left'), np.searchsorted(xbs, xa, 'right')
    above = lambda t: None if t is None else int((xa > t).sum())
    equal = lambda t: None if t is None else int((xa == t).sum())
    cls = 'always' if xa.min() > xb.max() else ('never' if xa.max() < xb.min() else 'depends')
    return {'class': cls, 'n_pairs': len(xa) * len(xb),
            'pairs_first': int(left.sum()), 'pairs_tie': int((right - left).sum()),
            'above_b_rank1': above(rb1), 'tie_b_rank1': equal(rb1),
            'above_b_default': above(rbd), 'tie_b_default': equal(rbd)}


def cmp_pairs(files):
    """CMP between every ordered pair of the files' Pokemon.

    ``files``: ``read_core`` results. Per Pokemon: spread count, pre-shadow
    attack min / max, the SP rank 1 and PvPoke-default spreads' attack (None
    when the reference row is absent), form-change flag, and the same for the
    top spreads (the CMP_TOP_N lowest stored ``sp_rank``, ties by row; all of
    them when fewer). Per ordered pair (a, b), for all spreads and (``top``)
    for top vs top: class 'always' (a's min > b's max), 'never' (a's max <
    b's min) or 'depends'; over the n_a x n_b spread pairs how many have a
    strictly first and how many tie; how many of a's spreads are strictly
    above / equal to b's rank 1 and default attack. Plus the reference
    match-ups and shared bins with counts for both populations."""
    mons, seen = [], set()
    for f in files:
        h = f['header']
        name = h['species'] + (' (Shadow)' if h['shadow'] else '')
        if name in seen:
            continue
        seen.add(name)
        x = np.asarray(f['spreads']['raw_atk'], np.float64)
        rank = np.asarray(f['spreads']['sp_rank'], np.int64)
        top = x[np.lexsort((np.arange(len(x)), rank))[:CMP_TOP_N]]
        rows = {r['name']: r['row'] for r in h['references']}
        val = lambda k: None if rows.get(k) is None else float(x[rows[k]])
        mons.append(({'name': name, 'slug': h['slug'], 'n': len(x), 'min': float(x.min()), 'max': float(x.max()),
                      'top_n': len(top), 'top_min': float(top.min()), 'top_max': float(top.max()),
                      'sp_rank_1': val('sp_rank_1'), 'pvpoke_default': val('pvpoke_default'),
                      'form_change': bool(h['focal']['form_change'])}, x, top))
    pairs = []
    for i, (A, xa, ta) in enumerate(mons):
        for j, (B, xb, tb) in enumerate(mons):
            bins = cmp_bins(xa, xb)
            count = bins.pop('count')
            bins.update(a=count(xa), b=count(xb), a_top=count(ta), b_top=count(tb))
            pairs.append({'a': i, 'b': j, **_cmp_stats(xa, xb, B['sp_rank_1'], B['pvpoke_default']),
                          'top': _cmp_stats(ta, tb, B['sp_rank_1'], B['pvpoke_default']),
                          'rank1_vs_rank1': _cmp_outcome(A['sp_rank_1'], B['sp_rank_1']),
                          'default_vs_default': _cmp_outcome(A['pvpoke_default'], B['pvpoke_default']),
                          'form_change': A['form_change'] or B['form_change'], 'bins': bins})
    return {'format': CMP_FORMAT, 'version': CMP_VERSION, 'top_n': CMP_TOP_N,
            'pokemon': [m[0] for m in mons], 'pairs': pairs}
