"""Two-tier blob guards (PLAN2 4.3 P6, CRITIQUE2 fix 16).

- ``verify_overnight.blob_tier_errors`` / ``two_tier_blob_errors``: a
  freshly baked blob of a dive the registry bakes on both policy tiers must
  carry the both-seat marker, a strat grid for every PvPoke-tier key,
  ``tier_diff``, the analysis tier the registry asked for, and (sandbox
  links on) a verified link on every page whose named spreads differ.
- ``deep_dive_rendering.drop_unmarked_strat_modes``: a re-render of a blob
  without the marker (the two live Cramorant blobs hold focal-only strat
  grids) drops those modes with a warning instead of rendering them as the
  strat or refusing the whole blob.
- ``run_website_dives.check_sandbox_preflight``: node / ``../pvpoke`` are
  checked once before the first dive when any dive bakes sandbox links.

Pre-fix values (the commit before P6): none of the three functions
existed. verify_overnight checked no blob at all (a two-tier dive whose
blob lost its strat grids, tier_diff or links passed the morning gate
green); replay_analysis.py rendered an unmarked blob's focal-only strat
grids as the strat tier (``opp_iv_modes`` kept all 8 Cramorant modes);
run_website_dives ran no sandbox preflight (a sandbox dive late in the
list failed only at its own start).
"""
import copy
import gzip
import os
import pickle
import sys

import pytest

from tests.conftest import load_deep_dive

dd = load_deep_dive()                       # puts scripts/ on sys.path
import deep_dive_rendering as R             # noqa: E402
import replay_analysis                      # noqa: E402
import run_website_dives as rwd             # noqa: E402
import verify_overnight as vo               # noqa: E402
from deep_dive_lib import sandbox_cells as SC  # noqa: E402
from deep_dive_lib import tier_diff as T    # noqa: E402

N_IV, N_SC, N_OPP = 4, 2, 3
N_CELLS = N_SC * N_OPP
PV_MODES = ['pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait']
ALL_MODES = [m for pm in PV_MODES for m in (pm, f'{pm}:pogodives')]


def _grid(seed):
    return [((seed * 7 + i * 13) % 1000) for i in range(N_IV * N_CELLS)]


def _state(n_movesets=2, diff=True):
    """A synthetic both-tier replay state as deep_dive dumps it: every
    PvPoke-tier grid has its strat twin (which differs in cell 0 of every
    spread when ``diff``), the marker, analysis_mode and tier_diff."""
    mds = []
    for mi in range(n_movesets):
        scores, energy = {}, {}
        for k, pm in enumerate(PV_MODES):
            pv = _grid(mi * 10 + k)
            st = list(pv)
            if diff:
                for iv in range(N_IV):
                    st[iv * N_CELLS] = (st[iv * N_CELLS] + 600) % 1000
            scores[pm], scores[f'{pm}:pogodives'] = pv, st
            e = [0] * len(pv)
            energy[pm], energy[f'{pm}:pogodives'] = e, list(e)
        mds.append({'label': f'm{mi}', 'scores': scores, 'energy': energy,
                    'scores_l51': {m: list(v) for m, v in scores.items()},
                    'meta': [[0] * 8] * N_IV})
    state = {
        'species': 'Malamar', 'league': 'great', 'shadow': False,
        'cup': None,
        'html_path': '/x/malamar-great-league/index.html',
        'shield_scenarios': [(0, 0), (1, 1)],
        'opponent_names': ['Azumarill', 'Medicham', 'Lanturn'],
        'opp_iv_modes': list(ALL_MODES),
        'analysis_mode': 'pvpoke:pogodives',
        'moveset_data': mds,
        'strat_seats': 'both',
        'cli_args_str': 'python scripts/deep_dive.py Malamar --policy both',
    }
    state['tier_diff'] = T.state_tier_diff(state)
    return state


