"""Bake-time sandbox scripts (PLAN2 4.2 / X2) replayed through PvPoke.

Needs node + the ../pvpoke checkout (the offline verifier), hence
local_artifacts; skips cleanly without them. The pure-Python half is
tests/test_sandbox_cells.py.

On the both-tier Malamar fixture (conftest both_tier_state): every emitted
script, put into the URL the page builds (pinned ``-4-4-1-1`` spreads,
move-id moves), replays to the strat grid's cell; a corrupted script is
refused ``v``; the build is non-trivial. Pre-fix (the commit before X2):
no builder, no scripts.
"""
import copy
import shutil
from pathlib import Path

import pytest

from tests.conftest import load_deep_dive

pytestmark = pytest.mark.local_artifacts

_PVPOKE = Path(__file__).resolve().parents[2] / 'pvpoke'
if not (_PVPOKE / 'src' / 'data' / 'gamemaster.json').exists():
    pytest.skip('../pvpoke checkout not present', allow_module_level=True)
if shutil.which('node') is None:
    pytest.skip('node not on PATH', allow_module_level=True)

dd = load_deep_dive()
import deep_dive_rendering as R               # noqa: E402
import pvpoke_links                           # noqa: E402
import pvpoke_sandbox as S                    # noqa: E402
from deep_dive_lib import sandbox_cells as X  # noqa: E402
from deep_dive_lib.opponents import (parse_opponent_spec,  # noqa: E402
                                     resolve_opp_ivs)
from gopvpsim.pokemon import LEAGUE_CAPS, Pokemon  # noqa: E402


def _sp_ranks(state):
    return [dd.sp_rank_array(md['meta']) for md in state['moveset_data']]


@pytest.fixture(scope='module')
def built(both_tier_state):
    st = copy.deepcopy(both_tier_state)
    return st, X.build(st, _sp_ranks(st))


def _codes(sb):
    return [c for k in sb['none'].values() for v in k.values()
            for c in v.values()]


def _links(sb):
    return [(sk, int(iv), int(cell), a) for sk, by in sb['acts'].items()
            for iv, cells in by.items() for cell, a in cells.items()]


def test_every_script_replays_to_its_grid_cell(built):
    """Independently of the builder's own check: each script, in the URL
    the page builds from DATA (focal ``-4-4-1-1``, opponent IVs by mode,
    move ids), gives PvPoke the focal score in the strat grid."""
    st, sb = built
    links = _links(sb)
    assert len(links) >= 20                    # non-trivial
    assert 'g' not in _codes(sb) and 'v' not in _codes(sb)
    assert len(sb['pvpoke']) == 40             # the checkout's commit
    league, cp = st['league'], LEAGUE_CAPS[st['league']]
    n_opp = len(st['opponent_names'])
    n_cells = len(st['shield_scenarios']) * n_opp
    urls, want = [], []
    for sk, iv, cell, acts in links:
        mi, mode, _l51 = X._split_key(sk)
        md = st['moveset_data'][mi]
        fast, charged = R.parse_moveset_label(md['label'])
        a, d, s, lv = md['meta'][iv][:4]
        si, oi = divmod(cell, n_opp)
        clean, _v, shadow = parse_opponent_spec(st['opponent_names'][oi])
        oa, od, os_ = resolve_opp_ivs(clean, league, shadow,
                                      R.parse_mode(mode)[0])
        olv = Pokemon.at_best_level(clean, oa, od, os_, league=league,
                                    shadow=shadow).level
        ofast, ocharged = st['opp_movesets'][oi]
        p1 = S.PokeSpec(pvpoke_links.species_id(st['species'], False), fast,
                        list(charged), ivs=(a, d, s), level=lv)
        p2 = S.PokeSpec(pvpoke_links.species_id(clean, shadow), ofast,
                        list(ocharged), ivs=(oa, od, os_), level=olv)
        urls.append(S.sandbox_url(cp, p1, p2, st['shield_scenarios'][si],
                                  acts, move_ids=True))
        want.append(md['scores'][mode][iv * n_cells + cell])
    reps = S.verify_urls(urls)
    got = [round(r['score'][0]) for r in reps]
    assert got == want


def test_a_corrupted_script_is_refused_v(both_tier_state, built,
                                         monkeypatch):
    """Drop the last action of the first non-empty script: that one cell
    lands in ``none`` with code ``v``; every other cell is unchanged."""
    _st, honest = built
    real = S.timeline_to_actions
    done = []

    def corrupt(r, p0, p1, **k):
        acts, auto = real(r, p0, p1, **k)
        if acts and not done:
            done.append(1)
            return acts[:-1], auto
        return acts, auto

    monkeypatch.setattr(S, 'timeline_to_actions', corrupt)
    st = copy.deepcopy(both_tier_state)
    sb = X.build(st, _sp_ranks(st))
    assert done
    assert _codes(sb).count('v') == _codes(honest).count('v') + 1
    assert len(_links(sb)) == len(_links(honest)) - 1
    assert set(_links(sb)) < set(_links(honest))


def test_the_flag_bakes_the_payload_into_the_state(tmp_path):
    """``--sandbox-links`` through deep_dive.main (cache off, blob under
    tmp): the state carries the payload, with verified scripts."""
    from tests.conftest import (BOTH_TIER_ARGS, BOTH_TIER_OPPONENTS,
                                _capture_dive_state)
    opp_file = tmp_path / 'opps.txt'
    opp_file.write_text('\n'.join(BOTH_TIER_OPPONENTS) + '\n')
    st = _capture_dive_state(tmp_path, BOTH_TIER_ARGS + [
        '--opponents-file', str(opp_file), '--sandbox-links',
        '--no-replay-dump'])
    sb = st['sandbox']
    assert sb['v'] == X.SANDBOX_VERSION and len(_links(sb)) >= 20


def test_every_axis_replays(both_tier_axes_state):
    """Opp-IV rank1, energy lead (the hp/energy URL segment) and @51 keys
    all verify through PvPoke: links on each axis, no 'v' or 'g'."""
    st = copy.deepcopy(both_tier_axes_state)
    sb = X.build(st, _sp_ranks(st))
    codes = _codes(sb)
    assert 'g' not in codes and 'v' not in codes
    keys = {sk for sk, _iv, _c, _a in _links(sb)}
    for part in ('rank1', ':e1', ':e2', '@51', 'nobait'):
        assert sum(part in k for k in keys) >= 2, part
    assert len(_links(sb)) >= 200
