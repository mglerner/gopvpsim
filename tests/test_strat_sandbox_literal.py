"""The sandbox builder's scripts against literal strat battles.

``deep_dive_lib.sandbox_cells.build`` re-sims each differing named cell of
a two-tier page on the strat tier with ``log=True``, transcribes the
battle into a pvpoke.com sandbox action script and hands the URL and the
battle to the offline verifier. tests/test_sandbox_cells.py pins which
cells get a script; this file pins WHAT each script is, so a builder that
re-sims less (reuses a sweep's battle, skips the PvPoke-tier re-sim,
copies across axes) must still emit the same scripts:

- every script == the action string of ONE fresh ``simulate(log=True)``
  of that cell with ``pogodives_dp`` on both seats (opponent IVs from the
  league rules, the focal's energy lead from its fast move);
- every URL handed to the verifier is the URL built from that battle and
  independently built ``PokeSpec`` s, and the battle handed beside it
  ends with that battle's score, energy and stat stages.

The node verifier is faked (every URL "replays"), as in
tests/test_sandbox_cells.py; the real replay is
tests/test_sandbox_cells_node.py (local_artifacts).
"""
import copy

from tests import strat_literal as L
from tests.conftest import load_deep_dive

dd = load_deep_dive()                         # scripts/ on sys.path
import pvpoke_links                           # noqa: E402
import pvpoke_sandbox as S                    # noqa: E402
from deep_dive_lib import sandbox_cells as X  # noqa: E402

from gopvpsim.pokemon import LEAGUE_CAPS      # noqa: E402


def _moves(label):
    fast, rest = label.split(' / ')
    return fast, rest.split(', ')


def _key_parts(key):
    """(moveset index, mode, l51) of a grid key '<mi>_<mode>[@51]'."""
    l51 = key.endswith('@51')
    base = key[:-3] if l51 else key
    mi, mode = base.split('_', 1)
    return int(mi), mode, l51


def _expected(state, key, iv, cell, opps):
    """(action string, URL, final (score, energy, stages)) of one cell from
    a literal strat battle."""
    league = state['league']
    shadow = bool(state.get('shadow'))
    mi, mode, l51 = _key_parts(key)
    md = state['moveset_data'][mi]
    fmoves = _moves(md['label'])
    a, d, s, lv = (md['meta_l51'] if l51 else md['meta'])[iv][:4]
    base, bait, lead, tier = L.parse(mode)
    assert tier == 'pogodives'
    n_opp = len(state['opponent_names'])
    si, oi = divmod(cell, n_opp)
    scen = state['shield_scenarios'][si]
    if (oi, base) not in opps:
        opps[(oi, base)] = L.opponent(state['opponent_names'][oi], league,
                                      base, moves=state['opp_movesets'][oi])
    opk, of, oc = opps[(oi, base)]
    e0 = L.lead_energy(lead, *fmoves)
    r, p0, p1 = L.battle(L.make_pokemon(state['species'], (a, d, s), lv,
                                        shadow),
                         fmoves, opk, (of, oc), scen,
                         L.policies('pogodives', bait), league, e0, log=True)
    acts, _auto = S.timeline_to_actions(
        r, p0, p1, partial_buffs=S.PAGE_LINK_PARTIAL_BUFFS)
    fspec = S.PokeSpec(pvpoke_links.species_id(state['species'], shadow),
                       fmoves[0], list(fmoves[1]), ivs=(a, d, s), level=lv)
    ospec = S.PokeSpec(pvpoke_links.species_id(opk.species, opk.shadow),
                       of, list(oc),
                       ivs=(opk.atk_iv, opk.def_iv, opk.sta_iv),
                       level=opk.level)
    if e0:
        fspec.start_hp, fspec.start_energy = 'full', e0
        ospec.start_hp, ospec.start_energy = 'full', 0
    url = S.sandbox_url(LEAGUE_CAPS[league], fspec, ospec, scen, acts,
                        move_ids=True)
    final = (r.pvpoke_score(0), r.energy_remaining[0],
             [(p.atk_stage, p.def_stage) for p in (p0, p1)])
    return S.action_str(acts), url, final


def test_every_script_is_the_literal_strat_battle(both_tier_axes_state,
                                                  monkeypatch):
    seen = []          # (url, result, stage0, stage1) handed to the check

    def verify(urls, **_k):
        start = len(seen)
        seen.extend([u, None, None, None] for u in urls)
        return [{'i': start + j} for j in range(len(urls))]

    def mismatches(rep, result, s0, s1):
        seen[rep['i']][1:] = [result, s0, s1]
        return []

    monkeypatch.setattr(S, 'verify_urls', verify)
    monkeypatch.setattr(S, 'replay_mismatches', mismatches)
    st = copy.deepcopy(both_tier_axes_state)
    sb = X.build(st, [dd.sp_rank_array(md['meta'])
                      for md in st['moveset_data']], commit='test')
    opps = {}
    want_urls = {}
    n = 0
    axes = set()
    for key, by_iv in sb['acts'].items():
        for iv, cells in by_iv.items():
            for cell, act in cells.items():
                w_act, url, final = _expected(st, key, int(iv), int(cell),
                                              opps)
                assert act == w_act, (key, iv, cell)
                want_urls.setdefault(url, final)
                n += 1
                axes.update(p for p in ('rank1', ':e1', ':e2', '@51',
                                        'nobait') if p in key)
    # Non-trivial: many scripts, on every axis, not all empty.
    assert n >= 200
    assert axes == {'rank1', ':e1', ':e2', '@51', 'nobait'}
    assert sum(a != '0' for k in sb['acts'].values() for c in k.values()
               for a in c.values()) >= 100
    # The verifier saw exactly these URLs (copies are not re-verified) and
    # was handed each URL's literal battle.
    got_urls = [u for u, *_ in seen]
    assert set(got_urls) == set(want_urls)
    for url, r, s0, s1 in seen:
        score, energy, stages = want_urls[url]
        assert (r.pvpoke_score(0), r.energy_remaining[0]) == (score, energy)
        assert [(s0.atk_stage, s0.def_stage),
                (s1.atk_stage, s1.def_stage)] == stages
