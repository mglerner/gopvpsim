"""Reference meta analysis over decoded .pgdx export files (never over blobs).

Input: CORE files decoded by ``meta_export.read_core``. For every (focal file,
meta opponent, scenario, mode) cell it reports win / tie counts, the
reference spreads' scores, and -- for contested cells -- the best
single-stat threshold for pre-shadow attack, defense and HP, plus the
charge-move-priority (CAP) label. CAP = charged attack priority: when both
sides throw a charged move on the same turn, the higher pre-shadow attack
goes first. ``compile_meta_report`` returns plain JSON-serializable data;
rendering is someone else's job.

Pinned rules (a JavaScript port must reproduce them exactly):

* A spread WINS a cell when its score is > 500 (a tie at 500 is not a win).
* Contested cell: ``50 * wins >= n`` and ``50 * wins <= 49 * n`` (2% .. 98%
  of the n spreads win), integer arithmetic.
* ``best_split``: see its docstring for the candidate rules and tie-breaks.
* CAP label: the attack rule is ``atk >= t`` and ``t`` is EXACTLY (float64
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


def mode_policy(mode):
    """A mode record's policy tier ('pvpoke' / 'pogodives')."""
    return mode.get('policy', 'pvpoke')


def mode_name(setting, baits, play):
    """The mode name for (opponent-IV setting, focal baits, play), as
    deep_dive_rendering.compose_mode spells it (meta_report_engine.js
    modeName)."""
    return setting + ('' if baits else ':nobait') + (':pogodives' if play == 'pogodives' else '')


def compile_meta_report(files, opponents, policy='pvpoke'):
    """Meta report over decoded CORE files.

    ``files``: list of ``read_core`` results (one per focal / moveset /
    variant). ``opponents``: the meta's opponent names, in display order.
    ``policy``: the play shown; only that tier's modes enter the cells (a
    both-tier file has two modes per bait flag and opponent-IV setting on
    each tier, and ``robustness`` pairs exactly two). Raises ValueError when
    the files must not be combined (``compatibility_problems``)."""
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
                shown = [m for m in h['modes'] if mode_policy(m) == policy]
                modes = {m['name']: analyze_cell(f, m['index'], oi, si) for m in shown}
                foc['cells'].append({'opponent': o, 'scenario': sc['label'],
                                     'form_change_caveat': caveat, 'modes': modes,
                                     'robust': robustness(modes, shown)})
        report['focals'].append(foc)
    return report


# ------------------------------------------------- charged attack priority pairs
#
# Pure stat arithmetic over the CORE files' spread tables, independent of
# every simulated score: CAP (charged attack priority) goes to the higher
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
    """CAP of population xa against population xb (and against xb's owner's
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
    """CAP between every ordered pair of the files' Pokemon.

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


# ------------------------------------------------------------- damage steps
#
# Per-hit damage arithmetic over the CORE files' spread tables, independent
# of every simulated score. Damage per hit is a whole number,
# floor(K * atk / def) + 1 (gopvpsim.moves), so across one side's spreads it
# takes a few distinct values; a "step" is where it changes. Two views per
# ordered pair (attacker X, defender Y):
#
# * bulk (bulkpoint): Y's spreads vary, X fixed at each opponent-IV setting
#   of the opponent table; X's moves are its opponent-table moveset. Stat:
#   Y's effective defense (spread.def).
# * break (breakpoint): X's spreads vary, Y fixed likewise; X's moves are
#   its dive moveset (CORE header). Stat: X's EFFECTIVE attack (spread.atk,
#   shadow-adjusted) -- not raw_atk, the pre-shadow attack CAP compares.
#
# Damage is monotone in the varied stat (correctly rounded float * and / are
# monotone), so every damage value is one contiguous run of the spreads in
# stat order.

DAMAGE_FORMAT, DAMAGE_VERSION = 'pgdx-damage-steps', 1
DAMAGE_STATIC_FORMAT, DAMAGE_STATIC_VERSION = 'pgdx-damage-static', 1
DAMAGE_VIEWS = {'bulk': {'varied': 'defender', 'stat': 'effective_def', 'stat_column': 'def'},
                'break': {'varied': 'attacker', 'stat': 'effective_atk', 'stat_column': 'atk'}}


