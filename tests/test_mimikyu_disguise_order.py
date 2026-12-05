"""The "break Mimikyu's disguise ASAP" throw runs AFTER turnsToLive's
fire_now and the lethal throw, as in PvPoke (ActionLogic.js: turnsToLive
:38-207, lethal throw :212-233, disguise break :237-251).

Until the December 2026 engine bump pvpoke_dp checked the disguise FIRST,
so a Pokemon about to faint in front of an intact disguise threw its
cheapest move where PvPoke throws the turnsToLive max-damage move. Both
throws break the disguise for 1 damage; what differs is the move's side
effect and the energy left over.

Every expected value is PvPoke ground truth (scripts/pvpoke_trace.js at
pvpoke 25cfce538), exact on score, winner and chargedLog. Each row also
records what this engine produced BEFORE the reorder; the row fails on the
pre-fix engine because the last focal throw differs. Scan behind the rows:
9 focal species x 9 shield cells vs Mimikyu, 10 cells differed from PvPoke
before the fix (2 on score) and 0 after.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
from test_battle import _make_battle_pokemon, _extract_battle_log  # noqa: E402
from audit_oracle_harness import norm_log  # noqa: E402
from gopvpsim.battle import simulate, pvpoke_dp  # noqa: E402

MIMIKYU = ('Mimikyu', 'SHADOW_CLAW', ['SHADOW_SNEAK', 'PLAY_ROUGH'], 'great',
           (4, 14, 15), 25, False)
FORRE_S = ('Forretress', 'VOLT_SWITCH', ['SAND_TOMB', 'ROCK_TOMB'], 'great',
           (5, 15, 13), 24.5, True)
OINK = ('Oinkologne (Female)', 'TAKE_DOWN', ['BODY_SLAM', 'TRAILBLAZE'],
        'great', (4, 14, 14), 22.5, False)
CHARJ = ('Charjabug', 'VOLT_SWITCH', ['X_SCISSOR', 'DISCHARGE'], 'great',
         (4, 14, 15), 36.5, False)

# (focal, s1, s2, PvPoke score, winner, pre-fix score, pre-fix last focal
#  throw, PvPoke chargedLog)
CELLS = [
    # Rock Tomb's attack debuff lands on Mimikyu instead of Sand Tomb's
    # defense debuff: the one cell of the scan with a large score move.
    (FORRE_S, 1, 1, (411, 588), 1, (289, 710), 'Forretress: Sand Tomb',
     ['Forretress: Sand Tomb (shielded)', 'Mimikyu: Shadow Sneak (shielded)',
      'Forretress: Rock Tomb', 'Mimikyu (Busted): Shadow Sneak']),
    (FORRE_S, 0, 1, (289, 710), 1, (289, 710), 'Forretress: Sand Tomb',
     ['Forretress: Sand Tomb (shielded)', 'Mimikyu: Shadow Sneak',
      'Forretress: Rock Tomb', 'Mimikyu (Busted): Shadow Sneak']),
    (OINK, 1, 2, (453, 546), 1, (439, 560), 'Oinkologne (Female): Body Slam',
     ['Oinkologne (Female): Trailblaze (shielded)',
      'Mimikyu: Play Rough (shielded)', 'Mimikyu: Play Rough',
      'Oinkologne (Female): Trailblaze (shielded)', 'Mimikyu: Shadow Sneak',
      'Oinkologne (Female): Trailblaze', 'Mimikyu (Busted): Shadow Sneak']),
    (OINK, 2, 2, (514, 485), 0, (514, 485), 'Oinkologne (Female): Body Slam',
     ['Oinkologne (Female): Trailblaze (shielded)',
      'Mimikyu: Play Rough (shielded)', 'Mimikyu: Play Rough (shielded)',
      'Oinkologne (Female): Trailblaze (shielded)', 'Mimikyu: Shadow Sneak',
      'Oinkologne (Female): Trailblaze', 'Mimikyu (Busted): Play Rough']),
    (CHARJ, 2, 2, (406, 593), 1, (406, 593), 'Charjabug: X-Scissor',
     ['Charjabug: Discharge (shielded)', 'Mimikyu: Shadow Sneak (shielded)',
      'Charjabug: Discharge (shielded)', 'Mimikyu: Shadow Sneak (shielded)',
      'Charjabug: Discharge', 'Mimikyu (Busted): Shadow Sneak']),
]


def _mk(spec, shields):
    sp, fast, charged, league, ivs, level, shadow = spec
    return _make_battle_pokemon(sp, fast, charged, league, shields, *ivs,
                                max_level=level, shadow=shadow)


@pytest.mark.parametrize('focal,s1,s2,score,winner,pre,pre_throw,log', CELLS)
def test_disguise_break_follows_turns_to_live(focal, s1, s2, score, winner,
                                              pre, pre_throw, log):
    r = simulate(_mk(focal, s1), _mk(MIMIKYU, s2),
                 charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp,
                 log=True)
    got_log = norm_log(_extract_battle_log(r))
    assert (round(r.pvpoke_score(0)), round(r.pvpoke_score(1))) == score
    assert r.winner == winner
    assert got_log == log
    # The pre-fix engine's disguise-breaking throw is gone from the log.
    focal_throws = [e for e in got_log if e.startswith(focal[0] + ':')
                    and 'shielded' not in e]
    assert focal_throws and pre_throw not in focal_throws


def test_fixture_is_nontrivial():
    assert len(CELLS) >= 5
    assert sum(pre != score for _f, _a, _b, score, _w, pre, _t, _l in CELLS) == 2
    assert all(len(log) >= 4 for *_x, log in CELLS)
