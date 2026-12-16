#!/usr/bin/env python
"""The PoGoDives strat's top-N grid: what it gains and gives up against
PvPoke play, per league x bait (PLAN2 S1, owner decision D5).

Every ordered pair of a league's top-N roster (PvPoke rankings, default
IVs and movesets, shadows included, mirrors included) is simulated in all
9 shield scenarios under four configs. A config names the charged policy
of each seat, row (side 0, the "focal") first:

    PP  pvpoke_dp    vs pvpoke_dp      the PvPoke tier
    SP  pogodives_dp vs pvpoke_dp      the focal adopts the strat
    PS  pvpoke_dp    vs pogodives_dp   the opponent adopts it
    SS  pogodives_dp vs pogodives_dp   the strat tier (both seats)

Each seat's policy comes from ``sweep.tier_policies``, so PP and SS play
the dive pages' two tiers' policies, and SP / PS are those tiers' seats
recombined (mixed on purpose: SP vs PP is the adopter's view, PS vs PP
the cost of opponents playing better). The bait axis is the focal's
only, as on the pages: with bait off the row seat plays
``partial(policy, bait_shields=False)``; the column seat always baits.

Leagues (POOLS): Great and Ultra on the open rankings; Master on PvPoke's
Mega Master League rankings (cup 'megamaster', CP 10000), megas included:
they run in our engine (Mega Level bonus and the extra charged move).
Master rosters are built at MASTER_LEVEL (50, PvPoke's default and its
sandbox links' level), not the ML dive pages' level 51, so Master PP cells
are not the dive pages' cells.

Outputs, per league x bait, in ``--out-dir`` (default
``userdata/strat_grid/``):

- ``<league>_<on|off>.npz``: the cells and the resume state. Arrays,
  config axis in CONFIGS order, row i = side 0, column j = side 1,
  scenario k = SCENARIOS[k] = (side-0 shields, side-1 shields):
  ``score`` int16 [4, n, n, 9, 2] (both sides' PvPoke scores),
  ``winner`` int8 [4, n, n, 9] (0, 1, 2 = tie / time-out),
  ``u1`` uint8 [4, n, n, 9, 2] (rule-U1 throw decisions per side, capped
  at 255), ``hold`` uint8 [4, n, n, 9] (bit s set: side s fainted holding
  energy for its cheapest charged move, a SYMPTOM count, not a loss
  count), ``done`` bool [4, n] (rows finished), ``meta`` (JSON stamps).
- ``<league>_<on|off>.json`` (written once every row is done): stamps
  (engine hash, gamemaster stamp, rankings date, roster fingerprint), the
  roster, the cells file's sha256, and the counts the strategy page reads:
  ``views`` (SP / SS / PS vs PP, side 0: cells changed, better, worse,
  mean and median change over changed cells, points gained / lost, wins
  gained / lost, outcome transitions; over all cells, without Cramorant
  cells, mega adopter rows, vs mega opponent columns), ``by_opp_shields``
  (changed cells and median change by the opponent's shield count),
  ``counters`` per config (battles, U1 throws and battles with one, per
  side; fainted-holding symptom counts, per side) and ``examples`` (the
  largest losses and gains per view, Cramorant cells excluded, for the
  page's verified sandbox examples). Every count is recomputable from the
  cells (tests/test_strat_grid.py does).

Resumable: the cells file is rewritten every SAVE_EVERY_S seconds; a
re-run finishes the rows not yet done. A cells file whose stamps differ
from today's (engine, gamemaster, roster, bait, configs) is refused, not
mixed; delete it or pass --restart. ``load_grid`` refuses a JSON whose
stamps differ from today's or whose cells file changed.

No disk cache is read or written. Workers: --workers (default 3).

    python scripts/strat_grid.py [--league great ultra master]
        [--bait on off] [--top 250] [--workers 3] [--out-dir DIR]
        [--restart] [--time-sample K]
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import multiprocessing
import os
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

from gopvpsim import battle as B  # noqa: E402

VERSION = 1
OUT_DIR = REPO / 'userdata' / 'strat_grid'
TOP = 250
WORKERS = 3
SAVE_EVERY_S = 60
N_EXAMPLES = 10
# Output name -> (league, cup). 'master' is the Mega Master League pool,
# not the open Master League rankings (no megas there).
POOLS = {
    'great': ('great', None),
    'ultra': ('ultra', None),
    'master': ('master', 'megamaster'),
}
# Level of every Master roster entry (pvpoke_default_ivs' level_cap, which
# no other league reads unless it is 40). 50 is PvPoke's default; the ML
# dive pages build at 51 (LEAGUES['master'].max_level). Open owner choice.
MASTER_LEVEL = 50.0
CONFIGS = ('PP', 'SP', 'PS', 'SS')
TIERS = {'P': 'pvpoke', 'S': 'pogodives'}
VIEWS = (('SP', 'PP'), ('SS', 'PP'), ('PS', 'PP'))
SCENARIOS = [(a, b) for a in range(3) for b in range(3)]
# Stamps a resumed cells file must share with today's run.
RESUME_STAMPS = ('version', 'engine', 'gamemaster', 'roster', 'pool',
                 'bait', 'configs', 'scenarios')

log = logging.getLogger('strat_grid')


class GridStampError(RuntimeError):
    """A cells file or grid JSON does not match today's stamps."""


