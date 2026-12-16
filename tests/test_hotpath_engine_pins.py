"""Engine output pins + differentials for the cold-dive hot path.

The sweep workers run ``simulate(..., pvpoke_dp, pvpoke_dp)`` and, on the
strategy tier, ``simulate(..., pogodives_dp, pogodives_dp)`` millions of
times per bake, so the engine files (battle.py, _dp_jit.py,
moves.py, pokemon.py, formchange.py) are the first place a speed change
lands. This module guards them three ways over ONE matchup matrix that
reaches the branches the oracle corpus (tests/test_battle.py) touches only
lightly: form changers on both sides (Aegislash, Morpeko, Cramorant incl.
the pogodives tier on either seat, Mimikyu), shadows on both sides, focal energy leads,
the no-bait policy, a best-buddy L51 build, chance and certain stat-stage
moves, Ultra and Master league.

1. ``test_engine_outputs_match_pins`` pins the current output (per shield
   cell: winner, both scores, turns, hp, energy, shields). Not derived
   independently -- it is the bitwise gate for engine rewrites.
2. ``test_jit_and_pure_python_agree_on_matrix`` is a pure differential:
   the numba kernels vs the pure-Python fallback (``_NEAR_KO_DP_JIT`` /
   ``_CALC_TTL_JIT`` set to None, exactly what battle.py leaves behind when
   numba is missing). tests/test_dp_jit_equivalence.py does this for plain
   pvpoke_dp matchups; this matrix adds the form-change, energy-lead,
   no-bait and pogodives paths.
3. ``test_pair_reuse_matches_fresh_build`` is a differential of the
   worker's reuse path: one ``build_battle_pair`` + ``reset_for_battle``
   across the 9 cells (forward AND reversed order, so a reset that only
   works from the fixed point is caught) must equal a fresh build per cell.

Data: everything runs in-process on a FROZEN gamemaster subset
(tests/fixtures/hotpath_engine_gm.json: the involved species, their
form-change partners, and every move they reference), so a PvPoke data
refresh cannot move these pins -- only engine code can. Movesets were
resolved with ``gopvpsim.data.get_default_moveset`` and opponent IVs with
``pvpoke_default_ivs`` when the pins were made, and are stored in the pin
fixture, so a rankings refresh cannot re-aim the matrix either.

Re-pin (only after an engine change that is MEANT to move outputs):
    python tests/test_hotpath_engine_pins.py --repin
"""
import functools
import json
import sys
from pathlib import Path

import pytest

import gopvpsim
from gopvpsim import battle
from gopvpsim.battle import (BattlePokemon, pogodives_dp, pvpoke_dp,
                             simulate)

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
GM_PATH = FIXTURES / 'hotpath_engine_gm.json'
PINS_PATH = FIXTURES / 'hotpath_engine_pins.json'

SHIELD_CELLS = [(a, b) for a in (0, 1, 2) for b in (0, 1, 2)]

