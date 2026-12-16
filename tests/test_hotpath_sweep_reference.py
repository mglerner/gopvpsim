"""``iv_sweep`` end to end, against a per-IV direct-simulation reference.

The sweep is where a cold dive spends its pool time, and everything
between "one battle" and "the column a page renders" is sweep plumbing:
opponent IV resolution, the stat-profile and signature dedups, chunking,
the pool, the fan-out back to every IV, the energy and metric planes, the
canonical arrays and the two rank orders. A faster rewrite of any of
those (shared memory, a persistent pool, a different grouping, numpy
fan-out) must reproduce the output bit for bit.

The reference below builds every (IV, opponent, shield cell) battle the
obvious way -- a fresh ``BattlePokemon.from_pokemon`` per sim, no dedup,
no pool, no BattlePokemon reuse -- from an IV table it enumerates itself
(the published CP formula, see tests/test_hotpath_iv_enumeration.py),
and derives every returned field from the sim results using the
documented contract of ``iv_sweep``. Only the engine (``simulate`` and
the policies) is shared; it is pinned separately by
tests/test_hotpath_engine_pins.py and the oracle corpus.

Opponent movesets come from ``get_default_moveset``. The configurations
cover: plain, rank-1 opponent IVs + no-bait + energy lead, a form-change
focal (per-IV profiles) against form-change opponents, the pogodives
tier (the strat on both seats), a shadow best-buddy focal with an
explicit ``opp_ivs`` override, and the metric planes. The pool is the
real one, capped at 4 workers.
"""
import functools
import math
import multiprocessing
from pathlib import Path

import pytest

import gopvpsim
from gopvpsim.battle import BattlePokemon, pogodives_dp, pvpoke_dp, simulate
from gopvpsim.data import get_default_moveset
from gopvpsim.moves import get_moves
from gopvpsim.pokemon import (CPM, LEAGUE_CAPS, LEAGUE_MAX_LEVEL, Pokemon,
                              get_species, pvpoke_default_ivs)
from tests.conftest import REPO_ROOT, load_deep_dive

load_deep_dive()                # scripts/ on sys.path, deep_dive registered
from deep_dive_lib.sweep import iv_sweep  # noqa: E402

ALL9 = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]
SHADOW_DEF = 0.8333333134651184


def test_imports_resolve_inside_this_checkout():
    """The venv carries an editable install of the main checkout; a clone
    or worktree run without PYTHONPATH=<checkout>/src silently tests the
    WRONG code. Fail loudly instead."""
    import deep_dive_lib.sweep as sweep_mod
    for mod in (gopvpsim, sweep_mod):
        assert Path(mod.__file__).resolve().is_relative_to(REPO_ROOT), (
            f"{mod.__name__} imported from {mod.__file__}, outside {REPO_ROOT}; "
            f"run pytest with PYTHONPATH={REPO_ROOT / 'src'}")


# --------------------------------------------------------------------------
# Reference
# --------------------------------------------------------------------------

def _ref_cp(b, a, d, s, lv):
    cpm = CPM[lv]
    return max(10, math.floor((b['atk'] + a) * math.sqrt(b['def'] + d)
                              * math.sqrt(b['hp'] + s) * cpm ** 2 / 10))


def _ref_level(species, league, a, d, s, max_level=None):
    b = get_species(species)
    top = LEAGUE_MAX_LEVEL[league] if max_level is None else max_level
    for lv in sorted((x for x in CPM if x <= top), reverse=True):
        if _ref_cp(b, a, d, s, lv) <= LEAGUE_CAPS[league]:
            return lv
    return None


def _ref_ivs(species, league, shadow, floor, max_level):
    b = get_species(species)
    out = []
    for a in range(floor[0], 16):
        for d in range(floor[1], 16):
            for s in range(floor[2], 16):
                lv = _ref_level(species, league, a, d, s, max_level)
                if lv is None:
                    continue
                cpm = CPM[lv]
                atk, de = (b['atk'] + a) * cpm, (b['def'] + d) * cpm
                if shadow:
                    atk, de = atk * (6 / 5), de * SHADOW_DEF
                hp = math.floor((b['hp'] + s) * cpm)
                out.append({'atk_iv': a, 'def_iv': d, 'sta_iv': s, 'level': lv,
                            'cp': _ref_cp(b, a, d, s, lv), 'atk': atk,
                            'def_': de, 'hp': hp, 'stat_product': atk * de * hp})
    return out


