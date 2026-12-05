"""Guard for the signature-dedup charged-row narrowing (commit 4514183).

``deep_dive_signature.stage_ranges(..., charged=True)`` leaves would_shield's
decider-defense projection out of the defense range that CHARGED-move damage
columns are crossed with. That is exact only while no engine site reads
charged-move damage at a would_shield-projected defense stage: today the
projection window (would_shield, between the temporary def_stage write and
its reset) reads only ``fast_move_damage``. The end-to-end dedup
differential cannot pin this (deliberately wrong over-narrowings pass it),
so this test pins the read-site property directly:

(a) during every would_shield call, no charged-damage read against the
    shield decider happens while the decider's def_stage holds a projected
    value (one that differs from its stage on entry);
(b) the window is live: fast-move reads at a projected stage exceed a floor
    set well below today's count, so (a) cannot pass vacuously.

Instrumented read sites (wrapped from the test; no product hook):
- methods ``charged_move_damage``, ``_ensure_dp_cache`` and
  ``_ensure_dp_init_cache`` called by the attacker against the decider;
- direct reads of the attacker's ``_cached_charged_dmgs`` and
  ``_cached_charged_dmgs_np`` slots (the list the Python TTL fallback reads
  and the array handed to the numba kernels) while those slots hold values
  built at the projected stage, outside ``_ensure_dmg_cache`` itself (which
  legitimately computes and stage-keys them when the fast read rebuilds the
  cache).
The numba kernels (``_dp_jit``) never see a BattlePokemon or a stage; they
receive arrays that Python code fetched through the sites above, so the
numba path is covered at the hand-off.

Runtime is about 0.4 s (numba) + 0.9 s (pure Python), so the test sits in
the fast tier. Battles run in-process through the production sweep worker
(``sweep._sweep_worker``), all 9 shield scenarios, both policy tiers, bait
and no-bait, on a subsample of focal stat profiles. Pairs are the A26
audit's live ones: self-debuffing Close Combat and Brave Bird (they project
the DECIDER's def down) and Tinkaton's Bulldoze.
"""
import os

import pytest

from tests.conftest import load_deep_dive

deep_dive = load_deep_dive()

import gopvpsim.battle as battle  # noqa: E402
from deep_dive_lib import sweep  # noqa: E402
from deep_dive_lib.sweep import parse_opponent_spec, resolve_opp_ivs  # noqa: E402
from deep_dive_logging import init_logger  # noqa: E402
from gopvpsim.moves import get_moves, parse_types  # noqa: E402
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon, get_pokemon_entry  # noqa: E402

LEAGUE = 'great'
CP = LEAGUE_CAPS[LEAGUE]
ALL_NINE = [(a, b) for a in range(3) for b in range(3)]
# Focal profiles simmed per pair: every STRIDE-th stat profile.
STRIDE = 97

# (focal species, focal shadow, (fast, [charged])), (opponent spec, moveset)
LIVE_PAIRS = [
    (('Tinkaton', False, ('FAIRY_WIND', ['GIGATON_HAMMER', 'BULLDOZE'])),
     ('Machamp (Shadow)', ('COUNTER', ['CLOSE_COMBAT', 'ROCK_SLIDE']))),
    (('Aegislash (Shield)', False,
      ('AEGISLASH_CHARGE_PSYCHO_CUT', ['SHADOW_BALL', 'GYRO_BALL'])),
     ('Talonflame', ('INCINERATE', ['FLY', 'BRAVE_BIRD']))),
    (('Tinkaton', False, ('FAIRY_WIND', ['GIGATON_HAMMER', 'BULLDOZE'])),
     ('Malamar (Shadow)', ('PSYCHO_CUT', ['FOUL_PLAY', 'SUPER_POWER']))),
]
# Per-pair floor on projected fast reads. Measured on this subsample when
# the test was written (numba and pure-Python alike): 992 (Tinkaton vs
# shadow Machamp), 1008 (Aegislash vs Talonflame), 6080 (Tinkaton vs shadow
# Malamar). The floor sits far below the smallest so gamemaster or policy
# drift does not trip it, but a window that is never entered (0) does.
PROJECTED_FAST_FLOOR = 50


def _opp_entry(spec, moveset):
    fast, charged = get_moves()
    clean, _variant, shadow = parse_opponent_spec(spec)
    a, d, s = resolve_opp_ivs(clean, LEAGUE, shadow, 'pvpoke')
    p = Pokemon.at_best_level(clean, a, d, s, league=LEAGUE, shadow=shadow)
    mon = get_pokemon_entry(clean)
    fm, cms = moveset
    return {'species': clean, 'types': parse_types(mon), 'atk': p.atk,
            'def_': p.def_, 'hp': p.hp, 'fm': dict(fast[fm]),
            'cms': [dict(charged[c]) for c in cms], 'shadow': shadow,
            'mon': mon, 'ivs': (a, d, s), 'level': p.level,
            'fast_id': fm, 'charged_ids': list(cms)}


