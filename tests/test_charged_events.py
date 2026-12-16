"""BattleResult.charged_events: the structured twin of the timeline's
charged-move lines (PLAN2 E2, CRITIQUE2 fix 10).

Each event is (turn, actor, move_id, shielded, cancelled), filled only
when log=True. The display timeline names only the species, so a mirror
cannot be attributed from it (scripts/pvpoke_sandbox.timeline_to_actions
refuses one); the events carry the player index.

FAILING-FIRST RECORD: before E2 `BattleResult` had no `charged_events`
field and `ChargedEvent` did not exist (every test here fails on import).
In the mirror the only actor source was the caller (`actors=`).

The cross-check parses the timeline with the regexes timeline_to_actions
itself uses (_CHARGED_RE, _CANCEL_RE, _attribute), so a wording or order
drift between the two logs fails here, in the fast tier.
"""
import functools
import sys
from pathlib import Path

import pytest

import gopvpsim
from gopvpsim.battle import (BattlePokemon, ChargedEvent, pogodives_dp,
                             pogodives_shield, pvpoke_dp, simulate)

from .test_strat_threat_override import _gl_mon

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pvpoke_sandbox as S  # noqa: E402


def _names(*mons):
    """moveId -> display name for every charged move the sides can throw
    (incl. Cramorant's auto-fired missiles and form-change move swaps,
    e.g. Morpeko's Aura Wheel)."""
    from gopvpsim.moves import get_moves
    out = {mid: m.get('name', mid) for mid, m in get_moves()[1].items()}
    for bp in mons:
        for m in bp.charged_moves:
            out[m['moveId']] = m.get('name', m['moveId'])
        for m in (bp._extra_charged or {}).values():
            out[m['moveId']] = m.get('name', m['moveId'])
    return out


def _parse_timeline(r, a, b):
    """Every charged line of the display timeline as (turn, actor, move
    name, shielded, cancel reason or None), attributed the way
    timeline_to_actions attributes it."""
    names = sorted(set(_names(a, b).values()), key=len, reverse=True)
    rows = []
    for line in r.timeline:
        m = S._CHARGED_RE.match(line)
        if m:
            turn = int(m.group(1))
            rows.append((turn, S._attribute(m.group(2), a.species, b.species,
                                            turn),
                         m.group(3), m.group(4) == 'SHIELDED', None))
            continue
        m = S._CANCEL_RE.match(line)
        if m:
            turn, body, reason = int(m.group(1)), m.group(2), m.group(3)
            move = next(n for n in names if body.endswith(' ' + n))
            who = body[:-(len(move) + 1)]
            rows.append((turn, S._attribute(who, a.species, b.species, turn),
                         move, False, reason))
        else:
            # Unmatched charged-looking line = a parse gap. (Fast moves log
            # "<species> uses <move>" and "<species> fast → N dmg".)
            assert not (' uses ' in line and '→' in line), line
            assert ' CANCELLED (' not in line, line
    return rows


def _event_rows(r, a, b):
    names = _names(a, b)
    return [(e.turn, e.actor, names[e.move_id], e.shielded, e.cancelled)
            for e in r.charged_events]


def _encodable_actors(r, a, b):
    """The actors= list timeline_to_actions expects: one per encodable
    charged line (no auto-fired move, no non-replayable cancel)."""
    names = _names(a, b)
    return [e.actor for e in r.charged_events
            if not names[e.move_id].startswith(S.AUTO_FIRED_PREFIXES)
            and (e.cancelled is None or e.cancelled in S._CANCEL_REPLAYABLE)]


def _outcome(r):
    return (r.winner, r.turns, tuple(r.hp_remaining), tuple(r.max_hp),
            tuple(r.energy_remaining), tuple(r.shields_remaining),
            r.pvpoke_score(0), r.pvpoke_score(1))