def _ref_rank1(species, league, shadow):
    rows = _ref_ivs(species, league, shadow, (0, 0, 0), None)
    best = max(range(len(rows)), key=lambda i: (
        rows[i]['stat_product'],
        rows[i]['atk_iv'] + rows[i]['def_iv'] + rows[i]['sta_iv'], -i))
    r = rows[best]
    return r['atk_iv'], r['def_iv'], r['sta_iv']


def _reference(cfg):
    """Every field iv_sweep returns, derived from one direct sim per cell."""
    species, league, shadow = cfg['species'], cfg['league'], cfg['shadow']
    fast_db, charged_db = get_moves()
    fm, cms = fast_db[cfg['fast']], [charged_db[c] for c in cfg['charged']]
    parts = cfg['mode'].split(':')
    base, bait = parts[0], 'nobait' not in parts
    emult = next((int(p[1:]) for p in parts if p[:1] == 'e' and p[1:].isdigit()), 0)
    # The tier's policy on both seats; the bait axis is the focal's only.
    policy = opp_policy = pogodives_dp if 'pogodives' in parts else pvpoke_dp
    if not bait:
        policy = functools.partial(policy, bait_shields=False)
    energy = min(emult * fm.get('energyGain', 0),
                 max(0, 100 - min(c['energy'] for c in cms)))

    opps = []
    for oi, name in enumerate(cfg['opponents']):
        sp, oshadow = (name[:-9], True) if name.endswith(' (Shadow)') else (name, False)
        if cfg.get('opp_ivs') and cfg['opp_ivs'][oi] is not None:
            ivs = cfg['opp_ivs'][oi]
        elif base == 'rank1':
            ivs = _ref_rank1(sp, league, oshadow)
        else:
            ivs = pvpoke_default_ivs(sp, league=league, shadow=oshadow)[1:]
        b = get_species(sp)
        lv = _ref_level(sp, league, *ivs)
        of, oc = get_default_moveset(sp, league, shadow=oshadow)
        opps.append((Pokemon(sp, b['atk'], b['def'], b['hp'], *ivs, lv,
                             shadow=oshadow), of, oc))

    b = get_species(species)
    metas = _ref_ivs(species, league, shadow, cfg['floor'], cfg.get('max_level'))
    planes = {k: {} for k in ('score', 'energy', 'won', 'hp', 'max_hp', 'shields')}
    for idx, m in enumerate(metas):
        pk = Pokemon(species, b['atk'], b['def'], b['hp'], m['atk_iv'],
                     m['def_iv'], m['sta_iv'], m['level'], shadow=shadow)
        for oi, (opk, of, oc) in enumerate(opps):
            for si, (s0, s1) in enumerate(ALL9):
                p0 = BattlePokemon.from_pokemon(
                    pk, dict(fm), [dict(c) for c in cms], shields=s0,
                    initial_energy=energy, league_cp=LEAGUE_CAPS[league])
                p1 = BattlePokemon.from_pokemon(
                    opk, dict(fast_db[of]), [dict(charged_db[c]) for c in oc],
                    shields=s1, league_cp=LEAGUE_CAPS[league])
                r = simulate(p0, p1, charged_policy_0=policy,
                             charged_policy_1=opp_policy)
                key = (idx, si, oi)
                planes['score'][key] = r.pvpoke_score(0)
                planes['energy'][key] = r.energy_remaining[0]
                planes['won'][key] = r.pvpoke_score(0) > r.pvpoke_score(1)
                planes['hp'][key] = max(0, r.hp_remaining[0])
                planes['max_hp'][key] = r.max_hp[0]
                planes['shields'][key] = r.shields_remaining[0]
    return metas, len(opps), planes


# --------------------------------------------------------------------------
# Configurations
# --------------------------------------------------------------------------

def _cfg(species, league, shadow, floor, opponents, mode='pvpoke', **kw):
    fast, charged = get_default_moveset(species, league, shadow=shadow)
    return dict(species=species, league=league, shadow=shadow, floor=floor,
                opponents=opponents, mode=mode, fast=fast, charged=list(charged),
                **kw)