# (label, league, focal spec, opponent spec, focal policy, energy lead in
# fast moves). The opponent plays pvpoke_dp, except under 'pogodives_both'
# (the sweep's strategy tier: pogodives_dp on both seats, _OPP_POLICIES). A side spec is (species, shadow, ivs-or-None, max_level);
# ivs None = PvPoke default IVs (resolved at pin time). Used ONLY by
# --repin; the test reads the resolved matrix back from the pin fixture.
CASES = [
    ('aegi_vs_azu', 'great', ('Aegislash (Shield)', False, (0, 15, 15), None),
     ('Azumarill', False, None, None), 'pvpoke', 0),
    ('azu_vs_aegi', 'great', ('Azumarill', False, (5, 15, 15), None),
     ('Aegislash (Shield)', False, None, None), 'pvpoke', 0),
    ('morpeko_vs_medicham', 'great',
     ('Morpeko (Full Belly)', False, (1, 14, 15), None),
     ('Medicham', False, None, None), 'pvpoke', 0),
    ('cram_pogodives_vs_sableyeS', 'great', ('Cramorant', False, (2, 15, 14), None),
     ('Sableye', True, None, None), 'pogodives', 0),
    ('sableyeS_vs_cram', 'great', ('Sableye', True, (0, 15, 15), None),
     ('Cramorant', False, None, None), 'pvpoke', 0),
    ('mimikyu_vs_lickitung', 'great', ('Mimikyu', False, (0, 14, 15), None),
     ('Lickitung', False, None, None), 'pvpoke', 0),
    ('tinkaton_nobait_vs_talonflame', 'great',
     ('Tinkaton', False, (1, 15, 15), None),
     ('Talonflame', False, None, None), 'nobait', 0),
    ('scizorS_e2_vs_nidoqueen', 'great', ('Scizor', True, (3, 15, 15), None),
     ('Nidoqueen', False, None, None), 'pvpoke', 2),
    ('annihilape_vs_skeledirge', 'great', ('Annihilape', False, (0, 15, 14), None),
     ('Skeledirge', False, None, None), 'pvpoke', 0),
    ('medicham_l51_vs_galvantula', 'great', ('Medicham', False, (15, 15, 15), 51.0),
     ('Galvantula', False, None, None), 'pvpoke', 0),
    ('corvi_vs_clodsire', 'great', ('Corviknight', False, (0, 15, 15), None),
     ('Clodsire', False, None, None), 'pvpoke', 0),
    ('machampS_vs_quagS', 'great', ('Machamp', True, (4, 15, 15), None),
     ('Quagsire', True, None, None), 'pvpoke', 0),
    ('registeel_vs_lapras', 'great', ('Registeel', False, (0, 15, 15), None),
     ('Lapras', False, None, None), 'pvpoke', 0),
    ('feraS_nobait_e1_vs_venuS', 'great', ('Feraligatr', True, (0, 14, 14), None),
     ('Venusaur', True, None, None), 'nobait', 1),
    ('cram_pogodives_nobait_vs_morpeko', 'great',
     ('Cramorant', False, (0, 15, 15), None),
     ('Morpeko (Full Belly)', False, None, None), 'pogodives_nobait', 0),
    ('swampertS_vs_giratina', 'ultra', ('Swampert', True, (0, 15, 15), None),
     ('Giratina (Altered)', False, None, None), 'pvpoke', 0),
    ('jellicent_vs_morpeko', 'ultra', ('Jellicent', False, (0, 15, 15), None),
     ('Morpeko (Full Belly)', False, None, None), 'pvpoke', 0),
    ('aegi_vs_cram_ul', 'ultra', ('Aegislash (Shield)', False, (0, 14, 15), None),
     ('Cramorant', False, None, None), 'pvpoke', 0),
    ('dialgaO_vs_mewtwo', 'master', ('Dialga (Origin)', False, (15, 15, 15), None),
     ('Mewtwo', False, None, None), 'pvpoke', 0),
    # Cramorant OPPONENT on the strat (its sheet runs on seat 1).
    ('sableyeS_vs_cram_strat', 'great', ('Sableye', True, (0, 15, 15), None),
     ('Cramorant', False, None, None), 'pogodives_both', 0),
]

_POLICIES = {
    'pvpoke': pvpoke_dp,
    'nobait': functools.partial(pvpoke_dp, bait_shields=False),
    'pogodives': pogodives_dp,
    'pogodives_nobait': functools.partial(pogodives_dp, bait_shields=False),
    'pogodives_both': pogodives_dp,
}
# Seat 1's policy where it is not pvpoke_dp.
_OPP_POLICIES = {'pogodives_both': pogodives_dp}

FORM_CHANGE_LABELS = {'aegi_vs_azu', 'azu_vs_aegi', 'morpeko_vs_medicham',
                      'cram_pogodives_vs_sableyeS', 'sableyeS_vs_cram',
                      'mimikyu_vs_lickitung', 'cram_pogodives_nobait_vs_morpeko',
                      'jellicent_vs_morpeko', 'aegi_vs_cram_ul',
                      'sableyeS_vs_cram_strat'}


def _load(path):
    return json.loads(path.read_text())


@pytest.fixture(scope='module')
def frozen_gm():
    """Serve the frozen gamemaster subset to every engine-side reader."""
    gm = _load(GM_PATH)
    mp = pytest.MonkeyPatch()
    for mod in ('gopvpsim.pokemon', 'gopvpsim.moves', 'gopvpsim.data'):
        mp.setattr(f'{mod}.load_gamemaster', lambda: gm)
    gopvpsim.invalidate_caches()
    try:
        yield gm
    finally:
        mp.undo()
        gopvpsim.invalidate_caches()