def bait_tag(bait):
    return 'on' if bait else 'off'


def config_policies(config, bait):
    """(row seat, column seat) charged policies of a config, each seat
    taken from ``sweep.tier_policies``: the row seat's bait axis, the
    column seat always baits (the pages' convention)."""
    from deep_dive_lib.sweep import tier_policies
    row = tier_policies(TIERS[config[0]], focal_bait=bait)[0]
    col = tier_policies(TIERS[config[1]])[1]
    return row, col


# ---------------------------------------------------------------- roster
def build_roster(pool, top=TOP, only=None):
    """The pool's ranked roster: PvPoke rankings order, default IVs and
    level (MASTER_LEVEL in Master), default moveset (the cup's for the Mega ML pool). ``only``: keep
    just these speciesIds (rank order kept; tests use a tiny pool)."""
    from gopvpsim.data import (get_default_moveset, get_rankings_for,
                               load_gamemaster)
    from gopvpsim.pokemon import mega_level, pvpoke_default_ivs
    league, cup = POOLS[pool]
    id2name = {m['speciesId']: m['speciesName']
               for m in load_gamemaster()['pokemon']}
    rows = get_rankings_for(league, cup=cup)
    if only is not None:
        rows = [r for r in rows if r['speciesId'] in set(only)]
        missing = set(only) - {r['speciesId'] for r in rows}
        if missing:
            raise ValueError(f'{pool}: not ranked: {sorted(missing)}')
    else:
        rows = rows[:top]
    roster = []
    for r in rows:
        sid = r['speciesId']
        shadow = sid.endswith('_shadow')
        base = sid[:-len('_shadow')] if shadow else sid
        name = id2name.get(base) or r['speciesName']
        fast, charged = get_default_moveset(name, league, shadow=shadow,
                                            cup=cup)
        lvl, a, d, s = pvpoke_default_ivs(name, league,
                                          level_cap=MASTER_LEVEL,
                                          shadow=shadow)
        roster.append(dict(sid=sid, name=name, shadow=shadow, fast=fast,
                           charged=list(charged), ivs=[a, d, s], level=lvl,
                           mega=mega_level(name) is not None,
                           cramorant='cramorant' in sid))
    return roster