def form_change_status(flag, trigger_a, trigger_b, kind):
    """Form-change status of one entry. ``flag``: either side's CORE
    ``form_change`` flag; ``trigger_a`` / ``trigger_b``: the attacker's /
    defender's gamemaster formChange trigger (None when it has none).

    None: neither side changes form. 'not_dealt_at_start': the stored stats
    cannot give the damage the battle deals at its start: an attacker that
    changes form as it throws (activate_charged: Aegislash (Shield), whose
    charged moves resolve in Blade form), a side that starts the battle in
    another form (battle_start: Minior (Core) starts as Meteor), or a
    charged move into a defender whose first charged hit is absorbed and
    whose later hits land at a lowered defense (charged_move_damage:
    Mimikyu). 'starting_form': otherwise; the number holds for the stored
    forms until a form change."""
    if not flag:
        return None
    if 'battle_start' in (trigger_a, trigger_b) or (kind == 'charged' and (
            trigger_a == 'activate_charged' or trigger_b == 'charged_move_damage')):
        return 'not_dealt_at_start'
    return 'starting_form'


def parse_moveset_label(label):
    """'FAST / C1, C2' -> ['FAST', ['C1', 'C2']] (the CORE header's moveset label)."""
    parts = label.split(' / ')
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f'moveset label {label!r} is not "FAST / CHARGED, ..."')
    return [parts[0], parts[1].split(', ')]


def damage_static_data(species, move_ids):
    """The static move and type data damage steps need, from gopvpsim's own
    loaders: per species its types and Mega Level (None: not a mega), per
    move its kind, type, power, turns (fast moves; None for charged) and
    isMegaMove flag, the type-effectiveness chart and the float32 damage
    constants. Per species also its gamemaster formChange trigger (None when
    it has none; see form_change_status). JSON-serializable; the page embeds
    it as config."""
    from gopvpsim import moves as MV
    from gopvpsim.pokemon import get_pokemon_entry, mega_level
    fast, charged = MV.get_moves()
    mv = {}
    for mid in sorted(set(move_ids)):
        m = fast.get(mid) or charged[mid]
        mv[mid] = {'kind': 'fast' if mid in fast else 'charged', 'type': m['type'], 'power': m['power'],
                   'turns': m['turns'] if mid in fast else None, 'mega_move': bool(m.get('isMegaMove'))}
    return {'format': DAMAGE_STATIC_FORMAT, 'version': DAMAGE_STATIC_VERSION,
            'constants': {'bonus': MV.BONUS, 'stab': MV.STAB_MULTIPLIER, 'mega_bonus': list(MV.MEGA_BONUS)},
            'effectiveness': {a: dict(row) for a, row in MV.EFFECTIVENESS.items()},
            'species': {s: {'types': MV.parse_types(get_pokemon_entry(s)), 'mega_level': mega_level(s),
                            'form_change_trigger': (get_pokemon_entry(s).get('formChange') or {}).get('trigger')}
                        for s in sorted(set(species))},
            'moves': mv}


def damage_static_for_headers(headers):
    """damage_static_data for every species and move CORE ``headers`` name:
    focals, their dive movesets, every opponent and its opponent-table moveset."""
    species, moves = set(), set()
    for h in headers:
        species.add(h['species'])
        fast, ch = parse_moveset_label(h['moveset']['label'])
        moves.update([fast, *ch])
        for o in h.get('opponents', ()):
            species.add(o['species'])
            if o['moveset']:
                moves.update([o['moveset'][0], *o['moveset'][1]])
    return damage_static_data(species, moves)


def _segments(x, dmg, top, check):
    """Distinct damage values in order of increasing stat ``x``: damage,
    smallest stat, count over all spreads and over the top spreads.
    ``check(i, d)`` confirms the damage of spread i at each run's two ends."""
    o = np.argsort(x, kind='stable')
    ds = dmg[o]
    starts = np.flatnonzero(np.r_[True, ds[1:] != ds[:-1]])
    ends = np.r_[starts[1:], len(ds)]
    if len(set(ds[starts].tolist())) != len(starts):
        raise AssertionError('damage is not monotone in the varied stat')
    topc = np.concatenate([[0], np.cumsum(top[o])])
    rec = {'damage': [], 'min_stat': [], 'n_all': [], 'n_top': []}
    for a, b in zip(starts, ends):
        d = int(ds[a])
        check(int(o[a]), d)
        check(int(o[b - 1]), d)
        rec['damage'].append(d)
        rec['min_stat'].append(float(x[o[a]]))
        rec['n_all'].append(int(b - a))
        rec['n_top'].append(int(topc[b] - topc[a]))
    return rec