@pytest.fixture(scope='module')
def pins():
    return _load(PINS_PATH)


def _side(spec, league):
    """(Pokemon, fast dict, charged dicts) for one resolved side spec."""
    from gopvpsim.pokemon import Pokemon
    from gopvpsim.moves import get_moves
    fast_db, charged_db = get_moves()
    pk = Pokemon.at_best_level(spec['species'], *spec['ivs'], league=league,
                               shadow=spec['shadow'],
                               max_level=spec['max_level'])
    return (pk, dict(fast_db[spec['fast']]),
            [dict(charged_db[c]) for c in spec['charged']])


def _initial_energy(case):
    """Energy lead in raw points, the way iv_sweep converts fast-move
    multiples: N x energyGain, capped at 100 - cheapest charged cost."""
    from gopvpsim.moves import get_moves
    fast_db, charged_db = get_moves()
    f = case['focal']
    gain = fast_db[f['fast']].get('energyGain', 0)
    cap = 100 - min(charged_db[c]['energy'] for c in f['charged'])
    return min(case['energy_mult'] * gain, max(0, cap))


def _outcome(r):
    return [r.winner, r.pvpoke_score(0), r.pvpoke_score(1), r.turns,
            *r.hp_remaining, *r.energy_remaining, *r.shields_remaining]


def _fresh_cell(case, cell):
    from gopvpsim.pokemon import LEAGUE_CAPS
    league = case['league']
    cp = LEAGUE_CAPS[league]
    pk0, f0, c0 = _side(case['focal'], league)
    pk1, f1, c1 = _side(case['opp'], league)
    p0 = BattlePokemon.from_pokemon(pk0, f0, c0, shields=cell[0],
                                    initial_energy=_initial_energy(case),
                                    league_cp=cp)
    p1 = BattlePokemon.from_pokemon(pk1, f1, c1, shields=cell[1], league_cp=cp)
    r = simulate(p0, p1, charged_policy_0=_POLICIES[case['policy']],
                 charged_policy_1=_OPP_POLICIES.get(case['policy'], pvpoke_dp))
    return _outcome(r)


def _matrix(cases):
    return {c['label']: [_fresh_cell(c, cell) for cell in SHIELD_CELLS]
            for c in cases}


def _assert_matrix_equal(got, want, what):
    bad = [(lbl, SHIELD_CELLS[i], got[lbl][i], want[lbl][i])
           for lbl in want for i in range(len(SHIELD_CELLS))
           if got[lbl][i] != want[lbl][i]]
    assert not bad, (
        f"{len(bad)} cells differ ({what}); first 5 as "
        f"(case, (focal shields, opp shields), got, expected) with fields "
        f"[winner, score0, score1, turns, hp0, hp1, energy0, energy1, "
        f"shields0, shields1]:\n" + "\n".join(map(str, bad[:5])))


def test_pin_fixture_is_non_trivial(pins):
    """Anti-vacuity: the matrix is the size it claims and its outcomes vary
    (a broken pin generator writing constant rows would pass everything)."""
    cases = pins['cases']
    assert len(cases) >= 15
    assert {c['league'] for c in cases} >= {'great', 'ultra', 'master'}
    assert {c['policy'] for c in cases} >= set(_POLICIES)
    rows = [row for c in cases for row in pins['outcomes'][c['label']]]
    assert len(rows) == len(cases) * len(SHIELD_CELLS)
    assert len({row[1] for row in rows}) >= 50      # distinct focal scores
    assert {row[0] for row in rows} >= {0, 1}       # both sides win somewhere
    assert any(c['energy_mult'] for c in cases)
    assert any(c['focal']['shadow'] for c in cases)
    assert any(c['opp']['shadow'] for c in cases)