def _sandbox(state, link=True, codes=''):
    """A payload naming spreads 0 and 1 of every moveset; ``link`` puts one
    verified script on each moveset's first differing cell, ``codes`` one
    refusal per code on the following cells."""
    acts, none = {}, {}
    for mi in range(len(state['moveset_data'])):
        sk = R.score_key(mi, 'pvpoke:pogodives')
        if link:
            SC._put(acts, sk, 0, 0, '1-0')
        for j, c in enumerate(codes):
            SC._put(none, sk, 1, j, c)
    return {'v': 1, 'pvpoke': 'test', 'ivs': [0, 1],
            'ivsByMoveset': {mi: [0, 1]
                             for mi in range(len(state['moveset_data']))},
            'acts': acts, 'none': none}


# ---------------------------------------------------------------------------
# blob_tier_errors: one check per removed field, named
# ---------------------------------------------------------------------------

def test_complete_both_tier_blob_is_clean():
    st = _state()
    assert st['tier_diff'] and any(any(e['n']) for e in st['tier_diff'].values())
    assert vo.blob_tier_errors(st, policy='both',
                               analysis_tier='pogodives') == []
    st['sandbox'] = _sandbox(st)
    assert vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives',
                               sandbox=True) == []


def test_missing_marker_is_named():
    st = _state()
    del st['strat_seats']
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives')
    assert len(errs) == 1 and 'strat_seats' in errs[0]
    # Also on a dive the registry does not call two-tier: strat grids
    # without the marker are wrong wherever they are.
    assert any('strat_seats' in e for e in vo.blob_tier_errors(st))


def test_missing_strat_grid_names_the_key():
    st = _state()
    for md in st['moveset_data']:
        del md['scores_l51']['rank1:nobait:pogodives']
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives')
    assert len(errs) == 1, errs
    assert 'no strat grid for 2 of 16' in errs[0]
    assert '0_rank1:nobait@51' in errs[0] and '1_rank1:nobait@51' in errs[0]


def test_single_tier_blob_on_a_both_dive_fails():
    """A resumed chain that left a PvPoke-only blob for a two-tier dive."""
    st = _state()
    st['opp_iv_modes'] = list(PV_MODES)
    for k in ('strat_seats', 'tier_diff'):
        del st[k]
    st['analysis_mode'] = 'pvpoke'
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives')
    assert any('no strat grid for 16 of 16' in e for e in errs), errs
    assert any('tier_diff' in e for e in errs)
    assert any("not on the 'pogodives' tier" in e for e in errs)
    # Neutral for today's single-tier dives: the same blob on the PvPoke
    # policy and analysis tier is clean.
    assert vo.blob_tier_errors(st) == []


@pytest.mark.parametrize('field', ['tier_diff', 'analysis_mode'])
def test_missing_field_is_named(field):
    st = _state()
    del st[field]
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives')
    assert len(errs) == 1 and field in errs[0], errs


def test_analysis_tier_mismatch_is_named():
    st = _state()
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pvpoke')
    assert len(errs) == 1 and "'pvpoke:pogodives'" in errs[0], errs


# ---------------------------------------------------------------------------
# Sandbox links
# ---------------------------------------------------------------------------

def _sb_errs(st, **kw):
    return vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives',
                               **kw)


def test_sandbox_on_and_no_payload_fails():
    st = _state()
    errs = _sb_errs(st, sandbox=True)
    assert len(errs) == 1 and 'no sandbox payload' in errs[0]
    # The flag is read from the blob's own command line too.
    st['cli_args_str'] += ' --sandbox-links'
    assert _sb_errs(st) == errs
    # Sandbox off: no payload is expected.
    st['cli_args_str'] = 'python scripts/deep_dive.py Malamar --policy both'
    assert _sb_errs(st) == []


def test_zero_links_with_differences_fails_per_moveset():
    st = _state()
    st['sandbox'] = _sandbox(st, link=False, codes='v')
    errs = _sb_errs(st, sandbox=True)
    assert len(errs) == 2, errs
    assert errs[0].startswith('moveset 0: 16 differing named cells and 0 '
                              'sandbox links')
    assert "'v': 1" in errs[0]
    # No refusals at all (a silent node failure that wrote nothing) fails
    # too.
    st['sandbox'] = _sandbox(st, link=False)
    assert len(_sb_errs(st, sandbox=True)) == 2
    # One link per page is enough.
    st['sandbox'] = _sandbox(st, link=True, codes='v')
    assert _sb_errs(st, sandbox=True) == []