def _check_shield_accounting(r, start):
    """Independent actor check: the shields side i spent are the shielded
    events thrown by side 1 - i."""
    for i in (0, 1):
        spent = sum(1 for e in r.charged_events
                    if e.shielded and e.actor == 1 - i)
        assert spent == start[i] - r.shields_remaining[i], (i, start, r)


# Non-mirror GL pairs (PvPoke default movesets / IVs): Cramorant's
# auto-fired missiles and form changes, Aegislash, Mimikyu's Disguise,
# a self-debuff user, plus the UL KO-edge cancel cell below.
_PAIRS = (('Cramorant', 'Azumarill'), ('Jellicent', 'Cramorant'),
          ('Aegislash (Shield)', 'Azumarill'), ('Mimikyu', 'Lickitung'),
          ('Malamar', 'Medicham'), ('Registeel', 'Swampert'))


def _lapras_cancel_cell():
    """UL Cramorant vs Lapras 1-1 (tests/test_pvpoke_sandbox.py): Lapras'
    turn-37 Sparkling Aria is CANCELLED (cmp_ko)."""
    from cramorant_policy_lab import make_bp
    a = make_bp('Cramorant', 'ultra', False, 'PECK', ['DIVE', 'FLY'],
                ivs=(15, 15, 15))
    b = make_bp('Lapras', 'ultra', False, 'PSYWAVE',
                ['SPARKLING_ARIA', 'ICE_BEAM'], ivs=(15, 15, 15))
    a.reset_for_battle(1, b)
    b.reset_for_battle(1, a)
    r = simulate(a, b, charged_policy_0=pogodives_dp,
                 charged_policy_1=pvpoke_dp,
                 shield_policy_0=pogodives_shield, log=True)
    return a, b, r


def test_events_agree_with_the_display_timeline():
    """On non-mirror battles the events equal the regex parse of the
    timeline line for line (turn, actor, move, shielded, cancel reason),
    and feeding their actors to timeline_to_actions(actors=...) yields
    the same action list as its own name attribution."""
    n_events = n_shielded = n_auto = n_battles = 0
    n_cancel = 0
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
                cells.append((a, b, r, (s0, s1)))
    a, b, r = _lapras_cancel_cell()
    cells.append((a, b, r, (1, 1)))
    for a, b, r, start in cells:
        assert all(isinstance(e, ChargedEvent) for e in r.charged_events)
        assert _event_rows(r, a, b) == _parse_timeline(r, a, b)
        _check_shield_accounting(r, start)
        names = _names(a, b)
        n_battles += 1
        n_events += len(r.charged_events)
        n_shielded += sum(e.shielded for e in r.charged_events)
        n_cancel += sum(e.cancelled is not None for e in r.charged_events)
        n_auto += sum(names[e.move_id].startswith(S.AUTO_FIRED_PREFIXES)
                      for e in r.charged_events)
        by_name = S.timeline_to_actions(r, a, b, partial_buffs='assume_none')
        by_event = S.timeline_to_actions(r, a, b,
                                         actors=_encodable_actors(r, a, b),
                                         partial_buffs='assume_none')
        assert by_name == by_event
    assert n_battles == len(_PAIRS) * 18 + 1
    # Non-trivial (measured at E2: 478 events, 175 shielded, 13 cancels,
    # 13 auto-fired missiles). Floors below those.
    assert n_events >= 400, n_events
    assert n_shielded >= 140, n_shielded
    assert n_cancel >= 5, n_cancel
    assert n_auto >= 8, n_auto