def damage_steps(files, static=None):
    """Damage steps between every ordered pair of the files' Pokemon.

    ``files``: ``read_core`` results; one Pokemon per display name (its first
    file, as in ``cmp_pairs``). ``static``: ``damage_static_data`` output (the
    page's embedded table); built from the gamemaster when None. A Pokemon's
    opponent record (stats per opponent-IV setting, moveset) is the first
    plain (no variant) entry of that name in any file's opponent table; one
    that no file lists as an opponent is never the fixed side.

    Per entry (view, attacker, defender, move) and opponent-IV setting:
    ``damage`` (distinct values in order of increasing varied stat: bulk high
    -> low, break low -> high), ``min_stat`` (the smallest varied-side stat,
    over its actual spreads, at which each value is dealt: exact floats; the
    first is the population minimum), ``n_all`` / ``n_top`` (varied-side
    spreads at each value, over all spreads and the CMP_TOP_N lowest sp_rank,
    ties by row), ``sp_rank_1`` / ``pvpoke_default`` (damage of the varied
    side's reference spreads, None when the row is absent) and
    ``fixed_stat`` (the fixed side's effective atk (bulk) or def (break))."""
    from gopvpsim.moves import (damage as calc_damage, damage_constant, mega_multiplier,
                                type_effectiveness)
    headers = [f['header'] for f in files]
    probs = compatibility_problems(headers)
    if probs:
        raise ValueError('incompatible export files: ' + '; '.join(probs))
    if static is None:
        static = damage_static_for_headers(headers)
    SP, MVS = static['species'], static['moves']
    opp = {}
    for h in headers:
        for o in h['opponents']:
            if o['variant'] is None:
                opp.setdefault(o['name'], o)
    mons, seen = [], set()
    for f in files:
        h = f['header']
        name = h['species'] + (' (Shadow)' if h['shadow'] else '')
        if name in seen:
            continue
        seen.add(name)
        sp = f['spreads']
        n = len(sp['def'])
        rank = np.asarray(sp['sp_rank'], np.int64)
        top = np.zeros(n, np.int64)
        top[np.lexsort((np.arange(n), rank))[:CMP_TOP_N]] = 1
        o = opp.get(name)
        refs = {r['name']: r['row'] for r in h['references']}
        info = {'name': name, 'slug': h['slug'], 'species': h['species'], 'shadow': bool(h['shadow']),
                'types': list(SP[h['species']]['types']), 'form_change': bool(h['focal']['form_change']),
                'n': n, 'top_n': int(top.sum()), 'moveset': parse_moveset_label(h['moveset']['label']),
                'opponent_moveset': (o['moveset'] if o and o['moveset'] else None),
                'opponent_stats': (None if o is None else
                                   {s: {'atk': v['atk'], 'def': v['def']} for s, v in o['by_iv_setting'].items()})}
        cols = {'atk': np.asarray(sp['atk'], np.float64), 'def': np.asarray(sp['def'], np.float64)}
        mons.append((info, cols, top, refs))
    entries = []
    for i, (A, colA, topA, refA) in enumerate(mons):
        ml = SP[A['species']]['mega_level']
        for j, (B, colB, topB, refB) in enumerate(mons):
            for view, ms, fixed, (cols, top, refs) in (
                    ('bulk', A['opponent_moveset'], A['opponent_stats'], (colB, topB, refB)),
                    ('break', A['moveset'], B['opponent_stats'], (colA, topA, refA))):
                if ms is None or fixed is None:
                    continue
                vw = DAMAGE_VIEWS[view]
                x = cols[vw['stat_column']]
                for mid in [ms[0], *ms[1]]:
                    mv = MVS[mid]
                    mm = mega_multiplier({'moveId': mid, 'isMegaMove': mv['mega_move']}, ml)
                    K = damage_constant(mv['power'], mv['type'], A['types'], B['types'], mm)
                    e = {'view': view, 'attacker': i, 'defender': j, 'move': mid, 'kind': mv['kind'],
                         'turns': mv['turns'], 'type': mv['type'], 'power': mv['power'],
                         'stab': mv['type'] in A['types'],
                         'effectiveness': type_effectiveness(mv['type'], B['types']),
                         'stat': vw['stat'], 'stat_column': vw['stat_column'], 'varied': vw['varied'],
                         'form_change': A['form_change'] or B['form_change'],
                         'form_change_status': form_change_status(
                             A['form_change'] or B['form_change'], SP[A['species']]['form_change_trigger'],
                             SP[B['species']]['form_change_trigger'], mv['kind']),
                         'by_setting': {}}
                    for s, st in fixed.items():
                        if view == 'bulk':
                            fs = st['atk']
                            dmg = (np.floor(K * fs / x) + 1).astype(np.int64)
                        else:
                            fs = st['def']
                            dmg = (np.floor(K * x / fs) + 1).astype(np.int64)

                        def check(r, d):
                            a, b = (fs, float(x[r])) if view == 'bulk' else (float(x[r]), fs)
                            if calc_damage(mv['power'], a, b, mv['type'], A['types'], B['types'], mm) != d:
                                raise AssertionError(f'{mid}: vectorized damage differs from gopvpsim')
                        rec = {'fixed_stat': fs, **_segments(x, dmg, top, check)}
                        for k in ('sp_rank_1', 'pvpoke_default'):
                            rec[k] = None if refs.get(k) is None else int(dmg[refs[k]])
                        e['by_setting'][s] = rec
                    entries.append(e)
    return {'format': DAMAGE_FORMAT, 'version': DAMAGE_VERSION, 'top_n': CMP_TOP_N,
            'views': {k: dict(v) for k, v in DAMAGE_VIEWS.items()}, 'pokemon': [m[0] for m in mons],
            'entries': entries}