def test_engine_outputs_match_pins(frozen_gm, pins, monkeypatch):
    """Pins the current output: every cell of the matrix, on the frozen
    gamemaster. Also proves the form-change cases really changed form (a
    regression that stopped wiring form change would otherwise only show
    up as score drift)."""
    calls = {'n': 0}
    real = BattlePokemon.change_form

    def counting(self, *a, **k):
        calls['n'] += 1
        return real(self, *a, **k)

    monkeypatch.setattr(BattlePokemon, 'change_form', counting)
    form_cases = [c for c in pins['cases'] if c['label'] in FORM_CHANGE_LABELS]
    _matrix(form_cases)
    assert calls['n'] >= 50, f"only {calls['n']} form changes in the form-change cases"
    monkeypatch.setattr(BattlePokemon, 'change_form', real)

    _assert_matrix_equal(_matrix(pins['cases']), pins['outcomes'],
                         'engine output vs pinned output')


@pytest.mark.skipif(
    battle._NEAR_KO_DP_JIT is None or battle._CALC_TTL_JIT is None,
    reason="numba not installed (the [perf] extra); with no JIT both "
           "branches are the same code, so JIT/Python parity is vacuous")
def test_jit_and_pure_python_agree_on_matrix(frozen_gm, pins, monkeypatch):
    """Differential: numba kernels vs the pure-Python loops, cell by cell,
    with counting shims proving both kernels were entered on the JIT pass."""
    calls = {'dp': 0, 'ttl': 0}
    real_dp, real_ttl = battle._NEAR_KO_DP_JIT, battle._CALC_TTL_JIT

    def dp_shim(*a):
        calls['dp'] += 1
        return real_dp(*a)

    def ttl_shim(*a):
        calls['ttl'] += 1
        return real_ttl(*a)

    monkeypatch.setattr(battle, '_NEAR_KO_DP_JIT', dp_shim)
    monkeypatch.setattr(battle, '_CALC_TTL_JIT', ttl_shim)
    jit = _matrix(pins['cases'])
    assert calls['dp'] >= 100 and calls['ttl'] >= 300, calls

    monkeypatch.setattr(battle, '_NEAR_KO_DP_JIT', None)
    monkeypatch.setattr(battle, '_CALC_TTL_JIT', None)
    pure = _matrix(pins['cases'])
    _assert_matrix_equal(pure, jit, 'pure-Python fallback vs numba JIT')


