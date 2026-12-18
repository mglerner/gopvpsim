"""Where the two policy tiers of a page differ (PLAN2 4.1, commit P1).

A page that bakes both policy tiers (PvPoke play, ``pvpoke_dp`` on both
seats, and the PoGoDives strat, ``pogodives_dp`` on both seats; the
``...:pogodives`` modes) carries, per PvPoke-tier grid key (moveset x
opponent-IV mode x bait x energy lead x level cap, e.g. ``0_pvpoke`` or
``0_rank1:nobait@51``) and its strat twin (the same key with the
``:pogodives`` tag):

- ``n[oi]``: (IV, scenario) cells against opponent ``oi`` whose score OR
  leftover energy differs between the tiers (energy only where both
  tiers carry an energy grid);
- ``up[oi]`` / ``down[oi]``: cells the focal wins on the strat and not on
  PvPoke play, and the reverse (a win is ``score > WIN_RATING``);
- ``rank1``: the spread with the highest average score on each tier;
  ``rank1Wins``: the spread with the most wins on each tier, ties broken
  by total score (both: first canonical index among equals);
- ``mirrorDown``: spreads that win fewer mirror cells (opponents of the
  focal's own species, ``DATA.mirrorOppIdxs``) on the strat; None when the
  pool has no mirror row.

Counts only: a drop can be the opponent playing better or the focal's own
rule (U1) choosing a different line; a PvPoke-vs-strat grid cannot tell
them apart (CRITIQUE2 F4), so nothing here labels a cause.

Pure functions of the grids, so the page's ``DATA.tierDiff`` (computed
from the page's own score arrays, page-local moveset indices) and the
blob's ``state['tier_diff']`` (the dive's whole moveset list) are the same
computation. No grids in a pair -> ``{}``: single-tier pages carry none of
this.
"""
import numpy as np

from gopvpsim.battle import WIN_RATING
from deep_dive_rendering import (SCORE_KEY_L51_SUFFIX, SCORE_KEY_SEP,
                                 parse_policy)

STRAT_TIER = 'pogodives'

# The per-dive sidecar the strategy page reads (PLAN2 4.3 P1), written
# beside the page like vintage.toml and, like it, not published
# (publish_website.sh RSYNC_EXCLUDES).
STRAT_SUMMARY_FILE = 'strat_summary.json'
STRAT_SUMMARY_VERSION = 1


def strat_key(key):
    """The strat twin of a PvPoke-tier grid key (``0_pvpoke@51`` ->
    ``0_pvpoke:pogodives@51``); None for a key already on the strat."""
    l51 = key.endswith(SCORE_KEY_L51_SUFFIX)
    base = key[:-len(SCORE_KEY_L51_SUFFIX)] if l51 else key
    mode = base.split(SCORE_KEY_SEP, 1)[1]
    if parse_policy(mode) == STRAT_TIER:
        return None
    return (f'{base}:{STRAT_TIER}'
            f'{SCORE_KEY_L51_SUFFIX if l51 else ""}')


def tier_pairs(score_arrays):
    """``[(pvpoke key, strat key)]`` for every PvPoke-tier key of
    ``score_arrays`` whose strat twin is also there, in key order."""
    out = []
    for key in score_arrays:
        twin = strat_key(key)
        if twin is not None and twin in score_arrays:
            out.append((key, twin))
    return out


def _grid(arr, n_scen, n_opp):
    return np.asarray(arr, dtype=np.int64).reshape(-1, n_scen, n_opp)


def _first_best(*keys):
    """Index of the best row under lexicographic ``keys`` (each higher is
    better), the first canonical index among equals."""
    # np.lexsort sorts ascending by the LAST key first; negate for
    # descending, and the index itself as the final tiebreak.
    order = np.lexsort((np.arange(len(keys[0])),)
                       + tuple(-k for k in reversed(keys)))
    return int(order[0])


# A dive computes the same pairs several times from the same grid objects:
# the blob's state['tier_diff'], the sandbox links, the strat sidecar and
# each page rendered in this process (page keys re-index the movesets, the
# grids are the dive's own lists). So each pair's result is kept by the
# IDENTITY of its grids (the entry holds them, so an id is never recycled
# while it is kept) and the values of the rest, like render._pass_memo_get;
# a grid changed in place after its first diff would be served stale, and
# nothing does that. Oldest entries go first past _PAIR_MEMO_CAP, so a
# process re-rendering many blobs holds about one dive's pairs.
_PAIR_MEMO = {}
_PAIR_MEMO_CAP = 512