# ------------------------------------------------ meta report page: analysis
#
# References for the page's pair-level functions (meta_report_engine.js
# pairFacts, headlineCounts, selectStorylines, quotableLines, topOnWinSide,
# copyLines; parity-tested). Index ``i`` is a Pokemon of ``cmp['pokemon']``
# (= ``damage['pokemon']``: the first file per display name); ``fi`` is a
# focal of ``report['focals']`` (one per file). A ``model`` here is a dict
# {'report', 'cmp', 'damage', 'files'} with ``files`` the read_core results
# in report focal order (the page's model.files[fi].core). Everything is
# counted on exact float64 values.

WIN_SCORE = 500
SETTINGS = ('pvpoke', 'rank1')        # opponent-IV settings; index = a robust row's setting index
MIN_STORY_SWING = 10                  # storyline S6: the smallest |rp - rr| told
MIN_QUOTE_MINORITY = 10               # quotable step line: the smallest minority side


def _outcome(score):
    if score is None:
        return None
    return 'win' if score > WIN_SCORE else ('tie' if score == WIN_SCORE else 'loss')


def _rank1_outcomes(c, r):
    return [_outcome(c['modes'][m]['ref_scores']['sp_rank_1']) for m in r['modes']]


def _rank1_class(o):
    if None in o:
        return 'na'
    return o[0] if o[0] == o[1] else 'depends'


def cell_class(c):
    """The page's cellClass: 'none' (no robust row), else SP rank 1's result
    in the modes of the cell's robust rows: 'win' / 'loss' / 'tie' (same under
    both opponent-IV settings), 'depends' (they differ), 'bait' (the baits
    yes / no rows differ), 'na' (SP rank 1 not in the export)."""
    if not c['robust']:
        return 'none'
    os_ = [_rank1_outcomes(c, r) for r in c['robust']]
    if any(None in o for o in os_):
        return 'na'
    if len({tuple(o) for o in os_}) > 1:
        return 'bait'
    return _rank1_class(os_[0])


def _row_signature(c, r):
    return (r['direction'], list(r['thresholds']), r.get('cmp'),
            [(c['modes'][m]['wins'], c['modes'][m]['n'], c['modes'][m]['ref_scores']) for m in r['modes']])


def focal_rows(foc):
    """The page's focalRows: one focal's robust rows in report order, a
    focal-baits yes / no pair of one cell and stat merged when everything a
    row shows is identical. [(cell, rec, baits)], baits None = merged (rec is
    the first of the pair)."""
    out = []
    for c in foc['cells']:
        used = set()
        for i, r in enumerate(c['robust']):
            if i in used:
                continue
            sig = _row_signature(c, r)
            j = next((k for k, q in enumerate(c['robust']) if k > i and k not in used and q['stat'] == r['stat']
                      and q['focal_baits'] != r['focal_baits'] and _row_signature(c, q) == sig), None)
            if j is not None:
                used.add(j)
            out.append((c, r, None if j is not None else r['focal_baits']))
    return out


def cmp_default_pair(cmp):
    """The page's cmpDefaultPair: the pair index k whose top-200 class is
    'depends', whose two attack distributions are not identical, and whose
    first-plus-half-tie share is closest to one half (first in order on a
    tie); None when there is none."""
    best, best_d = None, None
    for k, p in enumerate(cmp['pairs']):
        b = p['bins']
        if p['top']['class'] != 'depends' or (b['a'] == b['b'] and b['a_top'] == b['b_top']):
            continue
        t = p['top']
        d = (abs(2 * t['pairs_first'] + t['pairs_tie'] - t['n_pairs']), t['n_pairs'])
        if best is None or d[0] * best_d[1] < best_d[0] * d[1]:
            best, best_d = k, d
    return best


def _focal_index(report, name):
    return next(fi for fi, f in enumerate(report['focals']) if f['name'] == name)


def _first_files(files):
    """[(display name, fi)] of the first file per display name, in file order
    (the order of cmp_pairs / damage_steps)."""
    out, seen = [], set()
    for fi, f in enumerate(files):
        name = f['header']['species'] + (' (Shadow)' if f['header']['shadow'] else '')
        if name not in seen:
            seen.add(name)
            out.append((name, fi))
    return out


def _n_top_nonzero(r):
    return sum(1 for c in r['n_top'] if c)


