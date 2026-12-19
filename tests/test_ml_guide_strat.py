"""ML IV guides on the strat (PLAN2 A6, owner decision O4 open).

``iv_envelope_analysis --policy pogodives`` sims every guide cell with the
strat on BOTH seats (``sweep.tier_policies``); the default stays PvPoke play
and its JSON keeps no ``policy`` field, so today's guides are byte-identical
(MEASURED against the parent commit on a small guide; CHANGELOG). The switch
is ``run_iv_guides.GUIDE_POLICY``, which verify_overnight checks every fresh
guide against.

Pre-fix values: ``build_quadrant_grids`` had no ``policy`` argument (every
grid was ``pvpoke_dp`` x2; Metagross vs Dragonite 0-0 at L51 scored 676 where
the strat scores 528); a guide JSON never carried a play; verify_overnight
passed a fresh guide whatever play it was simmed on.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

load_deep_dive()

import iv_envelope_analysis as iva  # noqa: E402
import render_iv_envelope_article as riv  # noqa: E402
import run_iv_guides as rig  # noqa: E402
import verify_overnight as vo  # noqa: E402

from gopvpsim.pokemon import Pokemon, LEAGUE_CAPS  # noqa: E402
from gopvpsim.moves import get_moves  # noqa: E402
from gopvpsim.battle import (simulate, pvpoke_dp, pogodives_dp,  # noqa: E402
                             BattlePokemon)
from gopvpsim.data import get_default_moveset  # noqa: E402

FOCAL = 'Metagross'
OPPS = ('Dragonite', 'Kyogre')
SHIELDS = [(0, 0), (1, 1)]


def _opponents():
    out = []
    for name in OPPS:
        f, c = get_default_moveset(name, league='master')
        out.append({'display': name, 'base': name, 'shadow': False,
                    'fast': f, 'charged': list(c)})
    return out


def _grids(monkeypatch, policy):
    monkeypatch.setattr(iva, 'FOCAL_SHADOW', False)
    monkeypatch.setattr(iva, 'SHIELDS', SHIELDS)
    ff, fc = get_default_moveset(FOCAL, league='master')
    return iva.build_quadrant_grids(FOCAL, ff, list(fc), _opponents(),
                                    iv_floor=14, use_cache=False,
                                    policy=policy)


def _direct(ivs, my_lvl, opp, opp_lvl, shields, policy):
    fast_db, charged_db = get_moves()

    def side(name, iv, lvl, sh):
        f, c = get_default_moveset(name, league='master')
        p = Pokemon.at_best_level(name, *iv, league='master', max_level=lvl)
        return BattlePokemon.from_pokemon(
            p, dict(fast_db[f]), [dict(charged_db[x]) for x in c],
            shields=sh, league_cp=LEAGUE_CAPS['master'])
    return simulate(side(FOCAL, ivs, my_lvl, shields[0]),
                    side(opp, (15, 15, 15), opp_lvl, shields[1]),
                    charged_policy_0=policy, charged_policy_1=policy)


def test_strat_grid_equals_direct_both_seat_sims_and_differs(monkeypatch):
    strat = _grids(monkeypatch, 'pogodives')
    pvp = _grids(monkeypatch, 'pvpoke')
    checked = differ = 0
    for (ml, ol), g in strat.items():
        for ivs in ((15, 15, 15), (14, 15, 14)):
            for opp in OPPS:
                for sh in SHIELDS:
                    cell = g[ivs][(opp, sh)]
                    r = _direct(ivs, ml, opp, ol, sh, pogodives_dp)
                    assert int(cell['score']) == int(r.pvpoke_score(0))
                    assert cell['won'] == (r.pvpoke_score(0)
                                           > r.pvpoke_score(1))
                    assert cell['energy'] == r.energy_remaining[0]
                    assert cell['hp'] == max(0, r.hp_remaining[0])
                    assert cell['shields'] == r.shields_remaining[0]
                    checked += 1
        for ivs, cells in g.items():
            for key, cell in cells.items():
                other = pvp[(ml, ol)][ivs][key]
                differ += (cell['score'], cell['energy']) != (
                    other['score'], other['energy'])
    assert checked >= 32
    # The strat grid is not the PvPoke grid (pre-fix there was only one):
    # Metagross vs Dragonite 0-0 at L51/L51 is 676 on PvPoke play, 528 on
    # the strat (MEASURED with direct sims).
    assert differ >= 1
    hundo = (15, 15, 15)
    assert pvp[(51.0, 51.0)][hundo][('Dragonite', (0, 0))]['score'] == int(
        _direct(hundo, 51.0, 'Dragonite', 51.0, (0, 0),
                pvpoke_dp).pvpoke_score(0))
    assert (strat[(51.0, 51.0)][hundo][('Dragonite', (0, 0))]['score']
            != pvp[(51.0, 51.0)][hundo][('Dragonite', (0, 0))]['score'])


def test_default_grid_is_the_pvpoke_grid(monkeypatch):
    """Differential: no ``policy`` argument == ``policy='pvpoke'``."""
    monkeypatch.setattr(iva, 'FOCAL_SHADOW', False)
    monkeypatch.setattr(iva, 'SHIELDS', SHIELDS)
    ff, fc = get_default_moveset(FOCAL, league='master')
    default = iva.build_quadrant_grids(FOCAL, ff, list(fc), _opponents(),
                                       iv_floor=14, use_cache=False)
    assert default == _grids(monkeypatch, 'pvpoke')
    assert len(default[(51.0, 51.0)]) == 8


def test_guide_records_its_play_and_the_page_states_it(tmp_path,
                                                       monkeypatch):
    """End to end on a one-opponent guide in a tmp dir, caches off: the
    strat JSON carries ``policy``, the PvPoke JSON has no such field, and
    only the strat page states the play."""
    pool = tmp_path / 'pool.txt'
    pool.write_text('Dragonite\n')
    monkeypatch.chdir(tmp_path)
    # main() rebinds these module globals; restore them for later tests.
    for name in ('SHIELDS', 'FOCAL_SHADOW', 'POOL_FILE', 'GRIDS', 'IVS'):
        monkeypatch.setattr(iva, name, getattr(iva, name))
    pages = {}
    for policy in ('pvpoke', 'pogodives'):
        monkeypatch.setattr(sys, 'argv', [
            'iv_envelope_analysis.py', FOCAL, '--all-shields',
            '--iv-floor', '14', '--pool', str(pool), '--no-cache',
            '--policy', policy])
        iva.main()
        d = json.loads((tmp_path / 'userdata' / 'dives'
                        / 'metagross_iv_envelope_all9.json').read_text())
        assert d.get('policy') == (None if policy == 'pvpoke' else policy)
        pages[policy] = riv.render(d)
    assert 'Strategy: PoGoDives on both sides' in pages['pogodives']
    assert 'Strategy: PoGoDives on both sides' not in pages['pvpoke']
    assert pages['pogodives'].count('Strategy: PoGoDives on both sides') >= 2


def test_page_states_the_play_only_on_a_strat_guide():
    """Render-only twin of the end-to-end test, on a stored PvPoke-play guide."""
    stored = sorted((REPO_ROOT / 'userdata' / 'dives').glob(
        '*_iv_envelope_all9.json'))
    if not stored:
        pytest.skip('no stored ML guide JSON')
    d = json.loads(stored[0].read_text())
    d.pop('policy', None)   # the chain's guides are strat guides (GUIDE_POLICY)
    plain = riv.render(d)
    assert 'Strategy: PoGoDives' not in plain
    strat = riv.render({**d, 'policy': 'pogodives'})
    assert strat.count('Strategy: PoGoDives on both sides') >= 2
    assert "A matchup link opens PvPoke's own battle" in strat


# --- run_iv_guides: the switch and the preflight ---------------------------

def test_guide_policy_constant_is_the_strat():
    # Owner decision O4: the chain's guides follow the strat. Pre-decision
    # value: 'pvpoke'.
    assert rig.GUIDE_POLICY == 'pogodives'


def test_run_one_passes_the_play_to_the_analysis(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, '', '')
    monkeypatch.setattr(rig.subprocess, 'run', fake_run)
    monkeypatch.setattr(rig, 'ROOT', os.devnull + '_no_such_root')
    rig.run_one('Metagross')
    rig.run_one('Metagross', policy='pvpoke')
    analysis = [c for c in calls if c[1] == rig.ANALYSIS]
    assert len(analysis) == 2
    # The chain's default play is the strat, passed by flag (the analysis
    # itself defaults to pvpoke). Pre-decision the default call carried no
    # flag.
    i = analysis[0].index('--policy')
    assert analysis[0][i + 1] == 'pogodives'
    # PvPoke play passes no flag. Pre-fix (ab416f1) it carried
    # '--policy pvpoke' and both watch views read the species as
    # '--policy pvpoke Metagross'.
    assert '--policy' not in analysis[1]
    assert analysis[1][-1] == 'Metagross'
    # Both watch views skip the flag and its value.
    import chain_status
    import iv_guides_status
    cmd = ' '.join(analysis[0])
    assert iv_guides_status._species_from_cmd(cmd) == 'Metagross'
    assert chain_status._ml_species_from_cmd(cmd) == 'Metagross'


def _main(monkeypatch, capsys, tmp_path, *args):
    pool = tmp_path / 'empty_pool.txt'
    pool.write_text('# nothing\n')
    monkeypatch.setattr(sys, 'argv', ['run_iv_guides.py', '--pool',
                                      str(pool), *args])
    monkeypatch.setattr(rig, 'physical_cores', lambda: 8)
    code = None
    try:
        rig.main()
    except SystemExit as e:
        code = e.code
    return code, capsys.readouterr().out


def test_preflight_still_aborts_on_oversubscription(monkeypatch, capsys,
                                                    tmp_path):
    for policy in ('pvpoke', 'pogodives'):
        code, _out = _main(monkeypatch, capsys, tmp_path, '--jobs', '2',
                           '--policy', policy)
        assert isinstance(code, str) and code.startswith('ABORT')


def test_preflight_passes_serial_and_prints_the_play(monkeypatch, capsys,
                                                     tmp_path):
    code, out = _main(monkeypatch, capsys, tmp_path, '--policy', 'pogodives')
    assert code is None
    assert 'Concurrency preflight: 1 job(s) x 8 workers/guide' in out
    assert 'Play on both seats: pogodives.' in out
    # The parsers' line keeps its exact form (bake_dashboard ML_COUNT).
    assert '\n0 species to generate.\n' in out


# --- verify_overnight: completeness + play ----------------------------------

def test_ml_guide_status_flags_missing_stale_and_wrong_play(tmp_path):
    def write(slug, body, mtime):
        p = tmp_path / f'{slug}_iv_envelope_all9.json'
        p.write_text(body)
        os.utime(p, (mtime, mtime))
    cutoff = 1_000_000
    write('old', '{}', cutoff - 10)
    write('plain', '{"species": "Plain"}', cutoff + 10)
    write('strat', '{"policy": "pogodives"}', cutoff + 10)
    write('broken', '{not json', cutoff + 10)
    species = ['Missing', 'Old', 'Plain', 'Strat', 'Broken']
    slug = str.lower
    missing, stale, wrong = vo.ml_guide_status(
        species, tmp_path, cutoff, slug, 'pvpoke')
    assert (missing, stale) == (['Missing'], ['Old'])
    # Pre-fix: a fresh strat guide passed under a PvPoke chain.
    assert wrong == ['Strat', 'Broken']
    _m, _s, wrong = vo.ml_guide_status(
        species, tmp_path, cutoff, slug, 'pogodives')
    assert wrong == ['Plain', 'Broken']