class _ReadTrace:
    """Install the wrappers with monkeypatch; count reads per window."""

    def __init__(self, monkeypatch):
        self.window = None      # (attacker, decider, decider def on entry)
        self.building = 0       # depth inside _ensure_dmg_cache
        self.charged_in_window = 0
        self.bad = []           # (site, entry stage, projected stage)
        self.fast_projected = 0
        self.ws_calls = 0
        P = battle.BattlePokemon
        orig_ws = battle.would_shield

        def would_shield(attacker, defender, move, *a, **k):
            prev = self.window
            self.window = (attacker, defender, defender.def_stage)
            self.ws_calls += 1
            try:
                return orig_ws(attacker, defender, move, *a, **k)
            finally:
                self.window = prev
        monkeypatch.setattr(battle, 'would_shield', would_shield)

        def wrap_method(name, charged):
            f = getattr(P, name)

            def g(obj, *args):
                d = args[-1]
                w = self.window
                if w is not None and obj is w[0] and d is w[1]:
                    if charged:
                        self.charged_in_window += 1
                        if d.def_stage != w[2]:
                            self.bad.append((name, w[2], d.def_stage))
                    elif d.def_stage != w[2]:
                        self.fast_projected += 1
                return f(obj, *args)
            monkeypatch.setattr(P, name, g)

        wrap_method('charged_move_damage', True)
        wrap_method('_ensure_dp_cache', True)
        wrap_method('_ensure_dp_init_cache', True)
        wrap_method('fast_move_damage', False)

        orig_build = P._ensure_dmg_cache

        def build(obj, defender):
            self.building += 1
            try:
                return orig_build(obj, defender)
            finally:
                self.building -= 1
        monkeypatch.setattr(P, '_ensure_dmg_cache', build)

        # Slot-level reads: replace the slot's member descriptor with a
        # property that delegates to it (BattlePokemon is slots=True).
        for slot in ('_cached_charged_dmgs', '_cached_charged_dmgs_np'):
            md = P.__dict__[slot]

            def getter(obj, md=md, slot=slot):
                w = self.window
                if (not self.building and w is not None and obj is w[0]
                        and obj._dmg_cache_opp is w[1]
                        and obj._dmg_cache_def_stage != w[2]):
                    self.bad.append((slot, w[2], obj._dmg_cache_def_stage))
                return md.__get__(obj, P)

            def setter(obj, value, md=md):
                md.__set__(obj, value)
            monkeypatch.setattr(P, slot, property(getter, setter))


def _run_pair(focal, opp_spec):
    (sp, shadow, (fm, cms)), (oname, oms) = focal, opp_spec
    fast, charged = get_moves()
    fmon = get_pokemon_entry(sp)
    ftypes = parse_types(fmon)
    fm_t = dict(fast[fm])
    cms_t = [dict(charged[c]) for c in cms]
    opp = _opp_entry(oname, oms)
    meta = sweep.compute_iv_metadata(sp, LEAGUE, shadow=shadow)
    _p2i, pdata = sweep.group_ivs_by_stat_profile(
        meta, per_iv=fmon.get('formChange') is not None)
    plist = [(pk, *d) for pk, d in pdata.items()][::STRIDE]
    assert len(plist) >= 10
    n = 0
    for tier in ('pvpoke', 'pogodives'):
        for bait in (True, False):
            sweep._sweep_worker_init(
                sp, ftypes, fm_t, cms_t, [opp], ALL_NINE, focal_bait=bait,
                focal_mon=fmon, league_cp=CP, focal_shadow=shadow,
                policy_tier=tier)
            res, _en, _m, _n = sweep._sweep_worker([(p, 0) for p in plist])
            n += len(res)
    return n


def measure(pairs, monkeypatch):
    """Run `pairs` under the trace; return per-pair (calls, charged reads in
    window, projected fast reads) and the list of bad reads."""
    init_logger('sig-projected-reads', LEAGUE, log_file=os.devnull)
    trace = _ReadTrace(monkeypatch)
    per_pair = []
    for focal, opp in pairs:
        before = (trace.ws_calls, trace.charged_in_window,
                  trace.fast_projected)
        cells = _run_pair(focal, opp)
        per_pair.append((f'{focal[0]} vs {opp[0]}', cells,
                         trace.ws_calls - before[0],
                         trace.charged_in_window - before[1],
                         trace.fast_projected - before[2]))
    return per_pair, trace.bad


@pytest.mark.parametrize('kernels', ['numba', 'python'])
def test_no_charged_read_at_projected_defense_stage(kernels, monkeypatch):
    if kernels == 'numba':
        if battle._CALC_TTL_JIT is None or battle._NEAR_KO_DP_JIT is None:
            pytest.skip('numba kernels unavailable (install the [perf] extra)')
    else:
        # The pure-Python fallbacks (_calc_turns_to_live's loop, the
        # near-KO DP) read the same damage slots the kernels are fed from.
        monkeypatch.setattr(battle, '_CALC_TTL_JIT', None)
        monkeypatch.setattr(battle, '_NEAR_KO_DP_JIT', None)
    per_pair, bad = measure(LIVE_PAIRS, monkeypatch)
    # (a) the property 4514183's narrowing rests on
    assert not bad, (
        f'{len(bad)} charged-damage read(s) at a would_shield-projected '
        f'defense stage (first: {bad[:3]}); the charged=True clause of '
        f'deep_dive_signature.stage_ranges is no longer exact')
    # the trace saw real traffic, and (b) the projection window was live
    for name, cells, calls, charged_reads, fast_proj in per_pair:
        assert cells > 0 and calls > 0, (name, cells, calls)
        assert charged_reads > 0, name   # wrappers see the window's reads
        assert fast_proj >= PROJECTED_FAST_FLOOR, (
            f'{name}: only {fast_proj} fast reads at a projected stage; '
            f'the guard is no longer exercising the projection window')