def roster_fingerprint(roster):
    blob = json.dumps(roster, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def make_bp(ent, league):
    """A fresh BattlePokemon for one roster entry (fresh move dicts)."""
    from gopvpsim.moves import get_moves
    from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon, get_species
    base = get_species(ent['name'])
    a, d, s = ent['ivs']
    pk = Pokemon(ent['name'], base['atk'], base['def'], base['hp'],
                 a, d, s, ent['level'], shadow=ent['shadow'])
    fdb, cdb = get_moves()
    return B.BattlePokemon.from_pokemon(
        pk, dict(fdb[ent['fast']]), [dict(cdb[c]) for c in ent['charged']],
        shields=2, league_cp=LEAGUE_CAPS[league])


def stamps(pool, bait, roster):
    """Today's stamps for a grid of this pool, bait and roster."""
    import sweep_cache
    from deep_dive_lib.opponents import rankings_snapshot_date
    league, cup = POOLS[pool]
    return {'version': VERSION, 'engine': sweep_cache.engine_hash(),
            'gamemaster': sweep_cache.gamemaster_hash(),
            'rankings_date': rankings_snapshot_date(league, cup=cup),
            'roster': roster_fingerprint(roster), 'pool': pool,
            'league': league, 'cup': cup, 'bait': bait_tag(bait),
            'configs': list(CONFIGS),
            'scenarios': [list(s) for s in SCENARIOS]}


# ---------------------------------------------------------------- U1 counter
# simulate() asks battle._strat_threat_override (rule U1) only for a side on
# the strat whose policy chose a fast move; a non-None answer is a charged
# throw that U1 forced. The counter wraps it, returns its answer unchanged
# and credits the side by identity with the pair being simulated.
_ENGINE_U1 = B._strat_threat_override
_CUR = [None, None]
_U1 = [0, 0]


def _counting_u1(attacker, defender):
    idx = _ENGINE_U1(attacker, defender)
    if idx is not None:
        if attacker is _CUR[0]:
            _U1[0] += 1
        elif attacker is _CUR[1]:
            _U1[1] += 1
    return idx


@contextlib.contextmanager
def u1_counter():
    B._strat_threat_override = _counting_u1
    try:
        yield
    finally:
        B._strat_threat_override = _ENGINE_U1
        _CUR[0] = _CUR[1] = None


# ---------------------------------------------------------------- workers
_W = {}


def _winit(roster, league, bait):
    _W.update(roster=roster, league=league, bait=bait)
    B._strat_threat_override = _counting_u1


def _row(task):
    """One row: config ``ci``, side-0 entry ``i`` against every column."""
    ci, i = task
    ros, league = _W['roster'], _W['league']
    pol = config_policies(CONFIGS[ci], _W['bait'])
    n = len(ros)
    score = np.zeros((n, 9, 2), np.int16)
    winner = np.zeros((n, 9), np.int8)
    u1 = np.zeros((n, 9, 2), np.uint8)
    hold = np.zeros((n, 9), np.uint8)
    for j in range(n):
        p0, p1 = make_bp(ros[i], league), make_bp(ros[j], league)
        _CUR[0], _CUR[1] = p0, p1
        # The first scenario records the shield-independent opening; the
        # others start from it (simulate's `opening`, identical results).
        opening = {}
        for k, (s0, s1) in enumerate(SCENARIOS):
            p0.reset_for_battle(s0, opponent=p1)
            p1.reset_for_battle(s1, opponent=p0)
            _U1[0] = _U1[1] = 0
            r = B.simulate(p0, p1, charged_policy_0=pol[0],
                           charged_policy_1=pol[1], opening=opening)
            score[j, k] = (r.pvpoke_score(0), r.pvpoke_score(1))
            winner[j, k] = 2 if r.winner is None else r.winner
            u1[j, k] = (min(_U1[0], 255), min(_U1[1], 255))
            bits = 0
            for s, p in enumerate((p0, p1)):
                if (r.hp_remaining[s] <= 0 and r.energy_remaining[s]
                        >= min(m['energy'] for m in p.charged_moves)):
                    bits |= 1 << s
            hold[j, k] = bits
    _CUR[0] = _CUR[1] = None
    return ci, i, score, winner, u1, hold


def _run_tasks(tasks, roster, league, bait, workers):
    """Yield _row results; workers == 0 runs in this process."""
    if workers == 0:
        _W.update(roster=roster, league=league, bait=bait)
        with u1_counter():
            for t in tasks:
                yield _row(t)
        return
    ctx = multiprocessing.get_context('spawn')
    with ctx.Pool(workers, initializer=_winit,
                  initargs=(roster, league, bait)) as pool:
        yield from pool.imap_unordered(_row, tasks)


# ---------------------------------------------------------------- cells file
def empty_cells(n):
    c = len(CONFIGS)
    return {'score': np.zeros((c, n, n, 9, 2), np.int16),
            'winner': np.zeros((c, n, n, 9), np.int8),
            'u1': np.zeros((c, n, n, 9, 2), np.uint8),
            'hold': np.zeros((c, n, n, 9), np.uint8),
            'done': np.zeros((c, n), bool)}


def write_cells(path, meta, cells):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + '.tmp.npz')
    np.savez_compressed(tmp, meta=np.array(json.dumps(meta, sort_keys=True)),
                        **cells)
    os.replace(tmp, path)