def test_structural_refusals_only_is_not_an_error():
    """The builder's own exemption (sandbox_cells._report): a page whose
    every refusal is structural legitimately carries no link."""
    st = _state()
    st['sandbox'] = _sandbox(st, link=False, codes='mc')
    assert _sb_errs(st, sandbox=True) == []
    st['sandbox'] = _sandbox(st, link=False, codes='mv')
    assert len(_sb_errs(st, sandbox=True)) == 2


def test_tiers_equal_needs_no_link():
    st = _state(diff=False)
    assert T.no_difference(st['tier_diff'])
    assert _sb_errs(st, sandbox=True) == []


def test_cap_that_left_no_spread_fails():
    st = _state()
    st['sandbox'] = _sandbox(st)
    st['sandbox']['ivsByMoveset'][1] = []
    errs = _sb_errs(st, sandbox=True)
    assert errs == ['moveset 1: sandbox payload names no spread']


def test_real_both_tier_state_is_clean(both_tier_state):
    """Positive control on a real deep_dive state (BOTH_TIER_ARGS: --policy
    both --analysis-tier pogodives): the guard accepts what the dive
    writes, and fails it once a strat grid is gone."""
    st = both_tier_state
    assert st['tier_diff']
    assert vo.blob_tier_errors(st, policy='both',
                               analysis_tier='pogodives') == []
    st = copy.deepcopy(st)
    st['moveset_data'][0]['scores'].pop('pvpoke:pogodives')
    errs = vo.blob_tier_errors(st, policy='both', analysis_tier='pogodives')
    assert any('0_pvpoke' in e and 'no strat grid' in e for e in errs)


# ---------------------------------------------------------------------------
# two_tier_blob_errors: the registry -> blob walk on tmp dirs
# ---------------------------------------------------------------------------

def _dive(slug, policy=None, **keys):
    """A registry dive; ``keys`` are per-dive overrides (``analysis_tier``,
    ``sandbox_links``). Without ``policy`` it takes the registry's tier rule
    (dive_registry.DEFAULT_POLICY: both tiers, strat analysis, links)."""
    d = {'species': 'Malamar', 'league': 'great', 'slug': slug,
         'html_base': 'index.html', 'opponents_file': 'x.txt', **keys}
    if policy:
        d['policy'] = policy
    return d


# A two-tier dive analysed on PvPoke play, without sandbox links: the
# registry shape before PLAN2 R1, kept as a per-dive override.
_PV_ANALYSIS = dict(analysis_tier='pvpoke', sandbox_links=False)


def _write_blob(replay, name, state, mtime=None):
    p = replay / name
    with gzip.open(p, 'wb') as fh:
        pickle.dump(state, fh)
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def test_registry_walk_checks_only_two_tier_dives(tmp_path):
    web, replay = tmp_path / 'website', tmp_path / 'replay'
    replay.mkdir()
    slug = 'malamar-great-league'
    (web / slug).mkdir(parents=True)
    st = _state()
    st['html_path'] = str(web / slug / 'index.html')
    _write_blob(replay, '20261216_010000_Malamar_great.replay.pkl.gz', st,
                mtime=1000)
    dirs = [web / slug]
    # A dive overridden to one PvPoke tier: not loaded, nothing checked.
    errs, n = vo.two_tier_blob_errors(dirs, 0, replay,
                                      [_dive(slug, 'pvpoke')])
    assert (errs, n) == ([], 0)
    # Two-tier: the blob is found and clean (no --analysis-tier in the
    # registry command -> the PvPoke analysis tier is expected).
    st['analysis_mode'] = 'pvpoke'
    _write_blob(replay, '20261216_010000_Malamar_great.replay.pkl.gz', st,
                mtime=1000)
    pv = _dive(slug, 'both', **_PV_ANALYSIS)
    errs, n = vo.two_tier_blob_errors(dirs, 0, replay, [pv])
    assert (errs, n) == ([], 1)
    # The registry default asks for the strat analysis: the same blob fails
    # on its tier, by name.
    errs, n = vo.two_tier_blob_errors(dirs, 0, replay, [_dive(slug)])
    assert n == 1 and any("'pogodives' tier the registry asked" in e
                          for e in errs)
    # Drop the marker: the error names the dive and the blob.
    del st['strat_seats']
    _write_blob(replay, '20261216_020000_Malamar_great.replay.pkl.gz', st,
                mtime=2000)
    errs, n = vo.two_tier_blob_errors(dirs, 0, replay, [pv])
    assert n == 1 and len(errs) == 1
    assert errs[0].startswith(
        f'{slug} (20261216_020000_Malamar_great.replay.pkl.gz): ')
    assert 'strat_seats' in errs[0]