def test_mirror_events_identify_the_actor():
    """Malamar vs Malamar: the display timeline cannot say who threw what
    (without events timeline_to_actions refuses it). Ground truth: the same battle with
    seat 1 renamed (display only; the outcome is identical), whose
    timeline IS attributable. The events of the unrenamed mirror give the
    actor of every charged move, and timeline_to_actions(actors=...) then
    encodes the same actions as the renamed battle."""
    n_events = 0
    actors_seen = set()
    for bait in (True, False):
        pol = pvpoke_dp if bait else functools.partial(pvpoke_dp,
                                                       bait_shields=False)
        for si in range(9):
            s0, s1 = divmod(si, 3)
            a, b = _gl_mon('Malamar'), _gl_mon('Malamar')
            a.reset_for_battle(s0, b)
            b.reset_for_battle(s1, a)
            r = simulate(a, b, charged_policy_0=pol, charged_policy_1=pol,
                         log=True)
            # Pre-X1 the mirror was refused here (ValueError); X1 reads the
            # events, so it now equals the actors= route below.
            by_events, _ = S.timeline_to_actions(r, a, b,
                                                 partial_buffs='assume_none')
            _check_shield_accounting(r, (s0, s1))

            a2, b2 = _gl_mon('Malamar'), _gl_mon('Malamar')
            b2.species = 'Malamar Seat1'
            a2.reset_for_battle(s0, b2)
            b2.reset_for_battle(s1, a2)
            r2 = simulate(a2, b2, charged_policy_0=pol, charged_policy_1=pol,
                          log=True)
            assert _outcome(r2) == _outcome(r)
            assert r2.charged_events == r.charged_events
            assert _event_rows(r, a, b) == _parse_timeline(r2, a2, b2)
            acts = S.timeline_to_actions(r, a, b,
                                         actors=_encodable_actors(r, a, b),
                                         partial_buffs='assume_none')
            assert acts == S.timeline_to_actions(r2, a2, b2,
                                                 partial_buffs='assume_none')
            assert by_events == acts[0]
            n_events += len(r.charged_events)
            actors_seen |= {e.actor for e in r.charged_events}
    assert actors_seen == {0, 1}
    # Measured at E2: 108 events over the 18 cells.
    assert n_events >= 80, n_events


def test_log_off_leaves_no_events_and_changes_nothing():
    """log=False: no events and no timeline; the outcome equals the logged
    run's (Cramorant missiles, Aegislash, Mimikyu; both policies)."""
    n = 0
    for x, y in _PAIRS:
        a, b = _gl_mon(x), _gl_mon(y)
        for pol in (pvpoke_dp, pogodives_dp):
            for si in range(9):
                s0, s1 = divmod(si, 3)
                a.reset_for_battle(s0, b)
                b.reset_for_battle(s1, a)
                quiet = simulate(a, b, charged_policy_0=pol,
                                 charged_policy_1=pol)
                a.reset_for_battle(s0, b)
                b.reset_for_battle(s1, a)
                loud = simulate(a, b, charged_policy_0=pol,
                                charged_policy_1=pol, log=True)
                assert quiet.charged_events == [] and quiet.timeline == []
                assert loud.charged_events
                assert _outcome(quiet) == _outcome(loud)
                n += 1
    assert n == len(_PAIRS) * 18