def read_cells(path):
    with np.load(path) as z:
        meta = json.loads(str(z['meta']))
        cells = {k: z[k] for k in ('score', 'winner', 'u1', 'hold', 'done')}
    return meta, cells


def stamp_problems(have, want, keys):
    return [f'{k} {have.get(k)!r}, expected {want.get(k)!r}'
            for k in keys if have.get(k) != want.get(k)]


def grid_paths(out_dir, pool, bait):
    stem = Path(out_dir) / f'{pool}_{bait_tag(bait)}'
    return stem.with_suffix('.npz'), stem.with_suffix('.json')


# ---------------------------------------------------------------- run
def run_grid(pool, bait, *, top=TOP, workers=WORKERS, out_dir=OUT_DIR,
             restart=False, only=None):
    """Simulate (or finish) one league x bait grid; return the JSON path."""
    roster = build_roster(pool, top, only)
    league = POOLS[pool][0]
    want = stamps(pool, bait, roster)
    npz, js = grid_paths(out_dir, pool, bait)
    n = len(roster)
    if npz.exists() and not restart:
        meta, cells = read_cells(npz)
        probs = stamp_problems(meta, want, RESUME_STAMPS)
        if probs:
            raise GridStampError(
                f'{npz} refused: ' + '; '.join(probs)
                + '. Delete it or pass --restart.')
    else:
        cells = empty_cells(n)
    meta = dict(want, roster_entries=roster)
    tasks = [(ci, i) for ci in range(len(CONFIGS)) for i in range(n)
             if not cells['done'][ci, i]]
    log.info('%s bait %s: %d players, %d of %d rows to simulate '
             '(%d battles), %d workers', pool, bait_tag(bait), n,
             len(tasks), cells['done'].size, len(tasks) * n * 9, workers)
    t0 = last = time.time()
    for k, (ci, i, sc, w, u, h) in enumerate(
            _run_tasks(tasks, roster, league, bait, workers), 1):
        cells['score'][ci, i] = sc
        cells['winner'][ci, i] = w
        cells['u1'][ci, i] = u
        cells['hold'][ci, i] = h
        cells['done'][ci, i] = True
        if time.time() - last >= SAVE_EVERY_S:
            write_cells(npz, meta, cells)
            last = time.time()
            el = last - t0
            log.info('%s bait %s: %d of %d rows, %.0f s, %.0f battles/s',
                     pool, bait_tag(bait), k, len(tasks), el,
                     k * n * 9 / el)
    write_cells(npz, meta, cells)
    if tasks:
        el = time.time() - t0
        log.info('%s bait %s: %d battles in %.0f s (%.0f battles/s)', pool,
                 bait_tag(bait), len(tasks) * n * 9, el,
                 len(tasks) * n * 9 / max(el, 1e-9))
    out = dict(want, roster_entries=roster, cells_file=npz.name,
               cells_sha256=hashlib.sha256(npz.read_bytes()).hexdigest(),
               **summarize(cells, roster))
    tmp = js.with_name(js.stem + '.tmp.json')
    tmp.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    os.replace(tmp, js)
    return js