CONFIGS = {
    'plain': lambda: _cfg('Tinkaton', 'great', False, (12, 13, 13),
                          ['Azumarill', 'Registeel', 'Sableye (Shadow)']),
    'rank1_nobait_e1': lambda: _cfg('Tinkaton', 'great', False, (12, 13, 13),
                                    ['Azumarill', 'Registeel', 'Sableye (Shadow)'],
                                    mode='rank1:nobait:e1'),
    'form_change': lambda: _cfg('Aegislash (Shield)', 'great', False, (13, 14, 14),
                                ['Azumarill', 'Morpeko (Full Belly)', 'Cramorant']),
    'pogodives': lambda: _cfg('Cramorant', 'great', False, (14, 14, 13),
                              ['Sableye (Shadow)', 'Medicham'], mode='pvpoke:pogodives'),
    # The opponent's strat parts the tiers here (Gligar's U1): the
    # reference sims the strat on BOTH seats, as the sweep must.
    'pogodives_opp_driven': lambda: _cfg('Medicham', 'great', False, (5, 14, 14),
                                         ['Gligar', 'Scizor'],
                                         mode='pvpoke:pogodives'),
    'shadow_l51_explicit_opp_ivs': lambda: _cfg(
        'Machamp', 'great', True, (14, 14, 14),
        ['Quagsire (Shadow)', 'Azumarill'], max_level=51.0,
        opp_ivs=[None, (0, 15, 15)]),
    # 216 IVs with stat-product+IV-sum full ties (the sp_rank a/d/s
    # tiebreak) and near-equal stat profiles (a coarser profile key merges
    # some); one opponent keeps the reference affordable.
    'dense_ties': lambda: _cfg('Medicham', 'great', False, (10, 10, 10),
                               ['Azumarill', 'Registeel']),
}


def _run(cfg, **kw):
    opp_ms = [get_default_moveset(n[:-9] if n.endswith(' (Shadow)') else n,
                                  cfg['league'], shadow=n.endswith(' (Shadow)'))
              for n in cfg['opponents']]
    return iv_sweep(cfg['species'], cfg['fast'], cfg['charged'], cfg['league'],
                    cfg['shadow'], cfg['opponents'], opp_ms, ALL9,
                    opp_iv_mode=cfg['mode'], iv_floor=cfg['floor'],
                    reserve_cpus=max(0, multiprocessing.cpu_count() - 4),
                    focal_max_level=cfg.get('max_level'),
                    opp_ivs=cfg.get('opp_ivs'),
                    capture_energy=True, capture_metrics=True, **kw)


@pytest.fixture(autouse=True)
def _workers_read_the_pinned_cache(monkeypatch):
    # Spawned workers do not inherit conftest's in-process CACHE_TTL pin;
    # the env var is how the overnight chain pins the data cache for them.
    monkeypatch.setenv('GOPVPSIM_PIN_DATA_CACHE', '1')


@pytest.mark.parametrize('name', sorted(CONFIGS))
def test_iv_sweep_matches_direct_simulation(name):
    cfg = CONFIGS[name]()
    results, n_sims, canon_scores, canon_meta, canon_energy = _run(cfg)
    metas, n_opp, ref = _reference(cfg)
    n_iv = len(metas)
    assert len(results) == n_iv >= 8 and n_opp >= 2
    assert 0 < n_sims <= n_iv * n_opp * 9

    # Canonical arrays: iv_meta order, then (scenario, opponent).
    assert canon_meta == [(m['atk_iv'], m['def_iv'], m['sta_iv'], m['level'],
                           m['cp'], m['atk'], m['def_'], m['hp']) for m in metas]
    order = [(i, si, oi) for i in range(n_iv) for si in range(9)
             for oi in range(n_opp)]
    assert canon_scores == [round(ref['score'][k]) for k in order]
    assert canon_energy == [round(ref['energy'][k]) for k in order]

    # Per-IV dicts (results are re-sorted; find each by its IVs).
    idx_of = {(m['atk_iv'], m['def_iv'], m['sta_iv']): i for i, m in enumerate(metas)}
    for r in results:
        i = idx_of[(r['atk_iv'], r['def_iv'], r['sta_iv'])]
        for k in ('level', 'cp', 'atk', 'def_', 'hp', 'stat_product'):
            assert r[k] == metas[i][k], (name, k)
        cells = [(si, oi) for si in range(9) for oi in range(n_opp)]
        assert r['per_opp'] == {c: ref['score'][(i, *c)] for c in cells}
        assert r['per_opp_energy'] == {c: ref['energy'][(i, *c)] for c in cells}
        for m in ('won', 'hp', 'max_hp', 'shields'):
            assert r['per_opp_' + m] == {c: ref[m][(i, *c)] for c in cells}, (name, m)
        total = sum(ref['score'][(i, si, oi)] for si, oi in cells)
        assert r['avg_score'] == total / len(cells)

    # battle_rank: avg_score descending, ties in iv_meta order.
    by_avg = sorted(range(n_iv), key=lambda i: -sum(
        ref['score'][(i, si, oi)] for si in range(9) for oi in range(n_opp)))
    assert [idx_of[(r['atk_iv'], r['def_iv'], r['sta_iv'])] for r in results] == by_avg
    assert [r['battle_rank'] for r in results] == list(range(1, n_iv + 1))
    # sp_rank: stat product, IV sum descending; full ties by ascending a/d/s.
    by_sp = sorted(range(n_iv), key=lambda i: (
        -metas[i]['stat_product'],
        -(metas[i]['atk_iv'] + metas[i]['def_iv'] + metas[i]['sta_iv']),
        metas[i]['atk_iv'], metas[i]['def_iv'], metas[i]['sta_iv']))
    sp_rank = {idx_of[(r['atk_iv'], r['def_iv'], r['sta_iv'])]: r['sp_rank']
               for r in results}
    assert [sp_rank[i] for i in by_sp] == list(range(1, n_iv + 1))

    # Non-trivial: the matchups are not all one-sided.
    scores = list(ref['score'].values())
    assert len(set(scores)) >= 10
    assert any(ref['won'].values()) and not all(ref['won'].values())


