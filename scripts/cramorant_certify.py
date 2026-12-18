#!/usr/bin/env python
"""Certify the PoGoDives Cramorant strategy sheet against the strict bar,
at FULL resolution, from the rendered dive pages' score tensors.

The bar (D6, PLAN2 C2; record version 2): for EVERY start scenario, in
EVERY slice = (league x moveset page x opponent-IV mode x bait mode x
level cap), "SS" (sheet + U1: pogodives_dp on both seats, the page's
strat tier) must be >= 0 on BOTH mean rating delta and net win flips
versus "US" (U1 alone for Cramorant: strat_u1_dp, against the same
pogodives_dp opponent). A slice-scenario is a "cell"; no negative cell
ships. The sheet is certified for its marginal value over U1, with the
opponent playing the strat as it does on the page. Version 1 of the bar
(2026-08-25 to 2026-12-16) compared the strat tensor with the PvPoke
tensor; that comparison (SS vs PP, the page's toggle view) is now only
reported, never gated: on both-seat pages it mixes the sheet with the
opponent's own U1.

Where the data comes from:

- PP and SS: the page tensors (every Cramorant page embeds both tiers,
  both opp-IV modes, both baits and both caps). SS is read only from a
  page whose DATA.stratSeats is 'both' (a focal-only strat tensor is not
  SS); before the bake, an artifact simulated with --with-ss stands in.
- US (and SP / UP, see SP_UP): a stamped artifact,
  ``ARTIFACT_DIR/<league>/<moveset>.npz``, simulated by
  ``--simulate-us --stride N`` (resumable; it reads only the page's DATA).
  Its stamps (engine hash, gamemaster stamp, page fingerprint = moveset,
  pool, opponent specs and IVs, focal IV grid; stride) must match today's,
  or the certifier refuses and prints the command. It never starts a
  multi-hour simulation on its own.

Also reported, per cell: the per-opponent offenders, a top-100
stat-product lens, SS vs PP (the toggle view), SP vs UP (the sheet over
U1 against PvPoke-playing opponents; gated only if SP_UP == 'gate'), and
an identity check that replaces the old exemption check: in the scenarios
the sheet maps to None and in the mirror column (the sheet is off against
a Cramorant), SS must equal US cell for cell.

    python scripts/cramorant_certify.py --simulate-us --stride N
        [--with-ss] [--workers W] [--league both] [--artifact-dir DIR]
    python scripts/cramorant_certify.py --check-artifact
    python scripts/cramorant_certify.py [--website DIR] [--league both]
        [--out JSON] [--selftest N] [--artifact-dir DIR]

--selftest N re-simulates, per page, one cell in every opponent column
plus N random cells, through the production policies (sweep.tier_policies
for PP / SS, strat_u1_dp for US), caps 50 and 51, and asserts integer
equality with the tensor and the artifact.
Exit code 1 if any cell fails the bar or the identity check.

PUBLISH GUARD: --out also records every certified page as
"<league>/<file>" -> the page's sha256, moveset, SS source and artifact
sha256, plus the bar version, stride, engine hash and gamemaster stamp.
--check-record JSON then certifies NOTHING; it re-globs the rendered pages
and exits 1 unless the record is this bar's version at stride 1 with SS
read from the pages, every current page has an entry with the SAME
sha256, and the record is clean (0 bar failures, 0 identity violations,
0 selftest mismatches).

    python scripts/cramorant_certify.py --out REC.json [--selftest N]
    python scripts/cramorant_certify.py --check-record REC.json
"""
from __future__ import annotations

import argparse
import functools
import glob
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

SCENARIOS = ['0v0', '0v1', '0v2', '1v0', '1v1', '1v2', '2v0', '2v1', '2v2']
OPP_IV_MODES = ('pvpoke', 'rank1')
BAITS = (('bait', ''), ('nobait', ':nobait'))
CAPS = (('50', ''), ('51', '@51'))
TOP_SP = 100

# The bar's identity (PLAN2 C2). --check-record refuses any other version.
BAR = 'sheet+U1 vs U1, both seats'
RECORD_VERSION = 2
ARTIFACT_VERSION = 1
ARTIFACT_DIR = REPO / 'userdata' / 'certify' / 'u1only'
# SP vs UP (the sheet over U1 with the opponent on pvpoke_dp). Owner
# decision O6: 'off' (PLAN2 recommended 'report'). 'off' = not simulated;
# 'report' = simulated into the artifact and printed, never gated;
# 'gate' = a negative SP-vs-UP cell also fails the bar. 'off' is the
# cheap setting: SP and UP are two of the artifact's three configs.
SP_UP = 'off'
# Slices in artifact order: unit = (mode, bait) = one task per opponent,
# which sims both caps (a cap-51 focal at the cap-50 level is reused).
UNITS = [(mode, bait, bsuf) for mode in OPP_IV_MODES for bait, bsuf in BAITS]
SLICES = [(mode, bait, bsuf, cap, csuf) for mode, bait, bsuf in UNITS
          for cap, csuf in CAPS]
SAVE_EVERY_S = 300