def load_grid(json_path, *, engine=None, gamemaster=None):
    """(meta, cells) of a finished grid, or GridStampError when its engine
    or gamemaster stamp differs from ``engine`` / ``gamemaster`` (default:
    today's) or its cells file is not the one it was summarized from."""
    import sweep_cache
    json_path = Path(json_path)
    meta = json.loads(json_path.read_text())
    want = {'engine': engine or sweep_cache.engine_hash(),
            'gamemaster': gamemaster or sweep_cache.gamemaster_hash(),
            'version': VERSION}
    probs = stamp_problems(meta, want, ('version', 'engine', 'gamemaster'))
    npz = json_path.with_name(meta['cells_file'])
    if not npz.exists():
        probs.append(f'cells file {npz} missing')
    elif hashlib.sha256(npz.read_bytes()).hexdigest() != meta['cells_sha256']:
        probs.append(f'cells file {npz} changed since the summary')
    if probs:
        raise GridStampError(f'{json_path} refused: ' + '; '.join(probs))
    _m, cells = read_cells(npz)
    if not cells['done'].all():
        raise GridStampError(f'{json_path} refused: unfinished cells file')
    return meta, cells


# ---------------------------------------------------------------- summary
def compare(a_s0, b_s0, a_w, b_w, mask):
    """Side-0 counts of config b against baseline a over ``mask``."""
    d = b_s0.astype(np.int32) - a_s0.astype(np.int32)
    ch = (d != 0) & mask
    dv = d[ch]
    oa = np.where(a_w == 0, 'W', np.where(a_w == 1, 'L', 'T'))
    ob = np.where(b_w == 0, 'W', np.where(b_w == 1, 'L', 'T'))
    trans = {f'{x}->{y}': int(((oa == x) & (ob == y) & mask).sum())
             for x in 'WLT' for y in 'WLT' if x != y}
    return dict(
        cells=int(mask.sum()), changed=int(ch.sum()),
        better=int((dv > 0).sum()), worse=int((dv < 0).sum()),
        mean_change=float(dv.mean()) if dv.size else 0.0,
        median_change=float(np.median(dv)) if dv.size else 0.0,
        points_gained=int(dv[dv > 0].sum()),
        points_lost=int(-dv[dv < 0].sum()),
        wins_gained=trans['L->W'] + trans['T->W'],
        wins_lost=trans['W->L'] + trans['W->T'],
        winner_changed=int(((a_w != b_w) & mask).sum()), trans=trans)


def _examples(roster, d, mask, worst):
    flat = np.where(mask, d, 0).ravel()
    order = np.argsort(flat if worst else -flat, kind='stable')
    out = []
    for f in order[:N_EXAMPLES]:
        if flat[f] == 0 or (flat[f] > 0) == worst:
            break
        i, j, k = (int(x) for x in np.unravel_index(f, d.shape))
        out.append(dict(i=i, j=j, k=k, shields=list(SCENARIOS[k]),
                        sid0=roster[i]['sid'], sid1=roster[j]['sid'],
                        delta=int(flat[f])))
    return out