def pair_facts(report, cmp, damage):
    """Per ordered pair (row a, column b) of cmp['pokemon']: cmp (the top-200
    attack ranges overlap), fast[setting] (fast-move damage entries of the
    pair whose varied side is a -- bulk with a defending, break with a
    attacking -- that split a's top 200: two or more damage values with top
    spreads), decided / r1loss (a's focal cells against b: IV-decided /
    SP rank 1 loses) and simulated (b is in a's opponent table)."""
    names = [p['name'] for p in cmp['pokemon']]
    n = len(names)
    fis = [_focal_index(report, x) for x in names]
    cells = []
    for a in range(n):
        foc = report['focals'][fis[a]]
        row = []
        for b in range(n):
            mine = [c for c in foc['cells'] if c['opponent'] == names[b]]
            cls = [cell_class(c) for c in mine]
            row.append({'cmp': cmp['pairs'][a * n + b]['top']['class'] == 'depends',
                        'fast': ({s: None for s in SETTINGS} if damage is None else {s: 0 for s in SETTINGS}),
                        'decided': sum(c != 'none' for c in cls), 'r1loss': sum(c == 'loss' for c in cls),
                        'simulated': names[b] not in foc['missing_opponents']})
        cells.append(row)
    for e in (damage or {'entries': ()})['entries']:
        if e['kind'] != 'fast' or not _dealt_at_start(e):
            continue
        a, b = (e['defender'], e['attacker']) if e['view'] == 'bulk' else (e['attacker'], e['defender'])
        for s, r in e['by_setting'].items():
            if _n_top_nonzero(r) >= 2:
                cells[a][b]['fast'][s] += 1
    return {'n': n, 'cells': cells}


def headline_counts(facts, report):
    """The four headline tiles. ``report`` None: the report-dependent counts
    (pairs_any, decided, r1_loses, simulated) are None."""
    n, C = facts['n'], facts['cells']
    fast_known = all(C[a][b]['fast'][s] is not None for a in range(n) for b in range(n) for s in SETTINGS)
    out = {'pairs': n * (n + 1) // 2, 'nonmirror': n * (n - 1) // 2, 'pairs_any': None,
           'cmp_nonmirror': sum(C[a][b]['cmp'] for a in range(n) for b in range(a + 1, n)),
           'fast_entries': {s: (sum(C[a][b]['fast'][s] for a in range(n) for b in range(n) if a != b)
                                if fast_known else None) for s in SETTINGS},
           'decided': None, 'r1_loses': None, 'simulated': None}
    if report is None:
        return out

    def fast(a, b):
        return any((C[a][b]['fast'][s] or 0) > 0 for s in SETTINGS)
    out['pairs_any'] = sum(C[a][b]['cmp'] or fast(a, b) or fast(b, a) or C[a][b]['decided'] + C[b][a]['decided'] > 0
                           for a in range(n) for b in range(a, n))
    cls = [cell_class(c) for f in report['focals'] for c in f['cells']]
    out.update(decided=sum(c != 'none' for c in cls), r1_loses=sum(c == 'loss' for c in cls), simulated=len(cls))
    return out


def _varied(e):
    return e['defender'] if e['view'] == 'bulk' else e['attacker']


def _fixed(e):
    return e['attacker'] if e['view'] == 'bulk' else e['defender']


def _dealt_at_start(e):
    """False for an entry whose stored stats do not give the damage dealt at
    the start of a battle (form_change_status 'not_dealt_at_start'): the
    pair-level counts, storylines, quotable lines and copy lines skip it."""
    return e.get('form_change_status') != 'not_dealt_at_start'


def _even_step(damage, indices, setting):
    """Most even split of the varied side's top spreads over fast entries
    ``indices``: the step k >= 1 minimizing |2 reach - T| with 0 < reach < T
    (reach = top spreads at damage[k] or beyond); first in order on a tie."""
    best, best_v = None, None
    for ei in indices:
        e = damage['entries'][ei]
        r = e['by_setting'].get(setting)
        if r is None:
            continue
        T = damage['pokemon'][_varied(e)]['top_n']
        for k in range(1, len(r['damage'])):
            reach = sum(r['n_top'][k:])
            if 0 < reach < T and (best_v is None or abs(2 * reach - T) < best_v):
                best_v = abs(2 * reach - T)
                best = {'entry': ei, 'k': k, 'reach': reach, 'below': T - reach, 'd0': r['damage'][k - 1],
                        'd1': r['damage'][k], 'min': r['min_stat'][k]}
    return best