def load_page(path):
    """(data, {key: np.ndarray[4096*9*n_opp] uint16}) from a dive page."""
    html = Path(path).read_text()
    m = re.search(r'<script>var DATA = (\{.*?\});\nvar SCORES_GZ = (\{.*?\});\n',
                  html, re.S)
    if not m:
        raise SystemExit(f'{path}: no DATA/SCORES_GZ block')
    from deep_dive_lib import score_pack
    # Through the shared decoder: a two-tier page may ship its PvPoke-tier
    # grids as sparse deltas over the strat (PLAN2 P4).
    return json.loads(m.group(1)), score_pack.decode_grids(
        json.loads(m.group(2)))


def species_from_link(link):
    """(speciesName, is_shadow) for a dive-page oppLink, via its PvPoke
    speciesId -- robust to moveset-variant display names such as
    'Thievul (Sucker Punch / Night Slash+Icy Wind)'."""
    from gopvpsim.data import load_gamemaster
    sid = link['id']
    shadow = sid.endswith('_shadow')
    if shadow:
        sid = sid[:-len('_shadow')]
    by_id = species_from_link._by_id
    if by_id is None:
        by_id = species_from_link._by_id = {
            p['speciesId']: p['speciesName'] for p in load_gamemaster()['pokemon']}
    return by_id[sid], shadow


species_from_link._by_id = None


# Focal IV indices at which a reconstructed (link-less, spec-less) opponent
# is re-simmed against the page's plain-PvPoke tensor, every scenario.
GUARD_IVS = (0, 2047, 4095)
_GUARDED = set()


class PageOpponentError(RuntimeError):
    """A page opponent cannot be rebuilt soundly. An Exception, not
    SystemExit: statfx_lab builds opponents inside Pool workers, and
    multiprocessing.pool.worker only forwards Exception (a SystemExit
    kills the worker and the run hangs)."""


def page_opponent_spec(data, league, mode, oi, tensors=None):
    """(species, shadow, fast, charged, ivs) of page opponent ``oi`` at
    opponent-IV ``mode``, as the bake simmed it (PLAN2 C1, the lab's
    make_opp port). Sources, first hit wins:

    1. ``DATA.oppSpecs`` (two-tier pages from PLAN2 P1 on);
    2. ``DATA.oppLinks`` (None for a one-charged-move opponent);
    3. rebuilt from the display name the way the bake builds it:
       ``parse_opponent_spec`` + ``get_default_moveset`` +
       ``resolve_opp_ivs``. Only this path is guarded: on first use per
       (page, opponent, mode) it re-sims the opponent's plain-PvPoke column
       at GUARD_IVS x every scenario against ``tensors`` and raises
       PageOpponentError, naming the opponent, on any difference (or when
       ``tensors`` is None).
    """
    from deep_dive_rendering import parse_mode
    base = parse_mode(mode)[0]
    specs = data.get('oppSpecs')
    spec = specs[oi] if specs else None
    if spec and spec.get('fast'):
        return (spec['species'], spec['shadow'], spec['fast'],
                list(spec['charged']), tuple(spec['byOppIv'][base]['ivs']))
    link = data['oppLinks'][oi]
    if link is not None:
        mv = link['moves'].split('-')
        clean, shadow = species_from_link(link)
        return clean, shadow, mv[0], mv[1:], tuple(link['byMode'][mode]['ivs'])
    from deep_dive_lib.opponents import parse_opponent_spec, resolve_opp_ivs
    from gopvpsim.data import get_default_moveset
    name = data['opponents'][oi]
    clean, variant, shadow = parse_opponent_spec(name)
    if variant is not None:
        raise PageOpponentError(f'{name}: opponent variant {variant!r} '
                                f'cannot be rebuilt without the page oppSpecs')
    fast, charged = get_default_moveset(clean, league=league, shadow=shadow)
    spec = (clean, shadow, fast, list(charged),
            tuple(resolve_opp_ivs(clean, league, shadow, base)))
    key = (league, data['species'], data['movesets'][0]['label'], name, base)
    if key not in _GUARDED:
        _guard_opponent(data, league, base, oi, spec, tensors)
        _GUARDED.add(key)
    return spec