@pytest.mark.parametrize('species,league,shadow', [
    ('Tinkaton', 'great', False), ('Machamp', 'great', True),
    ('Medicham', 'great', False), ('Registeel', 'ultra', False)])
def test_stat_profile_groups_are_exactly_identical_stats(species, league, shadow):
    """Soundness of the focal-side dedup over all 4096 IVs: every IV in a
    profile has bit-identical (atk, def, hp), so one sim per profile is
    exact. (Grouping MORE finely is always safe; merging two IVs whose
    stats differ is not -- the sweep would copy one battle onto the other.)
    Form-change species must not share profiles at all (per_iv)."""
    from deep_dive_lib.sweep import (compute_iv_metadata,
                                     group_ivs_by_stat_profile)
    meta = compute_iv_metadata(species, league, shadow=shadow)
    p2i, pdata = group_ivs_by_stat_profile(meta)
    assert sorted(i for ix in p2i.values() for i in ix) == list(range(len(meta)))
    assert sum(len(ix) > 1 for ix in p2i.values()) >= 50   # dedup is real
    for key, ix in p2i.items():
        stats = {(meta[i]['atk'], meta[i]['def_'], meta[i]['hp']) for i in ix}
        assert len(stats) == 1, (key, stats)
        first = meta[ix[0]]
        assert pdata[key] == (first['atk'], first['def_'], first['hp'],
                              first['atk_iv'], first['def_iv'],
                              first['sta_iv'], first['level'])
    aegi = compute_iv_metadata('Aegislash (Shield)', 'great')
    p2i, _ = group_ivs_by_stat_profile(aegi, per_iv=True)
    assert len(p2i) == len(aegi) >= 4000


def test_signature_dedup_is_invisible_and_saves_sims():
    """Dedup on and off return identical results; dedup actually dedups."""
    cfg = CONFIGS['plain']()
    on = _run(cfg)
    off = _run(cfg, signature_dedup=False)
    assert on[0] == off[0] and on[2:] == off[2:]
    assert on[1] < off[1], (on[1], off[1])


def test_signature_dedup_is_invisible_for_cramorant_pogodives():
    """Dedup on == off over all 4096 Cramorant IVs under the pogodives tier
    against Shadow Altaria with one opponent shield. A narrower dedup
    signature (auto-optimize search iteration A45, 2026-12-03: rejected)
    merged stat profiles that fight differently here -- 12 of 4096 cells,
    e.g. IV 11/10/9 scored 184 with dedup against 326 without -- and passed
    every other test; only a full Cramorant dive caught it."""
    kw = dict(opp_iv_mode='pvpoke:pogodives',
              reserve_cpus=max(0, multiprocessing.cpu_count() - 4))
    args = ('Cramorant', 'PECK', ['DIVE', 'FLY'], 'great', False,
            ['Altaria (Shadow)'],
            [('DRAGON_BREATH', ['MOONBLAST', 'FLAMETHROWER'])], [(0, 1)])
    on = iv_sweep(*args, **kw)
    off = iv_sweep(*args, signature_dedup=False, **kw)
    assert len(on[2]) >= 4000
    assert len(set(on[2])) >= 5            # scores vary (10 on 2026-12-03)
    bad = sum(a != b for a, b in zip(on[2], off[2]))
    assert bad == 0, f'{bad} of {len(on[2])} cells differ, dedup on vs off'
    assert on[0] == off[0] and on[2:] == off[2:]
    assert on[1] < off[1], (on[1], off[1])


