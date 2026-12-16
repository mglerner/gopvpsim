"""pvpoke_sandbox X1 (PLAN2 4.3), pure Python: no node, no ../pvpoke.

- timeline_to_actions reads BattleResult.charged_events when present, so a
  mirror is transcribed instead of refused; on non-mirrors the display
  parse runs as well and must agree (a live cross-check).
- move-id URL segments (the form the dive pages' cmpBattleUrl builds) and
  the SandboxLinkRefused codes.
- replay_mismatches, the comparison that makes partial_buffs='assume_none'
  safe (final stat stages, not only score and HP).

The node round trips are in tests/test_pvpoke_sandbox.py (local_artifacts).

FAILING-FIRST RECORD (before X1): timeline_to_actions raised ValueError on
every mirror below, ignored charged_events (so a corrupted event changed
nothing), and SandboxLinkRefused, move_id_str, sandbox_url(move_ids=...)
and replay_mismatches did not exist.
"""
import dataclasses
import functools
import sys
import types
from pathlib import Path

import pytest

from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate

from .test_charged_events import _PAIRS, _lapras_cancel_cell
from .test_strat_threat_override import _gl_mon

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pvpoke_sandbox as S  # noqa: E402


def _display_only(r):
    """The same result as an old caller would hand it in: no events."""
    return types.SimpleNamespace(timeline=r.timeline)


def _non_mirror_cells():
    cells = []
    for x, y in _PAIRS:
        a, b = _gl_mon(x), _gl_mon(y)
        for pol in (pvpoke_dp, pogodives_dp):
            for si in range(9):
                s0, s1 = divmod(si, 3)
                a.reset_for_battle(s0, b)
                b.reset_for_battle(s1, a)
                r = simulate(a, b, charged_policy_0=pol, charged_policy_1=pol,
                             log=True)
                cells.append((a, b, r))
    cells.append(_lapras_cancel_cell())
    return cells


def test_events_path_equals_display_path_on_non_mirrors():
    """Differential: on non-mirror battles (Cramorant missiles and form
    change, Aegislash, Mimikyu, a self-debuffer, the UL CMP-cancel cell)
    the events route returns exactly what the display-only route returned
    before X1, actions and auto-fired list alike."""
    n_acts = n_auto = n_cells = 0
    for a, b, r in _non_mirror_cells():
        assert r.charged_events
        got = S.timeline_to_actions(r, a, b, partial_buffs='assume_none')
        old = S.timeline_to_actions(_display_only(r), a, b,
                                    partial_buffs='assume_none')
        assert got == old
        n_acts += len(got[0])
        n_auto += len(got[1])
        n_cells += 1
    assert n_cells == len(_PAIRS) * 18 + 1
    # Measured at X1: 465 actions, 13 auto-fired missiles. Floors below.
    assert n_acts >= 350, n_acts
    assert n_auto >= 8, n_auto


def test_events_and_display_log_must_agree():
    """The display parse is a live cross-check on non-mirrors: an event
    with the wrong actor, or the wrong shield flag, is a hard error.
    Pre-X1 the events were not read, so neither corruption raised."""
    a, b, r = _lapras_cancel_cell()
    i = next(k for k, e in enumerate(r.charged_events)
             if e.cancelled is None and 'GULP' not in e.move_id)
    for field, value in (('actor', 1 - r.charged_events[i].actor),
                         ('shielded', not r.charged_events[i].shielded)):
        bad = list(r.charged_events)
        bad[i] = bad[i]._replace(**{field: value})
        broken = dataclasses.replace(r, charged_events=bad)
        with pytest.raises(ValueError, match='disagree'):
            S.timeline_to_actions(broken, a, b)
    # positive control: the uncorrupted result encodes
    assert S.timeline_to_actions(r, a, b)[0]


def _mirror_cells(display, policies):
    for pol in policies:
        for si in range(9):
            s0, s1 = divmod(si, 3)
            a, b = _gl_mon(display), _gl_mon(display)
            a.reset_for_battle(s0, b)
            b.reset_for_battle(s1, a)
            r = simulate(a, b, charged_policy_0=pol, charged_policy_1=pol,
                         log=True)
            yield a, b, r, (s0, s1)