def _guard_opponent(data, league, base, oi, spec, tensors):
    """Raise PageOpponentError unless ``spec`` reproduces the page's
    plain-PvPoke tensor ``0_<base>`` at GUARD_IVS x every scenario."""
    from gopvpsim.battle import pvpoke_dp, simulate
    from cramorant_policy_lab import make_bp
    name = data['opponents'][oi]
    key = f'0_{base}'
    if tensors is None or key not in tensors:
        raise PageOpponentError(f'{name}: no oppLinks/oppSpecs entry; '
                                f'rebuilding it needs the page tensor {key} '
                                f'to check against')
    pv = tensors[key].reshape(4096, 9, len(data['opponents']))
    ms = data['movesets'][0]
    focal_shadow = (data.get('focalLink') or {}).get('id', '').endswith('_shadow')
    opp = make_bp(spec[0], league, spec[1], spec[2], spec[3], ivs=spec[4])
    bad = []
    for iv in GUARD_IVS:
        me = make_bp(data['species'], league, focal_shadow, ms['fast'],
                     ms['charged'],
                     ivs=(data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]))
        for si in range(9):
            me.reset_for_battle(si // 3, opp)
            opp.reset_for_battle(si % 3, me)
            got = simulate(me, opp, charged_policy_0=pvpoke_dp,
                           charged_policy_1=pvpoke_dp).pvpoke_score(0)
            if got != int(pv[iv, si, oi]):
                bad.append((iv, SCENARIOS[si], int(pv[iv, si, oi]), got))
    if bad:
        raise PageOpponentError(f'{name} ({base}): rebuilt opponent does '
                                f'not match the page tensor {key} at {bad}')


def page_opponent(data, league, mode, oi, tensors=None):
    """Page opponent ``oi`` as a BattlePokemon (``page_opponent_spec``)."""
    from cramorant_policy_lab import make_bp
    s = page_opponent_spec(data, league, mode, oi, tensors)
    return make_bp(s[0], league, s[1], s[2], s[3], ivs=s[4])


def exempt_scenarios():
    """Start scenarios the shipped sheet maps to None (plain PvPoke)."""
    from gopvpsim.battle import _POGODIVES_SHEET
    return {f'{a}v{b}' for (a, b), row in _POGODIVES_SHEET.items()
            if row is None}


def cell_stats(pv, pg, n_opp, si, iv_mask=None):
    """Bar metrics for one scenario, ``pg`` over ``pv``: [n_iv, 9, n_opp]
    views (n_iv = 4096, or the artifact's stride sample)."""
    a = pv[:, si, :]
    b = pg[:, si, :]
    if iv_mask is not None:
        a, b = a[iv_mask], b[iv_mask]
    a = a.astype(np.int32)
    b = b.astype(np.int32)
    gained = int(((a < 500) & (b >= 500)).sum())
    lost = int(((a >= 500) & (b < 500)).sum())
    return {'net': gained - lost, 'gained': gained, 'lost': lost,
            'mean': float((b - a).mean()),
            'changed': int((a != b).sum()),
            'cells': int(a.size)}


def per_opponent(pv, pg, opponents, si):
    a = pv[:, si, :].astype(np.int32)
    b = pg[:, si, :].astype(np.int32)
    out = []
    for oi, name in enumerate(opponents):
        x, y = a[:, oi], b[:, oi]
        net = int(((x < 500) & (y >= 500)).sum()) - int(((x >= 500) & (y < 500)).sum())
        mean = float((y - x).mean())
        if net < 0 or mean < 0:
            out.append({'opp': name, 'net': net, 'mean': round(mean, 3)})
    return sorted(out, key=lambda d: (d['net'], d['mean']))


# ---------------------------------------------------------------------------
# Policy configs: focal x opponent charged policy
# ---------------------------------------------------------------------------

def config_policies(config, bait):
    """(focal, opponent) charged policies of a two-letter config.

    PP and SS are the bake's own tiers (``sweep.tier_policies``). The
    others are certifier-only: U = ``strat_u1_dp`` (U1, sheet off),
    S = ``pogodives_dp``, P = ``pvpoke_dp``; the opponent always baits.
    US is the bar's baseline; SP / UP are the SP_UP report."""
    from gopvpsim.battle import pogodives_dp, pvpoke_dp, strat_u1_dp
    from deep_dive_lib.sweep import tier_policies
    focal_bait = bait == 'bait'
    if config in ('PP', 'SS'):
        return tier_policies('pvpoke' if config == 'PP' else 'pogodives',
                             focal_bait)
    pol = {'U': strat_u1_dp, 'S': pogodives_dp, 'P': pvpoke_dp}
    focal = pol[config[0]]
    if not focal_bait:
        focal = functools.partial(focal, bait_shields=False)
    return focal, pol[config[1]]


def sim_cell(focal, opp, si, policies):
    """Focal's PvPoke score for one start scenario under ``policies``."""
    from gopvpsim.battle import simulate
    focal.reset_for_battle(si // 3, opp)
    opp.reset_for_battle(si % 3, focal)
    return simulate(focal, opp, charged_policy_0=policies[0],
                    charged_policy_1=policies[1]).pvpoke_score(0)


def focal_bp(data, league, iv, cap):
    """The page's focal at IV index ``iv`` and level cap ``cap`` ('50' /
    '51'), built as the bake builds it (cramorant_mini_sweep.make_focal)."""
    from cramorant_mini_sweep import make_focal
    ms = data['movesets'][0]
    return make_focal(league, ms['fast'], ms['charged'],
                      (data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]),
                      int(cap))


def artifact_configs(with_ss=False):
    """Configs an artifact holds: US, plus SP / UP unless SP_UP is 'off',
    plus SS before the bake (``--with-ss``)."""
    return (('US',) + (('SP', 'UP') if SP_UP != 'off' else ())
            + (('SS',) if with_ss else ()))


# ---------------------------------------------------------------------------
# The stamped US artifact
# ---------------------------------------------------------------------------

def _focal_shadow(data):
    return (data.get('focalLink') or {}).get('id', '').endswith('_shadow')


def page_fingerprint(data, league, tensors=None):
    """Hash of everything on a page that decides its sims: focal species,
    moveset and IV grid; every opponent's name, species, moveset and IVs
    per opponent-IV mode (``page_opponent_spec``, so a page with
    ``oppSpecs`` and one with only ``oppLinks`` agree when they describe
    the same battles)."""
    ms = data['movesets'][0]
    opps = []
    for oi, name in enumerate(data['opponents']):
        by = {}
        for mode in OPP_IV_MODES:
            sp = page_opponent_spec(data, league, mode, oi, tensors)
            by[mode] = [sp[0], bool(sp[1]), sp[2], list(sp[3]),
                        [int(x) for x in sp[4]]]
        opps.append([name, by])
    fp = {'species': data['species'], 'shadow': _focal_shadow(data),
          'fast': ms['fast'], 'charged': list(ms['charged']),
          'ivs': [list(data['ivA']), list(data['ivD']), list(data['ivS'])],
          'opponents': opps}
    return hashlib.sha256(json.dumps(fp, sort_keys=True).encode()).hexdigest()[:16]


def artifact_path(artifact_dir, league, data):
    """``<artifact_dir>/<league>/<fast>_<charged...>.npz``: named by
    moveset, not by page file, so a moveset that moves page slot keeps it."""
    ms = data['movesets'][0]
    name = '_'.join([ms['fast'], *ms['charged']]).lower()
    return Path(artifact_dir) / league / f'{name}.npz'


def artifact_stamps(data, league, tensors, stride):
    """The stamps an artifact for this page must carry today."""
    import sweep_cache
    return {'version': ARTIFACT_VERSION,
            'engine': sweep_cache.engine_hash(),
            'gamemaster': sweep_cache.gamemaster_hash(),
            'fingerprint': page_fingerprint(data, league, tensors),
            'stride': stride, 'league': league,
            'moveset': data['movesets'][0]['label'],
            'n_opp': len(data['opponents'])}


def read_artifact(path):
    """(stamps, {config: uint16[len(SLICES), n_iv, 9, n_opp]}, done)."""
    with np.load(path) as z:
        meta = json.loads(str(z['meta']))
        arrays = {c: z[c] for c in meta['configs']}
        done = z['done']
    return meta, arrays, done


def write_artifact(path, meta, arrays, done):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + '.tmp.npz')
    np.savez_compressed(tmp, meta=np.array(json.dumps(meta, sort_keys=True)),
                        done=done, **arrays)
    os.replace(tmp, path)