def test_registry_walk_newest_fresh_blob_of_the_dir(tmp_path):
    """The newest blob since the cutoff whose html_path is the dive's dir;
    an older or other-dir blob of the same species is not taken, and a
    two-tier dir with no fresh blob is an error."""
    web, replay = tmp_path / 'website', tmp_path / 'replay'
    replay.mkdir()
    slug, other = 'malamar-great-league', 'malamar-x-great-league'
    for s in (slug, other):
        (web / s).mkdir(parents=True)
    good = _state()
    good['analysis_mode'] = 'pvpoke'
    good['html_path'] = str(web / slug / 'index.html')
    bad = copy.deepcopy(good)
    del bad['tier_diff']
    _write_blob(replay, '20261216_010000_Malamar_great.replay.pkl.gz', good,
                mtime=2000)
    # Newer, same file slug, but another dive's dir.
    bad_other = dict(bad, html_path=str(web / other / 'index.html'))
    _write_blob(replay, '20261216_030000_Malamar_great.replay.pkl.gz',
                bad_other, mtime=3000)
    # Bad blob of THIS dir, but from before the chain.
    _write_blob(replay, '20261215_010000_Malamar_great.replay.pkl.gz', bad,
                mtime=500)
    dives = [_dive(slug, 'both', **_PV_ANALYSIS),
             _dive(other, 'both', **_PV_ANALYSIS)]
    errs, n = vo.two_tier_blob_errors([web / slug], 1000, replay, dives)
    assert (errs, n) == ([], 1)
    errs, n = vo.two_tier_blob_errors([web / other], 1000, replay, dives)
    assert n == 1 and 'tier_diff' in errs[0]
    errs, n = vo.two_tier_blob_errors([web / slug], 5000, replay, dives)
    assert n == 0 and errs == [f'{slug}: two-tier dive has no replay blob '
                               f'written this chain (Malamar_great)']


def test_registry_cramorant_dives_are_the_two_tier_ones():
    """The walk loads blobs for the Cramorant dives (positive control that
    the gate is live; floor, not ==). Since PLAN2 R1 every registry dive is
    two-tier (tests/test_registry_tier_rule.py)."""
    two = [d['slug'] for d in rwd.DIVES
           if vo._cmd_flag(rwd.build_command(d), '--policy',
                           'pvpoke') != 'pvpoke']
    assert {'cramorant-great-league', 'cramorant-ultra-league'} <= set(two)


# ---------------------------------------------------------------------------
# Re-render: unmarked strat modes are dropped, with a warning
# ---------------------------------------------------------------------------