# --------------------------------------------------------------------------
# Phase 1 screen
# --------------------------------------------------------------------------

SCREEN_SCEN = [(1, 1), (0, 0), (2, 2)]
SCREEN_OPPS = ['Registeel', 'Sableye (Shadow)']


def _screen_reference(species, league, movesets):
    """(avg, fast, charged) per moveset: rank-1 focal IVs, fresh sims,
    summed opponent-major then scenario, in screen_movesets' loop order."""
    fast_db, charged_db = get_moves()
    a, d, s = _ref_rank1(species, league, False)
    b = get_species(species)
    pk = Pokemon(species, b['atk'], b['def'], b['hp'], a, d, s,
                 _ref_level(species, league, a, d, s))
    out = []
    for fast, charged in movesets:
        total = 0.0
        for name in SCREEN_OPPS:
            sp, osh = (name[:-9], True) if name.endswith(' (Shadow)') else (name, False)
            ivs = pvpoke_default_ivs(sp, league=league, shadow=osh)[1:]
            ob = get_species(sp)
            opk = Pokemon(sp, ob['atk'], ob['def'], ob['hp'], *ivs,
                          _ref_level(sp, league, *ivs), shadow=osh)
            of, oc = get_default_moveset(sp, league, shadow=osh)
            for s0, s1 in SCREEN_SCEN:
                p0 = BattlePokemon.from_pokemon(
                    pk, dict(fast_db[fast]), [dict(charged_db[c]) for c in charged],
                    shields=s0, league_cp=LEAGUE_CAPS[league])
                p1 = BattlePokemon.from_pokemon(
                    opk, dict(fast_db[of]), [dict(charged_db[c]) for c in oc],
                    shields=s1, league_cp=LEAGUE_CAPS[league])
                total += simulate(p0, p1, charged_policy_0=pvpoke_dp,
                                  charged_policy_1=pvpoke_dp).pvpoke_score(0)
        out.append((total / (len(SCREEN_OPPS) * len(SCREEN_SCEN)), fast, charged))
    return sorted(out, reverse=True)


def test_screen_movesets_matches_reference_including_near_tie_promotion():
    """The screen's order, pruning, and the reference-moveset promotion
    (within _REF_TIE_MARGIN of the top; from inside and from outside the
    kept window) against direct sims of the rank-1 spread."""
    from deep_dive_lib.sweep import _REF_TIE_MARGIN, screen_movesets
    from gopvpsim.pokemon import get_pokemon_entry
    species, league = 'Swampert', 'great'   # has a near-tie and an exact tie
    mon = get_pokemon_entry(species)
    charged = sorted(set(mon['chargedMoves']))
    movesets = [(f, [c1, c2]) for f in sorted(set(mon['fastMoves']))
                for i, c1 in enumerate(charged) for c2 in charged[i + 1:]][:8]
    opp_ms = [get_default_moveset(n[:-9] if n.endswith(' (Shadow)') else n,
                                  league, shadow=n.endswith(' (Shadow)'))
              for n in SCREEN_OPPS]
    ref = _screen_reference(species, league, movesets)
    assert len(ref) == len(movesets) == 8 and len({r[0] for r in ref}) >= 4

    def run(top_n, reference=None):
        return screen_movesets(species, movesets, league, False, SCREEN_OPPS,
                               opp_ms, SCREEN_SCEN, top_n,
                               reference_moveset=reference)

    plain = [(f, c) for _, f, c in ref]
    assert run(3) == plain[:3]
    assert run(0) == movesets                     # explicit no-screen
    # A reference outside the near-tie margin changes nothing.
    far = next(i for i, r in enumerate(ref) if ref[0][0] - r[0] > _REF_TIE_MARGIN)
    assert run(3, (ref[far][1], ref[far][2])) == plain[:3]
    # Near-tie promotion: from inside the window (top_n=3) and from outside
    # it (top_n=1 keeps top_n + 1 so the displaced #1 survives).
    near = next((i for i in range(1, 8) if ref[0][0] - ref[i][0] <= _REF_TIE_MARGIN),
                None)
    assert near is not None, "no near-tie in this moveset set: promotion untested"
    promoted = [plain[near]] + plain[:near] + plain[near + 1:]
    assert run(3, (ref[near][1], list(reversed(ref[near][2])))) == \
        promoted[:3 if near < 3 else 4]
    assert run(1, (ref[near][1], ref[near][2])) == promoted[:2]