def _pair_parts(pv, st, pv_energy, st_energy, n_scen, n_opp, mirror_idxs):
    """``(pair_diff entry, PvPoke per-spread totals, strat totals)``
    through ``_PAIR_MEMO``; callers get their own copy of the entry."""
    objs = (pv, st, pv_energy, st_energy)
    vals = (n_scen, n_opp, tuple(mirror_idxs) if mirror_idxs else ())
    key = tuple(id(o) for o in objs) + vals
    hit = _PAIR_MEMO.get(key)
    if hit is None or any(a is not b for a, b in zip(hit[0], objs)):
        hit = _PAIR_MEMO[key] = (objs, _pair_compute(
            pv, st, pv_energy, st_energy, n_scen, n_opp, mirror_idxs))
        while len(_PAIR_MEMO) > _PAIR_MEMO_CAP:
            del _PAIR_MEMO[next(iter(_PAIR_MEMO))]
    e, p_tot, s_tot = hit[1]
    return ({'n': list(e['n']), 'up': list(e['up']),
             'down': list(e['down']), 'rank1': dict(e['rank1']),
             'rank1Wins': dict(e['rank1Wins']),
             'mirrorDown': e['mirrorDown']}, p_tot, s_tot)


def pair_diff(pv, st, pv_energy, st_energy, n_scen, n_opp, mirror_idxs):
    """One key's entry (see the module docstring) from the two tiers'
    flat ``[iv][scenario][opponent]`` grids."""
    return _pair_parts(pv, st, pv_energy, st_energy, n_scen, n_opp,
                       mirror_idxs)[0]


def _pair_compute(pv, st, pv_energy, st_energy, n_scen, n_opp,
                  mirror_idxs):
    p = _grid(pv, n_scen, n_opp)
    s = _grid(st, n_scen, n_opp)
    differ = p != s
    if pv_energy is not None and st_energy is not None:
        differ |= (_grid(pv_energy, n_scen, n_opp)
                   != _grid(st_energy, n_scen, n_opp))
    pw = p > WIN_RATING
    sw = s > WIN_RATING
    mirror_down = None
    if mirror_idxs:
        mi = list(mirror_idxs)
        mirror_down = int(np.count_nonzero(
            sw[:, :, mi].sum(axis=(1, 2)) < pw[:, :, mi].sum(axis=(1, 2))))
    p_tot, s_tot = p.sum(axis=(1, 2)), s.sum(axis=(1, 2))
    return {
        'n': differ.sum(axis=(0, 1)).tolist(),
        'up': (sw & ~pw).sum(axis=(0, 1)).tolist(),
        'down': (pw & ~sw).sum(axis=(0, 1)).tolist(),
        'rank1': {'pvpoke': _first_best(p_tot),
                  STRAT_TIER: _first_best(s_tot)},
        'rank1Wins': {'pvpoke': _first_best(pw.sum(axis=(1, 2)), p_tot),
                      STRAT_TIER: _first_best(sw.sum(axis=(1, 2)), s_tot)},
        'mirrorDown': mirror_down,
    }, p_tot, s_tot


def tier_diff(score_arrays, energy_arrays, n_scen, n_opp, mirror_idxs):
    """``{PvPoke-tier key: pair_diff entry}`` over the tier pairs of
    ``score_arrays`` (``{key: flat grid}``, the page's SCORES keys);
    ``energy_arrays`` is keyed the same way, or empty."""
    energy_arrays = energy_arrays or {}
    return {pk: pair_diff(score_arrays[pk], score_arrays[sk],
                          energy_arrays.get(pk), energy_arrays.get(sk),
                          n_scen, n_opp, mirror_idxs)
            for pk, sk in tier_pairs(score_arrays)}


def no_difference(td):
    """Page-level "no difference": a page with tier pairs whose every
    count is 0 (PLAN2 4.1). False for a page without tier pairs (it has
    no toggle to collapse)."""
    return bool(td) and not any(any(e['n']) for e in td.values())