@pytest.mark.parametrize('display', ['Malamar', 'Cramorant'])
def test_mirror_is_transcribed_from_events(display):
    """A mirror (Malamar; Cramorant, whose missiles fire on both sides) is
    no longer refused: the actions come from the events. Checks that do
    not use the events' actors: each side's shields spent equal the
    shielded actions the OTHER side threw, and the actions equal what the
    display route gives with actors=. The display-only result still
    refuses, with code 'm'. Pre-X1: ValueError on every cell."""
    pols = (pvpoke_dp, pogodives_dp,
            functools.partial(pvpoke_dp, bait_shields=False))
    n_acts = 0
    actors_seen = set()
    for a, b, r, start in _mirror_cells(display, pols):
        acts, auto = S.timeline_to_actions(r, a, b,
                                           partial_buffs='assume_none')
        for side in (0, 1):
            spent = start[side] - r.shields_remaining[side]
            assert spent == sum(x.shielded for x in acts
                                if x.actor == 1 - side), (start, acts)
        actors = [e.actor for e in r.charged_events
                  if not e.move_id.startswith('GULP_MISSILE')
                  and (e.cancelled is None
                       or e.cancelled in S._CANCEL_REPLAYABLE)]
        assert (acts, auto) == S.timeline_to_actions(
            r, a, b, actors=actors, partial_buffs='assume_none')
        with pytest.raises(S.SandboxLinkRefused) as exc:
            S.timeline_to_actions(_display_only(r), a, b,
                                  partial_buffs='assume_none')
        assert exc.value.code == 'm'
        n_acts += len(acts)
        actors_seen |= {x.actor for x in acts}
    assert actors_seen == {0, 1}
    # Measured at X1: Malamar 164, Cramorant 114 actions over 27 cells.
    assert n_acts >= 100, n_acts


def test_move_id_segments_and_refusal_codes():
    """move_ids=True emits FAST-CHARGED1-CHARGED2[-CHARGED3] (what
    cmpBattleUrl builds, via pvpoke_links.moveset_segment); a one-move set
    is refused with code 'c'; a level-cap segment on a sandbox link with
    code 'l' (still a ValueError, as before)."""
    p1 = S.PokeSpec('cramorant', 'PECK', ['DIVE', 'FLY'], ivs=(5, 15, 13),
                    level=26)
    p2 = S.PokeSpec('azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'],
                    ivs=(4, 15, 13), level=43)
    acts = [S.Action(turn=15, actor=0)]
    url = S.sandbox_url(1500, p1, p2, (1, 2), acts, move_ids=True)
    assert url == ('https://pvpoke.com/battle/sandbox/1500/'
                   'cramorant-26-5-15-13-4-4-1-1/azumarill-43-4-15-13-4-4-1-1/'
                   '12/PECK-DIVE-FLY/BUBBLE-ICE_BEAM-PLAY_ROUGH/15.100000/')
    plain = S.plain_battle_url(1500, p1, p2, (1, 2), move_ids=True)
    assert plain.endswith('/12/PECK-DIVE-FLY/BUBBLE-ICE_BEAM-PLAY_ROUGH/')
    mega = S.PokeSpec('x', 'A', ['B', 'C', 'D'])
    assert S.move_id_str(mega) == 'A-B-C-D'

    one = S.PokeSpec('pyukumuku', 'BUG_BITE', ['AQUA_JET'], ivs=(0, 15, 15),
                     level=50)
    with pytest.raises(S.SandboxLinkRefused) as exc:
        S.sandbox_url(1500, one, p2, (0, 0), acts, move_ids=True)
    assert exc.value.code == 'c'
    with pytest.raises(ValueError) as exc:
        S.sandbox_url(1500, p1, p2, (0, 0), acts, level_cap=40,
                      move_ids=True)
    assert getattr(exc.value, 'code', None) == 'l'


def test_replay_mismatches_compares_stages_and_first_run():
    """Every field of the gate is compared on its own: a replay equal on
    score and HP but not on final stat stages, or on the page's first run,
    is rejected (pure Python on a recorded replay dict)."""
    a, b, r = _lapras_cancel_cell()
    stages = [[a.atk_stage, a.def_stage], [b.atk_stage, b.def_stage]]
    good = {'score': [r.pvpoke_score(0), r.pvpoke_score(1)],
            'hp': list(r.hp_remaining), 'finalStatBuffs': stages,
            'firstRun': {'hp': list(r.hp_remaining)}}
    assert S.replay_mismatches(good, r, a, b) == []
    for key, val in (('finalStatBuffs', [[0, 0], [-2, 0]]),
                     ('firstRun', {'hp': [0, 24]}),
                     ('hp', [0, 24]),
                     ('score', [446, 554])):
        bad = dict(good, **{key: val})
        got = S.replay_mismatches(bad, r, a, b)
        assert len(got) == 1 and got[0].startswith(
            {'firstRun': 'first-run'}.get(key, key)), (key, got)
    assert S.replay_mismatches({'error': 'NO_REWRITE_RULE_MATCHED'},
                               r, a, b) == ['error NO_REWRITE_RULE_MATCHED']
    assert S.PAGE_LINK_PARTIAL_BUFFS in ('assume_none', 'refuse')