def select_storylines(model, facts, setting):
    """Landing storylines S1..S6 (numbers only; the page templates them), in
    that order, a kind with no candidate omitted. List order breaks every tie."""
    report, cmp, damage, files = model['report'], model['cmp'], model['damage'], model['files']
    n, C = facts['n'], facts['cells']
    P = cmp['pokemon']
    out = []
    k = cmp_default_pair(cmp)
    if k is not None:
        a, b = divmod(k, n)
        p, q = cmp['pairs'][a * n + b], cmp['pairs'][b * n + a]
        x, y = (b, a) if q['top']['pairs_first'] > p['top']['pairs_first'] else (a, b)
        px = cmp['pairs'][x * n + y]
        out.append({'kind': 'S1', 'a': x, 'b': y, 'cell': None,
                    'nums': {'p_first': px['top']['pairs_first'], 'p_tie': px['top']['pairs_tie'],
                             'n_pairs': px['top']['n_pairs'], 'r1': px['rank1_vs_rank1']}})
    if report is not None:
        best, key = None, None
        for a in range(n):
            for b in range(a + 1, n):
                kk = C[a][b]['decided'] + C[b][a]['decided']
                kf = (C[a][b]['fast']['pvpoke'] or 0) + (C[b][a]['fast']['pvpoke'] or 0)
                if kk >= 1 and (key is None or (kk, kf) > key):
                    best, key = (a, b), (kk, kf)
        if best:
            a, b = best
            out.append({'kind': 'S3', 'a': a, 'b': b, 'cell': None,
                        'nums': {'k': key[0], 'ka': C[a][b]['decided'], 'kb': C[b][a]['decided']}})
        best = None
        for f in range(n):
            for o in range(n):
                if f != o and C[f][o]['r1loss'] >= 1 and (best is None or C[f][o]['r1loss'] > C[best[0]][best[1]]['r1loss']):
                    best = (f, o)
        if best:
            f, o = best
            foc = report['focals'][_first_files(files)[f][1]]
            scen = [c['scenario'] for c in foc['cells'] if c['opponent'] == P[o]['name'] and cell_class(c) == 'loss']
            r1 = next((r['ivs'] for r in foc['references'] if r['name'] == 'sp_rank_1'), None)
            out.append({'kind': 'S4', 'a': f, 'b': o, 'cell': scen[0],
                        'nums': {'k': len(scen), 'scenarios': scen, 'ivs': r1}})
    if damage is not None:
        fast = [ei for ei, e in enumerate(damage['entries'])
                if e['kind'] == 'fast' and e['attacker'] != e['defender'] and _dealt_at_start(e)]
        st = _even_step(damage, fast, setting)
        if st is not None:
            e = damage['entries'][st['entry']]
            out.append({'kind': 'S5', 'a': _varied(e), 'b': _fixed(e), 'cell': None, 'nums': st})
        best, best_v = None, None
        for ei in fast:
            e = damage['entries'][ei]
            rp, rr = e['by_setting'].get('pvpoke'), e['by_setting'].get('rank1')
            if rp is None or rr is None:
                continue
            for kp in range(1, len(rp['damage'])):
                d = rp['damage'][kp]
                if d not in rr['damage'][1:]:
                    continue
                kr = rr['damage'].index(d)
                vp, vr = sum(rp['n_top'][kp:]), sum(rr['n_top'][kr:])
                if abs(vp - vr) >= MIN_STORY_SWING and (best_v is None or abs(vp - vr) > best_v):
                    best_v = abs(vp - vr)
                    best = {'entry': ei, 'd': d, 'rp': vp, 'rr': vr}
        if best is not None:
            e = damage['entries'][best['entry']]
            out.append({'kind': 'S6', 'a': _varied(e), 'b': _fixed(e), 'cell': None, 'nums': best})
    return out


