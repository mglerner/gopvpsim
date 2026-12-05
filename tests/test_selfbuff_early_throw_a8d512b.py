"""PvPoke a8d512b52 ("Updated Clefable moveset, improved buff move usage"):
the early self-buff throw in ActionLogic.js:404-422, ported into pvpoke_dp.

Rule: when it takes more than one bestChargedMove to KO (opp.hp /
bestChargedDamage > 1 and opp.hp / bestCycleDamage > 0.8) and the best move
is not selfBuffing, throw the first other affordable selfBuffing charged move
if its dpe is > 0.6x the best move's and it costs at most 10 more energy.
"selfBuffing" is GameMaster.js's flag: a guaranteed self Attack/Defense
boost, ANY guaranteed opponent debuff (Icy Wind, Chilling Water...), or a
'both' move with a positive self part.

Every expected value below is PvPoke ground truth: scripts/pvpoke_trace.js
on PvPoke's JS at a8d512b52 with the gamemaster this checkout's data cache
held at the port (the pre-a8d512b52 gamemaster; the port is a logic change
only). (a) alone was re-traced at pvpoke 25cfce538 after the December 2026
move update changed Dunsparce's Rock Slide (45e/75 -> 40e/70), new values
and pre-port values both; (b)-(d) hold unchanged on the new data. Each
row also records the PRE-PORT value: the same harness on PvPoke's JS at
a8d512b52^, which is what this checkout produced before the port (the
cells move from the pre-port value to the new one, so (a)-(c) fail on the
pre-port engine).

  (a) Florges (Chilling Water + Moonblast) vs Dunsparce GL: the rule moves
      all 9 shield cells (3 winner flips: 0-1, 1-2, 2-2).
  (b) Kyurem (Glaciate + Dragon Claw) vs Dondozo UL 1-1: the 0.6 dpe gate's
      edge. Glaciate's frozen dpe is 37/40 = 0.925 at 10/0/0 and 10/0/6
      (L26.5): 0.925/1.54 = 0.601 > 0.6, fires. At 9/0/0 (L26.5) and 10/0/7
      (the CP cap drops it to L26) Glaciate does 36: 0.9/1.54 = 0.584, no
      fire. PvPoke fires at only 100 of the 4096 Kyurem spreads here.
  (c) Seismitoad (Icy Wind, an opponent debuff) vs Umbreon GL, and
      Oinkologne (Female) (Trailblaze, a true self Attack boost) vs Snorlax
      UL.
  (d) No-fire controls where a qualifying move exists and PvPoke logs "is
      considering self buffing moves", but a gate fails: the dpe gate (the
      Kyurem rows above at 9/0/0 and 10/0/7) and the energy gate, Vigoroth
      (Body Slam 40 + Bulldoze 55, 15 more energy) vs Azumarill GL 1-1 and
      1-0. Positive control for the energy gate: PvPoke with that one clause
      removed throws Bulldoze in both cells (339 -> 342, 467 -> 470).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
from test_battle import _make_battle_pokemon, _extract_battle_log  # noqa: E402
from audit_oracle_harness import norm_log  # noqa: E402
from gopvpsim.battle import simulate, pvpoke_dp  # noqa: E402

FIRE_TAG = 'DP[self_buff_early]'


def _fight(make):
    """(score0, score1), winner, chargedLog, rule fires per side, for the
    fresh pair make() returns.

    debug=True records pvpoke_dp's decisions but turns the early wait off,
    so a second fresh pair also fights the production way (no log, waits
    on) and must end the same."""
    a, d = make()
    r = simulate(a, d, charged_policy_0=pvpoke_dp, charged_policy_1=pvpoke_dp,
                 debug=True)
    a2, d2 = make()
    r2 = simulate(a2, d2, charged_policy_0=pvpoke_dp,
                  charged_policy_1=pvpoke_dp)
    prod = (r2.pvpoke_score(0), r2.winner, r2.turns, tuple(r2.hp_remaining))
    assert prod == (r.pvpoke_score(0), r.winner, r.turns,
                    tuple(r.hp_remaining))
    fires = [x for x in r.timeline if FIRE_TAG in x]
    per_side = tuple(sum(f'{FIRE_TAG}: {p.species} fires' in x for x in fires)
                     for p in (a, d))
    return ((round(r.pvpoke_score(0)), round(r.pvpoke_score(1))), r.winner,
            norm_log(_extract_battle_log(r)), per_side)


# --- (a) every cell moves ---------------------------------------------------
FLORGES = ('Florges', 'FAIRY_WIND', ['CHILLING_WATER', 'MOONBLAST'], 'great')
DUNSPARCE = ('Dunsparce', 'ROLLOUT', ['DRILL_RUN', 'ROCK_SLIDE'], 'great')

# (cell, new score, new winner, pre-port score, new chargedLog)
FLORGES_DUNSPARCE = [
    ((0, 0), (618, 381), 0, (563, 436),
     ['Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water']),
    ((0, 1), (513, 486), 0, (372, 627),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Dunsparce: Rock Slide',
      'Florges: Moonblast']),
    ((0, 2), (385, 614), 1, (168, 831),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run',
      'Florges: Moonblast',
      'Dunsparce: Drill Run']),
    ((1, 0), (736, 263), 0, (713, 286),
     ['Florges: Chilling Water',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water']),
    ((1, 1), (631, 368), 0, (504, 495),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Dunsparce: Rock Slide',
      'Florges: Moonblast']),
    ((1, 2), (527, 472), 0, (179, 820),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Dunsparce: Rock Slide',
      'Florges: Moonblast']),
    ((2, 0), (836, 163), 0, (863, 136),
     ['Florges: Chilling Water',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water']),
    ((2, 1), (731, 268), 0, (654, 345),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run (shielded)',
      'Dunsparce: Rock Slide',
      'Florges: Moonblast']),
    ((2, 2), (627, 372), 0, (418, 581),
     ['Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water (shielded)',
      'Dunsparce: Drill Run (shielded)',
      'Florges: Chilling Water',
      'Dunsparce: Drill Run',
      'Dunsparce: Rock Slide',
      'Florges: Moonblast']),
]


@pytest.mark.parametrize('cell,score,winner,pre,log', FLORGES_DUNSPARCE)
def test_florges_vs_dunsparce_all_nine_cells(cell, score, winner, pre, log):
    got = _fight(lambda: (
        _make_battle_pokemon(*FLORGES, cell[0], 6, 13, 14, max_level=17),
        _make_battle_pokemon(*DUNSPARCE, cell[1], 4, 15, 13, max_level=37.5)))
    assert got[:3] == (score, winner, log)
    assert got[3][0] >= 1 and got[3][1] == 0, got[3]
    assert pre != score


def test_florges_vs_dunsparce_fixture_is_nontrivial():
    assert len(FLORGES_DUNSPARCE) == 9
    flips = sum((p[0] > p[1]) != (s[0] > s[1])
                for _c, s, _w, p, _l in FLORGES_DUNSPARCE)
    assert flips == 3


# --- (b) gate edge, (d) dpe-gate control ------------------------------------
KYUREM = ('Kyurem', 'DRAGON_BREATH', ['GLACIATE', 'DRAGON_CLAW'], 'ultra')
DONDOZO = ('Dondozo', 'WATERFALL', ['SURF', 'OUTRAGE'], 'ultra')
GLACIATE_LOG = ['Kyurem: Glaciate (shielded)', 'Dondozo: Surf (shielded)',
                'Kyurem: Glaciate', 'Kyurem: Glaciate', 'Dondozo: Outrage',
                'Kyurem: Dragon Claw']
CLAW_LOG = ['Kyurem: Dragon Claw (shielded)', 'Dondozo: Surf (shielded)',
            'Kyurem: Dragon Claw', 'Dondozo: Outrage']


@pytest.mark.parametrize('ivs,level,fires,score,winner,log', [
    ((10, 0, 0), 26.5, True, (559, 440), 0, GLACIATE_LOG),
    ((10, 0, 6), 26.5, True, (569, 430), 0, GLACIATE_LOG),
    ((9, 0, 0), 26.5, False, (358, 641), 1, CLAW_LOG),    # dpe gate
    ((10, 0, 7), 26.0, False, (358, 641), 1, CLAW_LOG),   # dpe gate (CP cap)
])
def test_kyurem_vs_dondozo_dpe_gate_edge(ivs, level, fires, score, winner,
                                         log):
    """Pre-port: 358/641 winner 1 with CLAW_LOG at all four spreads."""
    got = _fight(lambda: (
        _make_battle_pokemon(*KYUREM, 1, *ivs, max_level=level),
        _make_battle_pokemon(*DONDOZO, 1, 4, 14, 15, max_level=32)))
    assert got[:3] == (score, winner, log)
    assert (got[3][0] > 0) == fires and got[3][1] == 0, got[3]


# --- (c) an opponent debuff and a true self buff ----------------------------
SEISMITOAD = ('Seismitoad', 'MUD_SHOT', ['EARTH_POWER', 'ICY_WIND'], 'great')
UMBREON = ('Umbreon', 'SNARL', ['DARK_PULSE', 'LAST_RESORT'], 'great')
SEISMITOAD_UMBREON = [
    ((1, 0), (633, 366), 0, (410, 589),
     ['Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Earth Power']),
    ((1, 1), (529, 470), 0, (259, 740),
     ['Seismitoad: Icy Wind (shielded)',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind']),
    ((2, 1), (649, 350), 0, (445, 554),
     ['Seismitoad: Icy Wind (shielded)',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind']),
    ((2, 2), (532, 467), 0, (294, 705),
     ['Seismitoad: Icy Wind (shielded)',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind (shielded)',
      'Umbreon: Dark Pulse (shielded)',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind',
      'Umbreon: Dark Pulse',
      'Seismitoad: Icy Wind']),
]


@pytest.mark.parametrize('cell,score,winner,pre,log', SEISMITOAD_UMBREON)
def test_seismitoad_icy_wind_opponent_debuff(cell, score, winner, pre, log):
    got = _fight(lambda: (
        _make_battle_pokemon(*SEISMITOAD, cell[0], 4, 11, 13, max_level=22),
        _make_battle_pokemon(*UMBREON, cell[1], 4, 15, 9, max_level=27)))
    assert got[:3] == (score, winner, log)
    assert got[3][0] >= 1 and got[3][1] == 0, got[3]
    assert pre != score


OINKOLOGNE = ('Oinkologne (Female)', 'TAKE_DOWN', ['BODY_SLAM', 'TRAILBLAZE'],
              'ultra')
SNORLAX = ('Snorlax', 'PSYWAVE', ['BODY_SLAM', 'EARTHQUAKE'], 'ultra')
OINKOLOGNE_SNORLAX = [
    ((0, 0), (637, 362), 0, (493, 506),
     ['Snorlax: Body Slam',
      'Oinkologne (Female): Trailblaze',
      'Snorlax: Body Slam',
      'Oinkologne (Female): Body Slam']),
    ((1, 0), (748, 251), 0, (606, 393),
     ['Snorlax: Body Slam (shielded)',
      'Oinkologne (Female): Trailblaze',
      'Snorlax: Body Slam',
      'Oinkologne (Female): Body Slam']),
    ((2, 0), (860, 139), 0, (718, 281),
     ['Snorlax: Body Slam (shielded)',
      'Oinkologne (Female): Trailblaze',
      'Snorlax: Body Slam (shielded)',
      'Oinkologne (Female): Body Slam']),
]


@pytest.mark.parametrize('cell,score,winner,pre,log', OINKOLOGNE_SNORLAX)
def test_oinkologne_trailblaze_self_buff(cell, score, winner, pre, log):
    got = _fight(lambda: (
        _make_battle_pokemon(*OINKOLOGNE, cell[0], 5, 15, 13, max_level=45),
        _make_battle_pokemon(*SNORLAX, cell[1], 5, 15, 14, max_level=28.5)))
    assert got[:3] == (score, winner, log)
    assert got[3][0] >= 1 and got[3][1] == 0, got[3]
    assert pre != score


# --- (d) energy-gate control ------------------------------------------------
VIGOROTH = ('Vigoroth', 'COUNTER', ['BODY_SLAM', 'BULLDOZE'], 'great')
AZUMARILL = ('Azumarill', 'BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'], 'great')


@pytest.mark.parametrize('cell,score,winner,log', [
    ((1, 1), (339, 660), 1, ['Vigoroth: Body Slam (shielded)',
                             'Azumarill: Ice Beam (shielded)',
                             'Vigoroth: Body Slam', 'Azumarill: Play Rough']),
    ((1, 0), (467, 532), 1, ['Vigoroth: Body Slam',
                             'Azumarill: Ice Beam (shielded)',
                             'Vigoroth: Body Slam', 'Azumarill: Play Rough']),
])
def test_vigoroth_bulldoze_energy_gate_no_fire(cell, score, winner, log):
    got = _fight(lambda: (
        _make_battle_pokemon(*VIGOROTH, cell[0], 15, 15, 15),
        _make_battle_pokemon(*AZUMARILL, cell[1], 15, 15, 15)))
    assert got == (score, winner, log, (0, 0))
