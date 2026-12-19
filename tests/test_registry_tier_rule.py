"""The registry's tier rule (PLAN2 R1, the owner's D2/D1 switch).

Every website dive, cups included, bakes both policy tiers, computes its
analysis on the PoGoDives strat and carries sandbox links:
``dive_registry.DEFAULT_POLICY`` / ``DEFAULT_ANALYSIS_TIER`` /
``DEFAULT_SANDBOX_LINKS``, applied by ``run_website_dives.build_command``.

Pre-fix (recorded 2026-12-16 at c6d3748): of 188 registry dives, 2 command
lines carried ``--policy both`` (the Cramorant pins), 0 carried
``--analysis-tier pogodives`` and 0 ``--sandbox-links``;
``run_website_dives.py --dry-run | grep -c -- "--analysis-tier pogodives"``
printed 0.

Also here: the auto-generated narrative's headline numbers follow the
play the page opens on (generate_article._load_one_dive_file). Pre-fix they
were always PvPoke play, so a strat-default page quoted the other tier.
"""
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import dive_registry as dr  # noqa: E402
import run_website_dives as rwd  # noqa: E402
from tests.conftest import load_script  # noqa: E402
from deep_dive_lib import sandbox_cells as SC  # noqa: E402
from deep_dive_lib.score_pack import pack_u16  # noqa: E402
from gopvpsim.data import SPECIES_VARIANTS  # noqa: E402

FLAGS = (('--policy', 'both'), ('--analysis-tier', 'pogodives'),
         ('--sandbox-links', None))


def _values(cmd, flag):
    return [cmd[i + 1] if i + 1 < len(cmd) else None
            for i, a in enumerate(cmd) if a == flag]


def test_every_registry_command_carries_the_tier_flags_once():
    dives = rwd.DIVES
    assert len(dives) >= 150                    # 188 on 2026-12-16
    assert any(d.get('cup') for d in dives)     # cups are covered
    assert any(d.get('policy') for d in dives)  # and the Cramorant pins
    for d in dives:
        cmd = rwd.build_command(d, dives)
        for flag, want in FLAGS:
            if flag == '--sandbox-links' and d['species'] in SPECIES_VARIANTS:
                continue
            assert cmd.count(flag) == 1, (d['slug'], flag)
            if want is not None:
                assert _values(cmd, flag) == [want], (d['slug'], flag)


def test_dry_run_prints_the_analysis_tier_on_every_dive(monkeypatch, capsys):
    """The pre-dive checklist trigger, run in-process: the count of dry-run
    lines with ``--analysis-tier pogodives`` equals the dive count, and the
    dry run needs no node or ../pvpoke (no preflight call)."""
    def no_preflight():
        pytest.fail('a dry run ran the sandbox preflight')

    monkeypatch.setattr(SC, 'preflight', no_preflight)
    monkeypatch.setattr(rwd, 'check_opponent_pools', lambda **kw: None)
    monkeypatch.setattr(rwd.subprocess, 'run',
                        lambda *a, **k: pytest.fail('a dry run ran a dive'))
    monkeypatch.setattr(sys, 'argv', ['run_website_dives.py', '--dry-run'])
    rwd.main()
    out = capsys.readouterr().out.splitlines()
    n = sum('--analysis-tier pogodives' in line for line in out)
    assert n == len(rwd.DIVES) and n >= 150
    assert sum('--sandbox-links' in line for line in out) == n - len(
        [d for d in rwd.DIVES if d['species'] in SPECIES_VARIANTS])