def quotable_lines(model, facts, a, b, setting):
    """The pair card's 'From the numbers' lines (at most 2, numbers only):
    line 1 the CAP line ('cmp' / 'cmp_mirror' / 'cmp_settled'); line 2 the
    pair's most even fast-move split ('step', when its minority side holds
    >= MIN_QUOTE_MINORITY top spreads), else its top IV rule ('rule': SP rank
    1 loses first, then CAP tag 'both', then 'one', then report order)."""
    report, cmp, damage, files = model['report'], model['cmp'], model['damage'], model['files']
    n = len(cmp['pokemon'])
    P = cmp['pokemon']
    p, q = cmp['pairs'][a * n + b], cmp['pairs'][b * n + a]
    out = []
    if a == b:
        out.append({'kind': 'cmp_mirror', 'nums': {'p_first': p['top']['pairs_first'],
                                                   'p_tie': p['top']['pairs_tie'], 'n_pairs': p['top']['n_pairs']}})
    elif p['top']['class'] == 'depends':
        x, y = (b, a) if q['top']['pairs_first'] > p['top']['pairs_first'] else (a, b)
        px = cmp['pairs'][x * n + y]
        out.append({'kind': 'cmp', 'nums': {'x': x, 'y': y, 'p_first': px['top']['pairs_first'],
                                            'p_tie': px['top']['pairs_tie'], 'n_pairs': px['top']['n_pairs'],
                                            'r1': px['rank1_vs_rank1']}})
    else:
        x, y = (a, b) if p['top']['class'] == 'always' else (b, a)
        out.append({'kind': 'cmp_settled', 'nums': {'x': x, 'y': y, 'lo': P[x]['top_min'], 'hi': P[x]['top_max'],
                                                    'lo2': P[y]['top_min'], 'hi2': P[y]['top_max']}})
    if damage is not None:
        idx = [ei for ei, e in enumerate(damage['entries'])
               if e['kind'] == 'fast' and _dealt_at_start(e) and (e['attacker'], e['defender']) in ((a, b), (b, a))]
        st = _even_step(damage, idx, setting)
        if st is not None and min(st['reach'], st['below']) >= MIN_QUOTE_MINORITY:
            out.append({'kind': 'step', 'nums': st})
            return out
    if report is None:
        return out
    si = SETTINGS.index(setting)
    rank = {'both': 0, 'one': 1}
    cand = []
    ff = _first_files(files)
    for fi in sorted({ff[a][1], ff[b][1]}):
        foc = report['focals'][fi]
        f = a if foc['name'] == P[a]['name'] else b
        o = b if f == a else a
        for c, r, baits in focal_rows(foc):
            if c['opponent'] != P[o]['name']:
                continue
            r1l = _rank1_class(_rank1_outcomes(c, r)) == 'loss'
            cand.append(((0 if r1l else 1, rank.get(r.get('cmp'), 2)), {
                'f': f, 'o': o, 'scenario': c['scenario'], 'stat': r['stat'], 'direction': r['direction'],
                't': r['thresholds'][si], 't2': r['thresholds'][1 - si], 'cmp': r.get('cmp'),
                'r1_loses': r1l, 'baits': baits}))
    if cand:
        out.append({'kind': 'rule', 'nums': min(cand, key=lambda x: x[0])[1]})
    return out


def _top_mask(sp_rank):
    n = len(sp_rank)
    top = np.zeros(n, bool)
    top[np.lexsort((np.arange(n), np.asarray(sp_rank, np.int64)))[:CMP_TOP_N]] = True
    return top


def top_on_win_side(core, rec, setting_index):
    """Of the focal's top spreads (CMP_TOP_N lowest sp_rank, ties by row), how
    many are on the winning side of a robust row's threshold under one
    opponent-IV setting (0 pvpoke, 1 rank1)."""
    x = np.asarray(core['spreads'][STAT_COLUMN[rec['stat']]], np.float64)
    t = rec['thresholds'][setting_index]
    win = x >= t if rec['direction'] == 1 else x <= t
    return int(win[_top_mask(core['spreads']['sp_rank'])].sum())


def _line(kind, opponent, name, stat_column, direction, value, x, top, row, strict=False, **kw):
    """One stat line of copy_lines: the copy's side of it and how many top /
    all spreads clear it (strict: > for CAP, else >= or <= by direction)."""
    if strict:
        ok = x > value
        clears = True if x[row] > value else ('tie' if x[row] == value else False)
    else:
        ok = x >= value if direction == 1 else x <= value
        clears = bool(ok[row])
    tc, T = int(ok[top].sum()), int(top.sum())
    rec = {'kind': kind, 'opponent': opponent, 'opponent_name': name, 'move': None, 'move_kind': None,
           'stat_column': stat_column, 'direction': direction, 'value': value, 'from': None, 'to': None,
           'scenario': None, 'cmp_tag': None, 'r1_loses': False, 'baits': None, 'won': None,
           'in_top': 0 < tc < T, 'clears': clears, 'top_clear': tc, 'all_clear': int(ok.sum())}
    rec.update(kw)
    return rec