def test_drop_unmarked_strat_modes():
    st = _state()
    marked = copy.deepcopy(st)
    assert R.drop_unmarked_strat_modes(marked) == []      # differential
    assert marked == st
    del st['strat_seats']
    pv_before = copy.deepcopy(
        {m: st['moveset_data'][0]['scores'][m] for m in PV_MODES})
    dropped = R.drop_unmarked_strat_modes(st)
    assert dropped == [m for m in ALL_MODES if m not in PV_MODES]
    assert st['opp_iv_modes'] == PV_MODES
    for md in st['moveset_data']:
        for name in ('scores', 'energy', 'scores_l51'):
            assert sorted(md[name]) == sorted(PV_MODES)
    assert {m: st['moveset_data'][0]['scores'][m]
            for m in PV_MODES} == pv_before
    # A single-tier state is untouched.
    single = copy.deepcopy(st)
    assert R.drop_unmarked_strat_modes(single) == [] and single == st


def test_drop_refuses_an_all_strat_blob():
    st = _state()
    del st['strat_seats']
    st['opp_iv_modes'] = [m for m in ALL_MODES if m not in PV_MODES]
    before = copy.deepcopy(st)
    with pytest.raises(ValueError, match='nothing to render'):
        R.drop_unmarked_strat_modes(st)
    assert st == before


def test_replay_analysis_drops_with_a_warning(monkeypatch, tmp_path, capsys):
    """replay_analysis.main on an unmarked blob renders the PvPoke modes
    only and logs the dropped ones (pre-fix: all 8 modes reached the
    render)."""
    st = _state()
    del st['strat_seats'], st['analysis_mode'], st['tier_diff']
    st['card_path'] = None
    blob = tmp_path / 'b.replay.pkl.gz'
    seen = {}
    monkeypatch.setattr(dd, 'load_replay_state', lambda p: copy.deepcopy(st))
    monkeypatch.setattr(dd, 'render_dive_html',
                        lambda s: seen.setdefault('state', s))
    monkeypatch.setattr(sys, 'argv', ['replay_analysis.py', str(blob),
                                      '--html', str(tmp_path / 'o.html')])
    replay_analysis.main()
    assert seen['state']['opp_iv_modes'] == PV_MODES
    assert 'Dropped 4 strat modes' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# run_website_dives: sandbox preflight before the first dive
# ---------------------------------------------------------------------------

def test_sandbox_preflight_runs_only_when_a_dive_needs_it(monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        raise SC.SandboxBuildError('node is not on PATH')

    monkeypatch.setattr(SC, 'preflight', fake)
    plain = _dive('malamar-great-league', 'both', sandbox_links=False)
    assert rwd.check_sandbox_preflight([plain]) is None and calls == []
    linked = dict(plain, extra_args=['--sandbox-links'])
    with pytest.raises(ValueError, match='Sandbox-link preflight failed: '
                                         'node is not on PATH'):
        rwd.check_sandbox_preflight([plain, linked])
    assert calls == [1]
    monkeypatch.setattr(SC, 'preflight', lambda: 'abc123')
    assert rwd.check_sandbox_preflight([linked]) == 'abc123'


def test_dry_run_skips_the_sandbox_preflight(monkeypatch, capsys):
    """--dry-run prints commands and runs nothing, so it needs no node or
    ../pvpoke (P6 review nit; pre-fix main() raised the preflight's
    ValueError under --dry-run)."""
    def fake():
        raise SC.SandboxBuildError('node is not on PATH')

    linked = dict(_dive('malamar-great-league', 'both'),
                  extra_args=['--sandbox-links'])
    monkeypatch.setattr(SC, 'preflight', fake)
    monkeypatch.setattr(rwd, 'DIVES', [linked])
    for name in ('check_cup_slugs', 'check_override_keys'):
        monkeypatch.setattr(rwd, name, lambda dives: None)
    monkeypatch.setattr(rwd, 'check_opponent_pools', lambda **kw: None)
    monkeypatch.setattr(rwd.subprocess, 'run',
                        lambda *a, **k: pytest.fail('a dry run ran a dive'))
    monkeypatch.setattr(sys, 'argv', ['run_website_dives.py', '--dry-run'])
    rwd.main()
    assert '--sandbox-links' in capsys.readouterr().out
    # the real run still checks first
    monkeypatch.setattr(sys, 'argv', ['run_website_dives.py'])
    with pytest.raises(ValueError, match='Sandbox-link preflight failed'):
        rwd.main()