def state_grids(state):
    """``(score_arrays, energy_arrays)`` of a replay state, keyed as the
    page keys its grids (``{mi}_{mode}`` and the ``@51`` twin), over the
    dive's whole moveset list."""
    from deep_dive_rendering import score_key
    scores, energy = {}, {}
    for mi, md in enumerate(state['moveset_data']):
        for mode in state['opp_iv_modes']:
            for l51, s_name, e_name in ((False, 'scores', 'energy'),
                                        (True, 'scores_l51', 'energy_l51')):
                grids = md.get(s_name) or {}
                if mode not in grids:
                    continue
                key = score_key(mi, mode, l51=l51)
                scores[key] = grids[mode]
                egrids = md.get(e_name) or {}
                if mode in egrids:
                    energy[key] = egrids[mode]
    return scores, energy


def mirror_opp_idxs(species, opponent_names):
    """Opponents of the focal's own species (the page's
    ``DATA.mirrorOppIdxs`` rule)."""
    from deep_dive_lib.opponents import parse_opponent_spec
    return [i for i, n in enumerate(opponent_names)
            if parse_opponent_spec(n)[0] == species]


def state_tier_diff(state):
    """``tier_diff`` of a replay state's grids (global moveset indices);
    ``{}`` for a single-tier dive."""
    scores, energy = state_grids(state)
    if not tier_pairs(scores):
        return {}
    return tier_diff(scores, energy, len(state['shield_scenarios']),
                     len(state['opponent_names']),
                     mirror_opp_idxs(state['species'],
                                     state['opponent_names']))


def _avg_ranks(x):
    """Ranks of ``x`` (1 = smallest), ties given their average rank."""
    x = np.asarray(x)
    order = np.argsort(x, kind='stable')
    xs = x[order]
    # Start and end of each run of equal values in the sorted array.
    starts = np.r_[0, np.flatnonzero(xs[1:] != xs[:-1]) + 1]
    ends = np.r_[starts[1:], len(xs)]
    avg = (starts + ends + 1) / 2.0
    ranks = np.empty(len(x))
    ranks[order] = np.repeat(avg, ends - starts)
    return ranks


def spearman(a, b):
    """Spearman rank correlation of two equal-length vectors (average
    ranks for ties); None when either is constant."""
    ra, rb = _avg_ranks(a), _avg_ranks(b)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def strat_summary(state):
    """The per-dive sidecar (``STRAT_SUMMARY_FILE``) of a both-tier
    state: per PvPoke-tier key, the counts above summed over opponents,
    the opponents that differ, the rank-1 spreads, ``mirrorDown`` and the
    Spearman correlation of the two tiers' per-spread average scores.
    None for a single-tier state."""
    scores, energy = state_grids(state)
    pairs = tier_pairs(scores)
    if not pairs:
        return None
    n_scen = len(state['shield_scenarios'])
    n_opp = len(state['opponent_names'])
    mirror_idxs = mirror_opp_idxs(state['species'], state['opponent_names'])
    td = {}
    keys = {}
    for pk, sk in pairs:
        # The pair memo (above) hands back the totals the diff summed.
        e, p_tot, s_tot = _pair_parts(
            scores[pk], scores[sk], energy.get(pk), energy.get(sk),
            n_scen, n_opp, mirror_idxs)
        td[pk] = e
        keys[pk] = {
            'strategyKey': sk,
            'cells': int(len(scores[pk])),
            'n': int(sum(e['n'])), 'up': int(sum(e['up'])),
            'down': int(sum(e['down'])),
            'opponentsDiffer': int(sum(1 for v in e['n'] if v)),
            'rank1': e['rank1'], 'rank1Wins': e['rank1Wins'],
            'mirrorDown': e['mirrorDown'],
            'avgScoreSpearman': spearman(p_tot, s_tot),
        }
    analysis = state.get('analysis_mode') or state['opp_iv_modes'][0]
    return {
        'version': STRAT_SUMMARY_VERSION,
        'species': state['species'], 'league': state['league'],
        'shadow': bool(state.get('shadow')), 'cup': state.get('cup'),
        'analysisMode': analysis,
        'defaultPolicy': parse_policy(analysis),
        'stratSeats': state.get('strat_seats'),
        'bakeStamp': state.get('bake_stamp'),
        'nOpponents': n_opp,
        'noDifference': no_difference(td),
        'keys': keys,
    }