def stamp_problems(have, want):
    """Stamp fields of an artifact (``have``) that differ from today's
    (``want``); ``want['stride'] = None`` accepts any stride."""
    out = []
    for k in ('version', 'engine', 'gamemaster', 'fingerprint', 'league',
              'n_opp', 'stride'):
        if k == 'stride' and want.get(k) is None:
            continue
        if have.get(k) != want.get(k):
            out.append(f'{k} {have.get(k)!r}, expected {want.get(k)!r}')
    return out


def simulate_command(league, stride=1, artifact_dir=None, with_ss=False):
    cmd = (f'python scripts/cramorant_certify.py --simulate-us --stride '
           f'{stride} --league {league}')
    if with_ss:
        cmd += ' --with-ss'
    if artifact_dir is not None and Path(artifact_dir) != ARTIFACT_DIR:
        cmd += f' --artifact-dir {artifact_dir}'
    return cmd


class ArtifactError(RuntimeError):
    """The US artifact for a page is missing, unfinished or mis-stamped."""


def load_artifact(data, league, tensors, artifact_dir, need=('US',)):
    """(stamps, arrays) of the page's artifact, or ArtifactError naming
    every problem and the command that makes a good one."""
    path = artifact_path(artifact_dir, league, data)
    page = f'{league} {data["movesets"][0]["label"]}'
    if not path.exists():
        raise ArtifactError(f'{page}: no US artifact at {path}; make it with: '
                            + simulate_command(league, 1, artifact_dir))
    meta, arrays, done = read_artifact(path)
    probs = stamp_problems(meta, artifact_stamps(data, league, tensors, None))
    if not done.all():
        probs.append(f'unfinished: {int((~done).sum())} of {done.size} '
                     f'units not simulated (re-run the command to resume)')
    missing = [c for c in need if c not in arrays]
    if missing:
        probs.append(f'configs {missing} not in the artifact')
    if probs:
        raise ArtifactError(
            f'{page}: artifact {path} refused: ' + '; '.join(probs)
            + '. Make a fresh one (delete the file first) with: '
            + simulate_command(league, meta.get('stride', 1), artifact_dir,
                               'SS' in missing))
    meta['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    return meta, arrays


def _sim_unit(task):
    """Pool worker: one (unit, opponent) of a page -> {config:
    uint16[len(CAPS), n_iv, 9]}. Both caps of one focal IV are simmed
    together; a cap-51 focal at the same level as its cap-50 twin is the
    same Pokemon (opponents stay at the page level), so it is copied.

    With both US and SS (US first, as artifact_configs orders them), each
    US sim runs under battle._TIER_PROBE watching the focal seat only: US
    and SS differ only in the focal's sheet flag (U1 is on and the
    opponent plays pogodives_dp in both), so a scenario whose probe stays
    False is, decision for decision, the SS battle, and its US score is
    copied into SS; only the flagged scenarios are simmed again. The count
    returned is the cells filled (simmed, or SS copied from US); cap-51
    cells copied from cap 50 are not counted."""
    from gopvpsim import battle as _battle
    from gopvpsim.pokemon import Pokemon
    from cramorant_mini_sweep import make_focal
    from cramorant_policy_lab import make_bp
    key, league, fast, charged, ivs, spec, bait, configs = task
    opp = make_bp(spec[0], league, spec[1], spec[2], list(spec[3]),
                  ivs=tuple(spec[4]))
    pols = {c: config_policies(c, bait) for c in configs}
    out = {c: np.zeros((len(CAPS), len(ivs), 9), dtype='<u2') for c in configs}
    share = ('SS' in configs and 'US' in configs
             and configs.index('US') < configs.index('SS'))
    n = 0
    for j, iv in enumerate(ivs):
        levels = [Pokemon.at_best_level('Cramorant', *iv, league=league,
                                        max_level=float(cap)).level
                  for cap, _ in CAPS]
        for ci, (cap, _) in enumerate(CAPS):
            if ci and levels[ci] == levels[0]:
                for c in configs:
                    out[c][ci, j] = out[c][0, j]
                continue
            focal = make_focal(league, fast, charged, iv, int(cap))
            parted = [True] * 9
            for c in configs:
                for si in range(9):
                    if c == 'SS' and share and not parted[si]:
                        out[c][ci, j, si] = out['US'][ci, j, si]
                        n += 1
                        continue
                    if c == 'US' and share:
                        probe = [(focal,), False]
                        _battle._TIER_PROBE = probe
                        try:
                            out[c][ci, j, si] = sim_cell(focal, opp, si,
                                                         pols[c])
                        finally:
                            _battle._TIER_PROBE = None
                        parted[si] = probe[1]
                    else:
                        out[c][ci, j, si] = sim_cell(focal, opp, si, pols[c])
                    n += 1
    return key, out, n


def simulate_page(path, league, artifact_dir, stride, configs, pool):
    """Make (or resume) the page's artifact at ``stride``. Returns the
    number of cells filled (see _sim_unit). Refuses to touch an artifact
    with other stamps."""
    data, tensors = load_page(path)
    want = artifact_stamps(data, league, tensors, stride)
    apath = artifact_path(artifact_dir, league, data)
    n_opp = len(data['opponents'])
    idx = list(range(0, 4096, stride))
    if apath.exists():
        meta, arrays, done = read_artifact(apath)
        probs = stamp_problems(meta, want)
        if probs or tuple(meta['configs']) != tuple(configs):
            raise SystemExit(f'{apath}: existing artifact has other stamps or '
                             f'configs ({"; ".join(probs) or meta["configs"]}); '
                             f'delete it to start over')
        arrays = {c: arrays[c].copy() for c in configs}
        done = done.copy()
    else:
        meta = {**want, 'configs': list(configs)}
        arrays = {c: np.zeros((len(SLICES), len(idx), 9, n_opp), dtype='<u2')
                  for c in configs}
        done = np.zeros((len(UNITS), n_opp), dtype=bool)
    ms = data['movesets'][0]
    ivs = [(data['ivA'][i], data['ivD'][i], data['ivS'][i]) for i in idx]
    tasks = [((ui, oi), league, ms['fast'], list(ms['charged']), ivs,
              page_opponent_spec(data, league, mode, oi, tensors), bait,
              tuple(configs))
             for ui, (mode, bait, _b) in enumerate(UNITS)
             for oi in range(n_opp) if not done[ui, oi]]
    print(f'  {league} {ms["label"]}: {len(tasks)} of {done.size} units to '
          f'simulate at stride {stride} -> {apath}', flush=True)
    n_sims, last = 0, time.time()
    for (ui, oi), out, n in pool.imap_unordered(_sim_unit, tasks):
        for ci in range(len(CAPS)):
            for c in configs:
                arrays[c][ui * len(CAPS) + ci, :, :, oi] = out[c][ci]
        done[ui, oi] = True
        n_sims += n
        if time.time() - last > SAVE_EVERY_S:
            write_artifact(apath, meta, arrays, done)
            last = time.time()
    write_artifact(apath, meta, arrays, done)
    return n_sims


# ---------------------------------------------------------------------------
# The bar
# ---------------------------------------------------------------------------

def mirror_columns(data, league, tensors=None):
    """Opponent indices the sheet is off against (the engine's own
    predicate: a Cramorant, any form)."""
    from gopvpsim.battle import _base_species_id
    return [oi for oi in range(len(data['opponents']))
            if _base_species_id(page_opponent(data, league, 'pvpoke', oi,
                                              tensors)) == 'cramorant']


def page_ss(data, tensors, art, s, key, idx):
    """SS for slice ``s`` on the stride sample: the page tensor on a
    both-seat page, else the artifact's pre-bake SS, else refuse."""
    if data.get('stratSeats') == 'both':
        return tensors[key].reshape(4096, 9, -1)[idx], 'page'
    if 'SS' in art:
        return art['SS'][s], 'artifact'
    raise SystemExit(f'{data["species"]} {data["movesets"][0]["label"]}: '
                     f'the page has no both-seat strat tier (DATA.stratSeats '
                     f'!= "both": its :pogodives tensors are focal-only) and '
                     f'the artifact has no SS; re-bake, or simulate with '
                     f'--with-ss')


def certify_page(path, league, exempt, artifact_dir=ARTIFACT_DIR):
    """(cells, page info) for one page: SS vs US per slice-scenario."""
    data, tensors = load_page(path)
    n_opp = len(data['opponents'])
    shape = (4096, 9, n_opp)
    ms = data['movesets'][0]['label']
    need = ('US', 'SP', 'UP') if SP_UP == 'gate' else ('US',)
    meta, art = load_artifact(data, league, tensors, artifact_dir, need)
    idx = np.arange(0, 4096, meta['stride'])
    top = np.asarray(data['spRanks'])[idx] <= TOP_SP
    mirror = mirror_columns(data, league, tensors)
    cells, sources = [], set()
    for s, (mode, bait, bsuf, cap, csuf) in enumerate(SLICES):
        kpp = f'0_{mode}{bsuf}{csuf}'
        kss = f'0_{mode}{bsuf}:pogodives{csuf}'
        if kpp not in tensors or kss not in tensors:
            raise SystemExit(f'{path}: missing tensor {kpp} / {kss}')
        pp = tensors[kpp].reshape(shape)[idx]
        ss, src = page_ss(data, tensors, art, s, kss, idx)
        sources.add(src)
        us = art['US'][s]
        for si, scen in enumerate(SCENARIOS):
            st = cell_stats(us, ss, n_opp, si)
            # A coarse stride may sample no top-100 IV: no lens, not 0.
            st_top = (cell_stats(us, ss, n_opp, si, top) if top.any()
                      else {'net': None, 'mean': None})
            tg = cell_stats(pp, ss, n_opp, si)
            cols = slice(None) if scen in exempt else mirror
            ident = int((ss[:, si, cols] != us[:, si, cols]).sum())
            cell = {
                'league': league, 'moveset': ms, 'page': Path(path).name,
                'opp_ivs': mode, 'bait': bait, 'cap': cap,
                'scenario': scen, **st,
                'top_sp_net': st_top['net'], 'top_sp_mean': st_top['mean'],
                'toggle_net': tg['net'], 'toggle_mean': tg['mean'],
                'exempt': scen in exempt, 'identity_diff': ident,
                'offenders': per_opponent(us, ss, data['opponents'], si),
            }
            sp_ok = True
            if SP_UP != 'off' and 'SP' in art and 'UP' in art:
                su = cell_stats(art['UP'][s], art['SP'][s], n_opp, si)
                cell['sp_up_net'], cell['sp_up_mean'] = su['net'], su['mean']
                sp_ok = su['net'] >= 0 and su['mean'] >= 0
            cell['bar_ok'] = (st['net'] >= 0 and st['mean'] >= 0
                              and (sp_ok or SP_UP != 'gate'))
            cell['exempt_ok'] = ident == 0
            cells.append(cell)
    info = {'stride': meta['stride'], 'ss_source': '+'.join(sorted(sources)),
            'artifact_sha256': meta['sha256'], 'engine': meta['engine'],
            'gamemaster': meta['gamemaster']}
    return cells, info


def selftest(path, league, n, artifact_dir=ARTIFACT_DIR, seed=0):
    """Re-sim one cell in every opponent column plus ``n`` random cells
    (random IV of the stride sample, scenario, opp-IV mode, bait, cap)
    and compare PP / SS with the page and every artifact config with the
    artifact. Returns the number of mismatching cells."""
    from cramorant_policy_lab import make_bp
    data, tensors = load_page(path)
    n_opp = len(data['opponents'])
    shape = (4096, 9, n_opp)
    meta, art = load_artifact(data, league, tensors, artifact_dir)
    idx = np.arange(0, 4096, meta['stride'])
    rng = np.random.default_rng(seed)
    draws = list(range(n_opp)) + [int(rng.integers(n_opp)) for _ in range(n)]
    bad = 0
    for oi in draws:
        j = int(rng.integers(len(idx)))
        iv = int(idx[j])
        si = int(rng.integers(9))
        s = int(rng.integers(len(SLICES)))
        mode, bait, bsuf, cap, csuf = SLICES[s]
        spec = page_opponent_spec(data, league, mode, oi, tensors)
        opp = make_bp(spec[0], league, spec[1], spec[2], spec[3], ivs=spec[4])
        focal = focal_bp(data, league, iv, cap)
        want, got = {}, {}
        if data.get('stratSeats') == 'both':
            want['SS'] = int(tensors[f'0_{mode}{bsuf}:pogodives{csuf}']
                             .reshape(shape)[iv, si, oi])
        want['PP'] = int(tensors[f'0_{mode}{bsuf}{csuf}'].reshape(shape)[iv, si, oi])
        for c, arr in art.items():
            want[f'{c}@artifact'] = int(arr[s, j, si, oi])
        for k in want:
            c = k.split('@')[0]
            if c not in got:
                got[c] = sim_cell(focal, opp, si, config_policies(c, bait))
        live = {k: got[k.split('@')[0]] for k in want}
        if live != want:
            bad += 1
            print(f'  SELFTEST MISMATCH {league} {data["movesets"][0]["label"]} '
                  f'iv={iv} {data["opponents"][oi]} {SCENARIOS[si]} '
                  f'{mode}/{bait}/@{cap}: stored {want} live {live}')
    print(f'  selftest {league} {Path(path).name}: {len(draws) - bad}/'
          f'{len(draws)} cells integer-exact (every opponent column drawn)')
    return bad


def page_key(path):
    """Record key for a rendered page: '<league>/<file name>'."""
    path = Path(path)
    league = path.parent.name.removeprefix('cramorant-').removesuffix('-league')
    return f'{league}/{path.name}'


def page_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _strat_seats(path):
    """DATA.stratSeats of a dive page, or None (also for a non-dive file)."""
    m = re.search(r'<script>var DATA = (\{.*?\});\n', Path(path).read_text(), re.S)
    return json.loads(m.group(1)).get('stratSeats') if m else None


def check_record(record, website, leagues):
    """Problems (list of strings; empty = pass) with publishing the pages
    currently rendered under ``website`` on the strength of ``record``."""
    probs = []
    # A record written before the bar moved (no record_version) still
    # certifies the exact focal-only pages it hashed: those pages have no
    # both-seat tier to hold to the new bar, and the sha256 check below
    # pins them byte for byte. Without this, nothing can be published
    # between the bar change and the first both-seat bake.
    legacy = 'record_version' not in record and 'bar' not in record
    if not legacy:
        if (record.get('record_version') != RECORD_VERSION
                or record.get('bar') != BAR):
            probs.append(f'record is bar {record.get("bar")!r} (version '
                         f'{record.get("record_version")}); the bar is {BAR!r} '
                         f'(version {RECORD_VERSION}): re-certify')
        if record.get('stride') != 1:
            probs.append(f'record stride is {record.get("stride")}; only a '
                         f'stride-1 record certifies a page for publishing')
    for k in ('bar_failures', 'exemption_violations', 'selftest_mismatches'):
        if record.get(k, 1):
            probs.append(f'record is not clean: {k} = {record.get(k)}')
    certified = record.get('pages')
    if not isinstance(certified, dict):
        return probs + ['record has no page hashes (written before the '
                        'publish guard); re-run the certifier with --out']
    n = 0
    for league in leagues:
        for p in sorted(glob.glob(f'{website}/cramorant-{league}-league/index*.html')):
            n += 1
            key = page_key(p)
            rec = certified.get(key)
            if rec is None:
                probs.append(f'{key}: rendered page has no certification entry')
            elif rec.get('sha256') != page_sha256(p):
                probs.append(f'{key}: page changed since it was certified')
            elif legacy:
                if _strat_seats(p) == 'both':
                    probs.append(f'{key}: both-seat page, but the record '
                                 f'predates the bar {BAR!r}: re-certify')
            elif rec.get('ss_source') != 'page':
                probs.append(f'{key}: certified on SS from '
                             f'{rec.get("ss_source")!r}, not the page')
    if n == 0:
        probs.append(f'no rendered cramorant pages under {website}')
    return probs


def _pages(website, league):
    pages = sorted(glob.glob(f'{website}/cramorant-{league}-league/index*.html'))
    if not pages:
        raise SystemExit(f'no rendered cramorant-{league}-league pages under {website}')
    return pages


def artifact_report(website, leagues, artifact_dir, stride1=True):
    """Problems with the US artifacts of every rendered page (the
    pre-launch check: a chain must not reach the certifier without them).
    ``stride1``: a stride other than 1 is a problem too."""
    probs = []
    for league in leagues:
        for p in _pages(website, league):
            data, tensors = load_page(p)
            try:
                meta, _a = load_artifact(data, league, tensors, artifact_dir)
            except ArtifactError as e:
                probs.append(str(e))
                continue
            if stride1 and meta['stride'] != 1:
                probs.append(f'{page_key(p)}: artifact stride {meta["stride"]}; '
                             f'a publishable record needs stride 1: '
                             + simulate_command(league, 1, artifact_dir))
    return probs


def _min_or_na(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return 'n/a'
    m = min(vals)
    return f'{m:.3f}' if isinstance(m, float) else str(m)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--website', default=str(REPO / 'userdata' / 'website'))
    ap.add_argument('--league', default='both', choices=['great', 'ultra', 'both'])
    ap.add_argument('--out', default=None, help='JSON path for the full cell list')
    ap.add_argument('--selftest', type=int, default=0, metavar='N',
                    help='re-sim every opponent column plus N random cells '
                         'per page against the tensors and the artifact')
    ap.add_argument('--check-record', default=None, metavar='JSON',
                    help='publish guard: verify every rendered page is in this '
                         '--out record, unchanged, and the record is clean')
    ap.add_argument('--artifact-dir', default=str(ARTIFACT_DIR),
                    help='where the stamped US artifacts live')
    ap.add_argument('--simulate-us', action='store_true',
                    help='simulate the US artifact (plus SP / UP per SP_UP) '
                         'for every rendered page; resumes an unfinished one')
    ap.add_argument('--stride', type=int, default=1,
                    help='--simulate-us: every Nth focal IV (1 = publishable)')
    ap.add_argument('--with-ss', action='store_true',
                    help='--simulate-us: also simulate SS (pre-bake pages '
                         'carry no both-seat strat tensors)')
    ap.add_argument('--workers', type=int, default=3,
                    help='--simulate-us: worker processes')
    ap.add_argument('--check-artifact', action='store_true',
                    help='exit 1 unless every rendered page has a finished, '
                         'correctly stamped stride-1 US artifact')
    args = ap.parse_args()
    leagues = ['great', 'ultra'] if args.league == 'both' else [args.league]
    if args.check_record:
        probs = check_record(json.loads(Path(args.check_record).read_text()),
                             args.website, leagues)
        for pr in probs:
            print(f'  UNCERTIFIED: {pr}')
        print('certification record check: '
              + ('FAIL' if probs else 'OK (every rendered page certified)'))
        sys.exit(1 if probs else 0)
    if args.check_artifact:
        probs = artifact_report(args.website, leagues, args.artifact_dir)
        for pr in probs:
            print(f'  ARTIFACT: {pr}')
        print('US artifact check: ' + ('FAIL' if probs else 'OK'))
        sys.exit(1 if probs else 0)
    if args.simulate_us:
        import multiprocessing
        configs = artifact_configs(args.with_ss)
        t0, n = time.time(), 0
        with multiprocessing.Pool(args.workers) as pool:
            for league in leagues:
                for p in _pages(args.website, league):
                    n += simulate_page(p, league, args.artifact_dir,
                                       args.stride, configs, pool)
        dt = time.time() - t0
        print(f'filled {n:,} cells ({"+".join(configs)}) in {dt:.0f} s wall '
              f'= {n / max(dt, 1e-9):,.0f} cells/s at {args.workers} workers')
        sys.exit(0)
    exempt = exempt_scenarios()
    probs = artifact_report(args.website, leagues, args.artifact_dir,
                            stride1=False)
    if probs:
        for pr in probs:
            print(f'  ARTIFACT: {pr}')
        raise SystemExit('certification needs a finished, correctly stamped '
                         'US artifact per page (see above)')
    cells, selftest_bad, page_hashes, infos = [], 0, {}, []
    for league in leagues:
        for p in _pages(args.website, league):
            page_cells, info = certify_page(p, league, exempt, args.artifact_dir)
            cells.extend(page_cells)
            infos.append(info)
            page_hashes[page_key(p)] = {'sha256': page_sha256(p),
                                        'moveset': page_cells[0]['moveset'],
                                        'ss_source': info['ss_source'],
                                        'artifact_sha256': info['artifact_sha256']}
            if args.selftest:
                selftest_bad += selftest(p, league, args.selftest, args.artifact_dir)
    strides = {i['stride'] for i in infos}
    if len(strides) != 1:
        raise SystemExit(f'artifacts at mixed strides {sorted(strides)}')
    stride = strides.pop()

    fails = [c for c in cells if not c['bar_ok']]
    exempt_fails = [c for c in cells if not c['exempt_ok']]
    live = [c for c in cells if not c['exempt']]
    print(f'\nbar: {BAR} (SS vs US), stride {stride}; SS vs PP reported; '
          f'SP vs UP {SP_UP}')
    print(f'{len(cells)} cells ({len(live)} live-row, {len(cells) - len(live)} exempt); '
          f'exempt scenarios: {sorted(exempt)}')
    print(f'bar failures: {len(fails)}   identity violations: {len(exempt_fails)}')
    # Per-scenario roll-up across slices: worst mean / worst net / total net.
    has_spup = all('sp_up_net' in c for c in cells)
    print(f"\n{'league':6s} {'scen':4s} {'slices':>6s} {'min mean':>9s} {'min net':>8s} "
          f"{'total net':>10s} {'min top100 mean':>15s} {'min top100 net':>14s} "
          f"{'SSvsPP min mean':>15s} {'SSvsPP min net':>14s}"
          + (f" {'SPvsUP min mean':>15s} {'SPvsUP min net':>14s}" if has_spup else ''))
    for league in leagues:
        for scen in SCENARIOS:
            cs = [c for c in cells if c['league'] == league and c['scenario'] == scen]
            print(f"{league:6s} {scen:4s} {len(cs):6d} {min(c['mean'] for c in cs):9.3f} "
                  f"{min(c['net'] for c in cs):8d} {sum(c['net'] for c in cs):10d} "
                  f"{_min_or_na(c['top_sp_mean'] for c in cs):>15s} "
                  f"{_min_or_na(c['top_sp_net'] for c in cs):>14s} "
                  f"{min(c['toggle_mean'] for c in cs):15.3f} "
                  f"{min(c['toggle_net'] for c in cs):14d}"
                  + (f" {min(c['sp_up_mean'] for c in cs):15.3f}"
                     f" {min(c['sp_up_net'] for c in cs):14d}" if has_spup else ''))
    if fails:
        print('\nFAILING CELLS (bar):')
        for c in sorted(fails, key=lambda c: (c['net'], c['mean'])):
            offs = ', '.join(f"{o['opp']} ({o['net']:+d}, {o['mean']:+.2f})"
                             for o in c['offenders'][:6])
            print(f"  {c['league']} {c['moveset']:18s} {c['opp_ivs']}/{c['bait']}/@{c['cap']} "
                  f"{c['scenario']}: net {c['net']:+d} mean {c['mean']:+.3f}  offenders: {offs}")
    if exempt_fails:
        print('\nIDENTITY VIOLATIONS (SS != US in a None row or the mirror column):')
        for c in exempt_fails:
            print(f"  {c['league']} {c['moveset']} {c['opp_ivs']}/{c['bait']}/@{c['cap']} "
                  f"{c['scenario']}: {c['identity_diff']} cells differ")
    if args.out:
        import sweep_cache
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(
            {'record_version': RECORD_VERSION, 'bar': BAR, 'stride': stride,
             'sp_up': SP_UP, 'sp_up_reported': has_spup,
             'engine_hash': sweep_cache.engine_hash(),
             'gamemaster_stamp': sweep_cache.gamemaster_hash(),
             'cells': cells, 'exempt': sorted(exempt),
             'bar_failures': len(fails), 'exemption_violations': len(exempt_fails),
             'selftest_mismatches': selftest_bad,
             'selftest_n': args.selftest, 'pages': page_hashes}, indent=1))
        print(f'\nwrote {args.out}')
    sys.exit(1 if (fails or exempt_fails or selftest_bad) else 0)


if __name__ == '__main__':
    main()