def summarize(cells, roster):
    """The counts the strategy page reads, all from ``cells``."""
    n = len(roster)
    shape = (n, n, 9)
    cram = np.array([e['cramorant'] for e in roster])
    mega = np.array([e['mega'] for e in roster])
    masks = {
        'all': np.ones(shape, bool),
        'excl_cramorant': np.broadcast_to(
            ~(cram[:, None] | cram[None, :])[..., None], shape),
        'mega_adopter': np.broadcast_to(mega[:, None, None], shape),
        'vs_mega': np.broadcast_to(mega[None, :, None], shape),
    }
    opp_sh = np.array([s1 for _s0, s1 in SCENARIOS])
    s0 = cells['score'][..., 0]
    w = cells['winner']
    ix = {c: i for i, c in enumerate(CONFIGS)}
    views, by_sh, examples = {}, {}, {}
    for b, a in VIEWS:
        name = f'{b}_vs_{a}'
        ia, ib = ix[a], ix[b]
        views[name] = {m: compare(s0[ia], s0[ib], w[ia], w[ib], mk)
                       for m, mk in masks.items()}
        d = s0[ib].astype(np.int32) - s0[ia].astype(np.int32)
        by_sh[name] = {}
        for s1 in range(3):
            dv = d[..., opp_sh == s1]
            dv = dv[dv != 0]
            by_sh[name][str(s1)] = dict(
                changed=int(dv.size),
                median_change=float(np.median(dv)) if dv.size else 0.0)
        examples[name] = {
            'worst': _examples(roster, d, masks['excl_cramorant'], True),
            'best': _examples(roster, d, masks['excl_cramorant'], False)}
    counters = {}
    for c in CONFIGS:
        u1 = cells['u1'][ix[c]].astype(np.int64)
        hold = cells['hold'][ix[c]]
        counters[c] = dict(
            battles=int(np.prod(shape)),
            u1_throws=[int(u1[..., s].sum()) for s in (0, 1)],
            u1_battles=[int((u1[..., s] > 0).sum()) for s in (0, 1)],
            fainted_holding=[int(((hold >> s) & 1).sum()) for s in (0, 1)])
    return dict(n=n, n_mega=int(mega.sum()), n_cramorant=int(cram.sum()),
                views=views, by_opp_shields=by_sh, counters=counters,
                examples=examples)


# ---------------------------------------------------------------- timing
def time_sample(pool, bait, k, *, top=TOP, workers=WORKERS):
    """Battles per second on ``k`` evenly spaced rows per config of the
    real roster (nothing written); returns (battles, seconds, n)."""
    roster = build_roster(pool, top)
    n = len(roster)
    rows = sorted({int(x) for x in np.linspace(0, n - 1, k)})
    tasks = [(ci, i) for ci in range(len(CONFIGS)) for i in rows]
    t0 = time.time()
    for _ in _run_tasks(tasks, roster, POOLS[pool][0], bait, workers):
        pass
    return len(tasks) * n * 9, time.time() - t0, n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--league', nargs='+', choices=list(POOLS),
                    default=list(POOLS))
    ap.add_argument('--bait', nargs='+', choices=['on', 'off'],
                    default=['on', 'off'])
    ap.add_argument('--top', type=int, default=TOP)
    ap.add_argument('--workers', type=int, default=WORKERS)
    ap.add_argument('--out-dir', type=Path, default=OUT_DIR)
    ap.add_argument('--restart', action='store_true',
                    help='discard an existing cells file instead of resuming')
    ap.add_argument('--time-sample', type=int, metavar='K',
                    help='time K rows per config per grid; write nothing')
    args = ap.parse_args(argv)
    if not 0 <= args.workers <= (os.cpu_count() or 1):
        ap.error(f'--workers must be 0..{os.cpu_count()}')
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(message)s', datefmt='%H:%M:%S')
    for pool in args.league:
        for b in args.bait:
            bait = b == 'on'
            if args.time_sample:
                nb, s, n = time_sample(pool, bait, args.time_sample,
                                       top=args.top, workers=args.workers)
                full = len(CONFIGS) * n * n * 9
                log.info('%s bait %s: %d battles in %.1f s = %.0f battles/s '
                         'at %d workers; full grid %d battles ~ %.1f min',
                         pool, b, nb, s, nb / s, args.workers, full,
                         full / (nb / s) / 60)
                continue
            js = run_grid(pool, bait, top=args.top, workers=args.workers,
                          out_dir=args.out_dir, restart=args.restart)
            log.info('wrote %s', js)


if __name__ == '__main__':
    main()