def test_hotpath_pin_set_log_neutral(monkeypatch):
    """PLAN2 E2 neutrality: on the hot-path pin matrix (frozen gamemaster,
    tests/test_hotpath_engine_pins.py) every BattleResult field but the
    logs is equal with and without log=True, the pinned outcome holds
    under log=True, and the events agree with the timeline parse."""
    from . import test_hotpath_engine_pins as H
    gm = H._load(H.GM_PATH)
    for mod in ('gopvpsim.pokemon', 'gopvpsim.moves', 'gopvpsim.data'):
        monkeypatch.setattr(f'{mod}.load_gamemaster', lambda: gm)
    gopvpsim.invalidate_caches()
    try:
        pins = H._load(H.PINS_PATH)
        from gopvpsim.pokemon import LEAGUE_CAPS
        n_events = 0
        for case in pins['cases']:
            league = case['league']
            pk0, f0, c0 = H._side(case['focal'], league)
            pk1, f1, c1 = H._side(case['opp'], league)
            for i, cell in enumerate(H.SHIELD_CELLS):
                got = []
                for log in (False, True):
                    p0 = BattlePokemon.from_pokemon(
                        pk0, dict(f0), [dict(c) for c in c0], shields=cell[0],
                        initial_energy=H._initial_energy(case),
                        league_cp=LEAGUE_CAPS[league])
                    p1 = BattlePokemon.from_pokemon(
                        pk1, dict(f1), [dict(c) for c in c1], shields=cell[1],
                        league_cp=LEAGUE_CAPS[league])
                    r = simulate(
                        p0, p1, charged_policy_0=H._POLICIES[case['policy']],
                        charged_policy_1=H._OPP_POLICIES.get(case['policy'],
                                                             pvpoke_dp),
                        log=log)
                    got.append(r)
                quiet, loud = got
                assert H._outcome(loud) == pins['outcomes'][case['label']][i]
                assert _outcome(quiet) == _outcome(loud)
                assert quiet.charged_events == []
                if S._base_name(p0.species) != S._base_name(p1.species):
                    assert _event_rows(loud, p0, p1) == \
                        _parse_timeline(loud, p0, p1)
                _check_shield_accounting(loud, cell)
                n_events += len(loud.charged_events)
        # Measured at E2: 718 events over the matrix.
        assert n_events >= 600, n_events
    finally:
        monkeypatch.undo()
        gopvpsim.invalidate_caches()


_PVPOKE = Path(__file__).resolve().parents[2] / 'pvpoke'


@pytest.mark.local_artifacts
@pytest.mark.skipif(not _PVPOKE.exists(), reason='../pvpoke not present')
def test_mirror_sandbox_link_replays_through_pvpoke():
    """The point of E2: a mirror becomes transcribable. Malamar vs Malamar
    (GL, PvPoke default IVs), all 9 starts: the action list built with
    the events' actors replays through PvPoke's Battle.js (local node,
    the verify_url gate, no network) to our score and HP. Pre-E2 the
    actors had no source and timeline_to_actions refused the mirror.
    Positive control: the same list with every actor swapped replays a
    different fight on most starts (measured at E2: 6 of 9, e.g. 1-2
    reads 298 / [0, 56] against the sim's 320 / [0, 50])."""
    from gopvpsim.pokemon import pvpoke_default_ivs
    lv, *ivs = pvpoke_default_ivs('Malamar', 'great')
    spec = S.PokeSpec('malamar', 'PSYWAVE', ['SUPER_POWER', 'FOUL_PLAY'],
                      ivs=tuple(ivs), level=lv)
    n_control = 0
    scores = set()
    for si in range(9):
        s0, s1 = divmod(si, 3)
        a, b = _gl_mon('Malamar'), _gl_mon('Malamar')
        a.reset_for_battle(s0, b)
        b.reset_for_battle(s1, a)
        r = simulate(a, b, charged_policy_0=pvpoke_dp,
                     charged_policy_1=pvpoke_dp, log=True)
        actors = _encodable_actors(r, a, b)
        acts, _auto = S.timeline_to_actions(r, a, b, actors=actors,
                                            partial_buffs='assume_none')
        assert {x.actor for x in acts} == {0, 1}, acts
        got = S.verify_url(S.sandbox_url(1500, spec, spec, (s0, s1), acts))
        assert (round(got['score'][0]), got['hp']) == (
            r.pvpoke_score(0), r.hp_remaining), (s0, s1, got)
        scores.add(r.pvpoke_score(0))
        swapped, _ = S.timeline_to_actions(r, a, b,
                                           actors=[1 - x for x in actors],
                                           partial_buffs='assume_none')
        ctl = S.verify_url(S.sandbox_url(1500, spec, spec, (s0, s1),
                                         swapped))
        n_control += (round(ctl['score'][0]), ctl['hp']) != (
            r.pvpoke_score(0), r.hp_remaining)
    assert len(scores) >= 4, scores
    assert n_control >= 4, n_control