def copy_lines(model, i, ivs, setting):
    """Every stat line of Pokemon i (cmp index) and where one copy (IVs
    [atk, def, hp]) sits on each, at one opponent-IV setting.

    Lines: 'cmp' per meta Pokemon with an opponent record (mirror included):
    pre-shadow attack strictly above its attack at the setting ('tie' when
    equal); 'break' / 'bulk' per damage step k >= 1 of every entry (fast and
    charged) where i is the varied side: stat >= min_stat[k]; 'threshold' per
    merged robust row of i's focal: stat on the winning side of the setting's
    threshold, plus ``won`` = the copy's own simulated outcome in that cell
    (exact, not by the rule). ``totals`` are copy-independent (lines per kind
    and those with top spreads on both sides; IV-decided cells; SP rank 1
    losses); ``counts`` are the copy's (``decided.won``: the setting's baiting
    mode on ``model['play']``, default PvPoke play). ``{'row': -1, 'ivs':
    ivs}`` when the triple is not in the export."""
    report, cmp, damage, files = model['report'], model['cmp'], model['damage'], model['files']
    ff = _first_files(files)
    names, fi = [x[0] for x in ff], ff[i][1]
    core, foc = files[fi], report['focals'][fi]
    h, sp = core['header'], core['spreads']
    ivs = [int(v) for v in ivs]
    hit = np.flatnonzero((np.asarray(sp['atk_iv']) == ivs[0]) & (np.asarray(sp['def_iv']) == ivs[1])
                         & (np.asarray(sp['hp_iv']) == ivs[2]))
    if not len(hit):
        return {'row': -1, 'ivs': ivs}
    row = int(hit[0])
    si = SETTINGS.index(setting)
    top = _top_mask(sp['sp_rank'])
    col = {c: np.asarray(sp[c], np.float64) for c in ('raw_atk', 'atk', 'def', 'hp')}
    opp = {}
    for f in files:
        for o in f['header']['opponents']:
            if o['variant'] is None:
                opp.setdefault(o['name'], o)
    lines = []
    for j, nm in enumerate(names):
        o = opp.get(nm)
        if o is not None:
            lines.append(_line('cmp', j, nm, 'raw_atk', 1, o['by_iv_setting'][setting]['raw_atk'],
                               col['raw_atk'], top, row, strict=True))
    for e in (damage or {'entries': ()})['entries']:
        if _varied(e) != i or setting not in e['by_setting'] or not _dealt_at_start(e):
            continue
        r = e['by_setting'][setting]
        kind, sc = ('bulk', 'def') if e['view'] == 'bulk' else ('break', 'atk')
        j = _fixed(e)
        for k in range(1, len(r['damage'])):
            lines.append(_line(kind, j, names[j], sc, 1, r['min_stat'][k], col[sc], top, row,
                               move=e['move'], move_kind=e['kind'], **{'from': r['damage'][k - 1], 'to': r['damage'][k]}))
    mode_ix = {m['name']: m['index'] for m in h['modes']}
    opp_ix = {o: k for k, o in enumerate(h['opponent_names'])}
    scen_ix = {s['label']: k for k, s in enumerate(h['scenarios'])}

    def outcome_at(mode, c):
        k = (mode_ix[mode], opp_ix[c['opponent']], scen_ix[c['scenario']], row)
        return ('loss', 'tie', 'win')[int(core['win'][k]) + int(core['notloss'][k])]
    for c, r, baits in focal_rows(foc):
        sc = STAT_COLUMN[r['stat']]
        lines.append(_line('threshold', names.index(c['opponent']) if c['opponent'] in names else None,
                           c['opponent'], sc, r['direction'], r['thresholds'][si], col[sc], top, row,
                           scenario=c['scenario'], cmp_tag=r.get('cmp'),
                           r1_loses=_rank1_class(_rank1_outcomes(c, r)) == 'loss', baits=baits,
                           won=outcome_at(r['modes'][si], c)))
    groups = {'cmp': lambda x: x['kind'] == 'cmp', 'fast': lambda x: x['move_kind'] == 'fast',
              'charged': lambda x: x['move_kind'] == 'charged', 'threshold': lambda x: x['kind'] == 'threshold'}
    decided = [c for c in foc['cells'] if cell_class(c) != 'none']
    totals = {g: {'lines': sum(map(f, lines)), 'in_top': sum(f(x) and x['in_top'] for x in lines)}
              for g, f in groups.items()}
    totals.update(decided=len(decided), r1_loses=sum(cell_class(c) == 'loss' for c in decided))
    cm = [x for x in lines if x['kind'] == 'cmp']
    counts = {'cmp': {'first': sum(x['clears'] is True for x in cm), 'tie': sum(x['clears'] == 'tie' for x in cm),
                      'of': len(cm)}}
    for g in ('fast', 'charged'):
        L = [x for x in lines if groups[g](x) and x['in_top']]
        counts[g] = {'reached': sum(x['clears'] for x in L), 'of': len(L)}
    th = [x for x in lines if x['kind'] == 'threshold']
    counts['threshold'] = {'cleared': sum(x['clears'] for x in th), 'of': len(th)}
    # the baiting mode on the play the report was compiled on (model['play'], as the JS model.play)
    bm = mode_name(setting, True, model.get('play'))
    counts['decided'] = {'won': sum(outcome_at(bm, c) == 'win' for c in decided), 'of': len(decided)}
    return {'row': row, 'ivs': ivs, 'level': int(sp['level_x2'][row]) / 2, 'cp': int(sp['cp'][row]),
            'sp_rank': int(sp['sp_rank'][row]),
            'stats': {c: (int(col[c][row]) if c == 'hp' else float(col[c][row])) for c in ('raw_atk', 'atk', 'def', 'hp')},
            'lines': lines, 'counts': counts, 'totals': totals}