def test_no_sandbox_links_for_a_focal_pvpoke_cannot_name():
    """A synthetic variant ('Minior (Core only)') has no PvPoke species id,
    so sandbox_cells.build raises on it. Pre-fix (2026-12-19 bake, dive
    110 of 188): both Core-only dives carried --sandbox-links and the chain
    stopped on 'no PvPoke species id for Minior (Core only)'."""
    import pvpoke_links
    linked = [d for d in rwd.DIVES
              if '--sandbox-links' in rwd.build_command(d, rwd.DIVES)]
    assert len(linked) >= 150
    assert pvpoke_links.species_id('Minior (Core)', False) == 'minior_core'
    unnamed = [d['slug'] for d in linked
               if pvpoke_links.species_id(d['species'],
                                          bool(d.get('shadow'))) is None]
    assert unnamed == []
    off = [d['slug'] for d in rwd.DIVES if d not in linked]
    assert sorted(off) == ['minior-core-only-great-league',
                           'minior-core-only-ultra-league']


def _cmd(**keys):
    d = {'species': 'Malamar', 'league': 'great', 'slug': 'x-great-league',
         'html_base': 'index.html', 'opponents_file': 'x.txt', **keys}
    return rwd.build_command(d)


def test_per_dive_overrides():
    # One PvPoke tier: neither the analysis tier nor the links (deep_dive.py
    # refuses both without the strat grids).
    cmd = _cmd(policy='pvpoke')
    assert not any(f in cmd for f, _ in FLAGS)
    # Strat only: the analysis tier, no links (they need two tiers).
    cmd = _cmd(policy='pogodives')
    assert _values(cmd, '--policy') == ['pogodives']
    assert _values(cmd, '--analysis-tier') == ['pogodives']
    assert '--sandbox-links' not in cmd
    # Both tiers on PvPoke analysis, links off.
    cmd = _cmd(analysis_tier='pvpoke', sandbox_links=False)
    assert _values(cmd, '--policy') == ['both']
    assert '--analysis-tier' not in cmd and '--sandbox-links' not in cmd


def test_extra_dives_carry_the_override_keys(monkeypatch):
    extra = dict(dr.EXTRA_DIVES[0], analysis_tier='pvpoke',
                 sandbox_links=False)
    monkeypatch.setattr(dr, 'EXTRA_DIVES', [extra])
    d = [x for x in dr.derive_dives(extra['league'])
         if x['slug'] == extra['slug']]
    assert len(d) == 1
    assert (d[0]['analysis_tier'], d[0]['sandbox_links']) == ('pvpoke', False)


# -- the narrative's headline numbers follow the page's default play ---------

def _page(tmp_path, analysis_mode):
    # 1 IV x 1 scenario x 4 opponents. PvPoke play wins 1 of 4, the strat 3.
    pv, strat = [600, 400, 400, 400], [600, 600, 600, 400]
    data = {'movesets': [{'label': 'A / B, C'}], 'nIvs': 1,
            'nScenarios': 1, 'nOpponents': 4, 'scenarios': ['1-1'],
            'opponents': ['a', 'b', 'c', 'd']}
    if analysis_mode:
        data['analysisMode'] = analysis_mode
    sgz = {'0_pvpoke': pack_u16(pv),
           '0_pvpoke:pogodives': pack_u16(strat)}
    p = tmp_path / 'index.html'
    p.write_text(f'var DATA = {json.dumps(data)};\n'
                 f'var SCORES_GZ = {json.dumps(sgz)};\n')
    return p


def test_narrative_win_rate_follows_the_analysis_mode(tmp_path):
    ga = load_script('generate_article')
    got = ga._load_one_dive_file(_page(tmp_path, 'pvpoke:pogodives'))
    # Pre-fix: 0.25 (the PvPoke-play grid on a strat-default page).
    assert got['win_rate'] == 0.75
    assert got['per_opponent_win_rate'] == [1.0, 1.0, 1.0, 0.0]
    assert got['variants']['pvpoke']['win_rate'] == 0.25   # unchanged
    # A single-tier / PvPoke-analysis page is unchanged.
    for am in (None, 'pvpoke'):
        assert ga._load_one_dive_file(_page(tmp_path, am))['win_rate'] == 0.25