def test_pair_reuse_matches_fresh_build(frozen_gm, pins):
    """Differential: the sweep worker's construction path (build_battle_pair
    once per pair, reset_for_battle between shield cells) must give exactly
    the fresh-build result in every cell, walked forward and in reverse."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from deep_dive_lib.sweep import BattleSide, build_battle_pair
    from gopvpsim.moves import parse_types
    from gopvpsim.pokemon import LEAGUE_CAPS, get_pokemon_entry

    def side(spec, league, energy):
        pk, f, c = _side(spec, league)
        mon = get_pokemon_entry(spec['species'])
        return BattleSide(spec['species'], parse_types(mon), pk.atk, pk.def_,
                          pk.hp, spec['shadow'], f, c, mon,
                          tuple(spec['ivs']), pk.level, energy)

    want = pins['outcomes']
    checked = 0
    for case in pins['cases']:
        lg = case['league']
        for order in (list(range(9)), list(range(8, -1, -1))):
            bp0, bp1 = build_battle_pair(
                side(case['focal'], lg, _initial_energy(case)),
                side(case['opp'], lg, 0), LEAGUE_CAPS[lg])
            for i in order:
                s0, s1 = SHIELD_CELLS[i]
                bp0.reset_for_battle(s0, opponent=bp1)
                bp1.reset_for_battle(s1, opponent=bp0)
                r = simulate(bp0, bp1,
                             charged_policy_0=_POLICIES[case['policy']],
                             charged_policy_1=_OPP_POLICIES.get(
                                 case['policy'], pvpoke_dp))
                assert _outcome(r) == want[case['label']][i], (
                    case['label'], SHIELD_CELLS[i], 'reverse' if order[0] else 'forward')
                checked += 1
    assert checked >= 15 * 9 * 2


# ---------------------------------------------------------------------------
# --repin: rebuild both fixtures from the LIVE data cache.
# ---------------------------------------------------------------------------

def _resolve_cases():
    from gopvpsim.data import get_default_moveset
    from gopvpsim.pokemon import pvpoke_default_ivs
    out = []
    for label, league, f, o, policy, emult in CASES:
        sides = {}
        for key, (sp, shadow, ivs, max_level) in (('focal', f), ('opp', o)):
            fast, charged = get_default_moveset(sp, league, shadow=shadow)
            if ivs is None:
                _lv, a, d, s = pvpoke_default_ivs(sp, league=league, shadow=shadow)
                ivs = (a, d, s)
            sides[key] = {'species': sp, 'shadow': shadow, 'ivs': list(ivs),
                          'max_level': max_level, 'fast': fast,
                          'charged': list(charged)}
        out.append({'label': label, 'league': league, 'policy': policy,
                    'energy_mult': emult, **sides})
    return out


def _frozen_subset(cases):
    """The gamemaster entries the matrix can touch: each species, every
    species id its entry mentions (form-change partners, transitively), and
    every move id mentioned by those entries or by the engine source."""
    import re
    from gopvpsim.data import load_gamemaster
    gm = load_gamemaster()
    by_name = {m['speciesName']: m for m in gm['pokemon']}
    by_id = {m['speciesId']: m for m in gm['pokemon']}
    move_ids = {m['moveId'] for m in gm['moves']}
    todo = [by_name[c[k]['species']] for c in cases for k in ('focal', 'opp')]
    todo += [by_name[c[k]['species'] + ' (Shadow)'] for c in cases
             for k in ('focal', 'opp') if c[k]['shadow']
             and c[k]['species'] + ' (Shadow)' in by_name]
    src = Path(__file__).resolve().parents[1] / 'src' / 'gopvpsim'
    engine_src = ''.join((src / f).read_text()
                         for f in ('battle.py', 'formchange.py', 'moves.py'))
    # Species ids the engine names literally (Cramorant's prey forms).
    todo += [by_id[s] for s in re.findall(r"'([a-z0-9_]+)'", engine_src)
             if s in by_id]
    seen = {}
    while todo:
        m = todo.pop()
        if m['speciesId'] in seen:
            continue
        seen[m['speciesId']] = m
        for s in re.findall(r'"([a-z0-9_]+)"', json.dumps(m)):
            if s in by_id and s not in seen:
                todo.append(by_id[s])
    text = json.dumps(list(seen.values())) + engine_src
    used = {mid for mid in re.findall(r'[A-Z][A-Z0-9_]+', text) if mid in move_ids}
    return {
        'note': ('Frozen subset of the PvPoke gamemaster (MIT) for '
                 'tests/test_hotpath_engine_pins.py; regenerate with --repin.'),
        'pokemon': sorted(seen.values(), key=lambda m: m['speciesId']),
        'moves': sorted((m for m in gm['moves'] if m['moveId'] in used),
                        key=lambda m: m['moveId']),
    }


def _repin():
    cases = _resolve_cases()
    live = _matrix(cases)
    subset = _frozen_subset(cases)
    mp = pytest.MonkeyPatch()
    for mod in ('gopvpsim.pokemon', 'gopvpsim.moves', 'gopvpsim.data'):
        mp.setattr(f'{mod}.load_gamemaster', lambda: subset)
    gopvpsim.invalidate_caches()
    try:
        frozen = _matrix(cases)
    finally:
        mp.undo()
        gopvpsim.invalidate_caches()
    assert frozen == live, 'frozen subset is incomplete: outputs differ from live data'
    GM_PATH.write_text(json.dumps(subset, indent=0, sort_keys=True) + '\n')
    PINS_PATH.write_text(json.dumps(
        {'note': 'Pinned engine outputs for tests/test_hotpath_engine_pins.py '
                 '(row = [winner, score0, score1, turns, hp0, hp1, energy0, '
                 'energy1, shields0, shields1] per shield cell (0,0)..(2,2)).',
         'cases': cases, 'outcomes': frozen}, indent=1) + '\n')
    sys.stdout.write(f"wrote {GM_PATH.name} ({len(subset['pokemon'])} species, "
                     f"{len(subset['moves'])} moves) and {PINS_PATH.name}\n")


if __name__ == '__main__':
    if sys.argv[1:] != ['--repin']:
        sys.exit('usage: python tests/test_hotpath_engine_pins.py --repin')
    # Run with PYTHONPATH=src:scripts so the gopvpsim imported at the top of
    # this file is THIS checkout's, not whatever the venv has installed.
    root = Path(__file__).resolve().parents[1]
    assert Path(gopvpsim.__file__).resolve().is_relative_to(root), gopvpsim.__file__
    _repin()
