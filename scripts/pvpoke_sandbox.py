#!/usr/bin/env python
"""Build (and locally verify) replayable pvpoke.com battle/sandbox links.

Purpose
-------
Our engine can play lines PvPoke's AI never would (the PoGoDives strategy
sheet, energy-advantage what-ifs, hand-authored "what if I bait here"
questions).  A reader can only *check* such a claim if they can replay it
on pvpoke.com.  PvPoke's Sandbox mode exists for exactly that: the URL
carries an explicit action script, and the simulator replays it instead
of running its AI.

This module turns a ``gopvpsim.battle.simulate()`` result into that URL,
and verifies the URL by decoding it the way pvpoke.com's own routing and
``Interface.js`` would and running PvPoke's real ``Battle.js`` on the
result.

Nothing here is Cramorant- or showcase-specific except
``AUTO_FIRED_PREFIXES`` (see its comment).

Typical use -- verify THROUGH THE URL, not through the spec
------------------------------------------------------------
    from pvpoke_sandbox_lib import (PokeSpec, timeline_to_actions,
                                    sandbox_url, verify_url)

    r = simulate(p0, p1, charged_policy_0=..., log=True)   # log=True REQUIRED
    acts, auto = timeline_to_actions(r, p0, p1)
    url = sandbox_url(cp, spec0, spec1, (s0, s1), acts)

    got = verify_url(url)                    # <- the pre-publish gate
    assert got['score'][0] == r.pvpoke_score(0)
    assert got['hp'] == r.hp_remaining and got['shields'] == r.shields_remaining

    # The full comparison (score, HP, final stat stages, the page's first
    # run); verify_urls(urls) does many links in one node process.
    assert replay_mismatches(got, r, p0, p1) == []

:func:`verify_url` takes the URL **string** and re-derives everything
from it -- routing, the dropdown-index decode, the pinned spread, the
action script.  That is deliberate: the move segment is the only
nontrivial encoding in the link, and a spec-based check (see
:func:`run_pvpoke`) cannot exercise it at all.  Use ``run_pvpoke`` only
for a spec-level baseline (e.g. "what does PvPoke's AI do here"), never
as the publication gate.

SANDBOX SEMANTICS (Battle.js @ pvpoke 78c64048a)
------------------------------------------------
In sandbox mode PvPoke runs **no AI for either Pokemon**
(``Battle.getTurnAction``: the ``ActionLogic.decideAction`` call is
skipped entirely when ``sandbox``).  Each turn, a Pokemon whose cooldown
is 0 either matches a listed action for that turn or throws a fast move.
Consequences:

* You must encode **every** charged move by **both** sides, not just the
  turns where you deviate from PvPoke's plan.  (An empty action list
  makes both sides fast-move for the whole fight -- it is NOT the AI
  baseline.)
* Shielding is not decided by the AI either: the ``shielded`` digit on
  the *attacker's* action says whether the DEFENDER shielded it.
* Auto-fired moves are NOT actions.  Cramorant's Gulp Missile is injected
  by Battle.js itself, so drop it from the action list --
  :func:`timeline_to_actions` does that for you and returns it separately.
* Guaranteed buffs (``buffApplyChance == 1``, e.g. Skull Bash, Gulp
  Missile) still apply in sandbox -- the apply test short-circuits on
  ``move.buffApplyChance == 1``.  The ``buffs`` digit only matters for
  moves with a *partial* apply chance, where it is the ONLY thing that
  makes the buff land (``buffChanceModifier = -1`` and the deterministic
  buff meter is disabled in sandbox, Battle.js:1462).  Our timeline does
  not log buff procs, so :func:`timeline_to_actions` REFUSES a moveset
  containing a partial-chance charged move rather than emit a link that
  may silently diverge.
* **pvpoke.com runs a sandbox link TWICE and shows the second run.**
  ``Interface.js loadGetData()`` calls ``runSandboxSim()`` synchronously
  (setActions + simulate + display), and the ``.battle-btn`` click it
  triggered just before fires ``startBattle()``'s ``setTimeout``
  afterwards, simulating again on the same Pokemon objects and
  re-rendering.  The runs differ whenever a Pokemon acted on run 1's
  final turn: ``Pokemon.reset()`` (Pokemon.js:1924) never clears
  ``hasActed``, so that Pokemon skips its turn-1 action in run 2 and its
  whole fast-move cycle shifts one turn, after which scripted actions on
  the old parity no longer match (``Battle.js:724,745``) and are silently
  dropped.  Found 2026-09-12 (a link replaying 690 in one run shows 547
  on the site; the Lapras KO-edge link below shows 446, a loss, not its
  single-run 662).  :func:`verify_url` therefore emulates the page (two
  runs) by default; pass ``page=False`` for the engine-level round trip.
  Upstream report: docs/pvpoke_bug_reports.md, Report 9.
* ``wait`` (type 2) suppresses that Pokemon's fast move for one turn.
  **Its turn number is the turn the fast move would be INITIATED, not the
  turn it would land** -- unlike charged actions, whose turn is the
  resolution turn.  A wait on a turn where the Pokemon is mid-cooldown is
  a no-op.  Banking energy needs no waits (you bank by throwing fast
  moves); waits are only for genuinely idling.

URL GRAMMAR
-----------
Both link forms are positional paths, produced by PvPoke's
``Interface.generateSingleBattleLinkString`` and routed by
``src/.htaccess`` rules 42-48::

    /battle/[sandbox/]{cp}/{p1}/{p2}/{shields}/{m1}/{m2}[/{hp}/{energy}]/{actions}/

``{cp}``        ``1500`` | ``2500`` | ``10000``.  A ``{cp}-{levelCap}``
                form (e.g. ``1500-40``) works on **plain battle links
                only**: the two sandbox rewrite rules use ``(\\d+)`` for
                that segment while the plain rules use ``([\\d-]+)``, so a
                sandbox link with a level cap matches no rule and 404s.
                That is an upstream PvPoke bug (its own sandbox share
                button is equally broken at a non-default cap); this
                module therefore refuses ``level_cap`` on sandbox links
                rather than emitting a dead one.
``{p1} {p2}``   see INITIAL-STATE KNOBS below.
``{shields}``   two digits, p1 then p2, e.g. ``21``.
``{m1} {m2}``   ``fast-charged1-charged2`` as **dropdown option indices**,
                not move ids.  Fast index = position in the move pool.
                Charged index = position in the pool **+1** (option 0 is
                "None"), so a single-charged-move set must still emit a
                trailing ``-0`` or the parser leaves slot 1 holding
                whatever was auto-selected.  Pools = the species'
                gamemaster ``fastMoves`` / ``chargedMoves`` (+ ``RETURN``
                when shadow-eligible **and the entry actually has a
                ``level25CP`` field** that is ``<= cp`` -- in JS
                ``undefined <= 1500`` is false, and seven entries have no
                such field -- + ``FRUSTRATION`` for a ``_shadow`` entry),
                **sorted by moveId**.  See :func:`move_pools`.
                ``move_ids=True`` emits the other accepted form instead,
                ``FAST-CHARGED1-CHARGED2[-CHARGED3]`` move ids, which is
                what the dive pages' ``cmpBattleUrl`` builds
                (``pvpoke_links.moveset_segment``).  It needs two charged
                moves: a one-move set has no id form (the parser would
                leave slot 2 auto-selected), so it is refused with code
                ``c`` (:class:`SandboxLinkRefused`).
                A third charged slot indexes a *different* pool
                (``extraChargedMovePool``); since pvpoke 574aeb0da
                ``hasThirdChargedMove()`` is ``hasTag("mega")``, so it is
                reachable for a mega and ``charged`` takes 1-3 moves.
``{hp}``        OPTIONAL pair ``p1hp-p2hp`` -- starting HP.
``{energy}``    OPTIONAL pair ``p1e-p2e`` -- **starting energy**.  These
                two segments are emitted together, both or neither, and
                sit between the movesets and the action string.  This is
                the hook for energy-advantage scenarios.  ``setStartHp``
                clamps to max HP and treats 0 as "full", so passing a
                large sentinel for the side you do not want to change is
                fine (``start_hp='full'`` does that for you).
``{actions}``   sandbox only; ``-``-joined ``turn.TAVSBC`` tokens, or the
                literal ``0`` for none.  See :class:`Action`.

INITIAL-STATE KNOBS (the ``{p1}``/``{p2}`` segment)
---------------------------------------------------
``speciesId`` alone means "whatever the *visitor's* Settings -> Default
IV's produces" (shipped default ``gamemaster`` = "Typical IV's", but
``maximize`` and ``scale`` are one click away and change the fight).
**Pin the spread for anything you publish.**  ``Interface.js`` only reads
the numeric block when it has at least 8 elements, so emit all nine::

    {speciesId}-{level}-{atkIV}-{defIV}-{hpIV}-{atkBuff+4}-{defBuff+4}-{baitShields}-{optimizeMoveTiming}

* ``level``   half-levels allowed (``40.5``).  A level above the
  league's default cap of 50 (a best-buddy ``@51`` spread at 50.5 or 51)
  needs no cap segment: ``Pokemon.setLevel`` raises that Pokemon's own
  ``levelCap`` to the level it is given (Pokemon.js:2011), so the pinned
  block alone carries it.  Measured through :func:`verify_url` (the
  local driver, not a browser) in ``tests/test_pvpoke_sandbox.py``.
* ``*IV``     0..15.
* ``*Buff+4`` starting stat stages, offset by 4 so the URL has no minus
  signs (4 = neutral, 5 = +1, 3 = -1).  PvPoke clamps to -4..4; a stage
  outside that range would also emit an empty dash element and shift the
  whole block, so this module rejects it.
* ``baitShields``  0 = never bait, 1 = selective (PvPoke default),
  2 = always.  Ignored in sandbox mode (no AI).
* ``optimizeMoveTiming`` 1 = on (default), 0 = off.  Also AI-only.

Independent suffix tokens, matched anywhere in the dash list:

* ``-shadow`` / ``-purified`` -- shadow type.  (Species ids ending in
  ``_shadow`` already carry it.)
* ``-d-{ms}`` -- ``startCooldown`` in ms (PvPoke only emits ``-d-1000``);
  models entering a matchup mid-fast-move.

NOT round-trippable: ``generateURLPokeStr`` emits ``-p`` for a forced
CMP-priority flag but the parser has no ``p`` case.

Note that the parser does NOT enforce the league CP cap on a pinned
spread (PvPoke only ``console.error``s), so this module warns instead.

Coupling to watch
-----------------
:func:`timeline_to_actions` reads ``BattleResult.charged_events`` (the
structured ``(turn, actor, move_id, shielded, cancelled)`` list a
``log=True`` sim fills) when it is present; that is what makes a mirror
transcribable.  On a non-mirror battle it ALSO parses the display
timeline and raises unless the two agree, so the parse below stays a
live cross-check.  Without events (an older result) the display parse is
the only source.

The display parse reads ``BattleResult.timeline``, which is a
*human-readable display log* with no stability contract -- a wording
change silently yields zero actions.  Two patterns are pinned:
``_CHARGED_RE`` (resolved charged moves) and ``_CANCEL_RE`` (charged
moves decided then cancelled, which must ALSO be scripted -- see
:func:`timeline_to_actions`).  Three guards: the parse asserts it found
at least one action whenever the timeline contains ``" uses "``; a line
containing ``" CANCELLED ("`` that ``_CANCEL_RE`` cannot parse is a hard
error; and the pre-publish gate is :func:`verify_url`, which would catch
a truncated action list as a score mismatch.

Gamemaster provenance
---------------------
Move indices and the verifier must be computed against the SAME
gamemaster blob.  This module therefore reads
``{pvpoke_root}/src/data/gamemaster.json`` for both, rather than
accepting a caller-supplied dict (``gopvpsim.data.load_gamemaster`` is a
TTL-cached network fetch and can skew).  Pass ``gamemaster=`` explicitly
only if you have a reason, and it will be checked against the
``pvpoke_root`` blob.
"""
from __future__ import annotations

import json
import os
import dataclasses
import re
import subprocess
import warnings
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

__all__ = [
    'PokeSpec', 'Action', 'timeline_to_actions', 'action_str',
    'move_pools', 'move_index_str', 'move_id_str', 'poke_url_segment',
    'sandbox_url', 'plain_battle_url', 'verify_url', 'run_pvpoke',
    'load_gamemaster', 'DEFAULT_PVPOKE_ROOT', 'SandboxLinkRefused',
    'verify_urls', 'replay_mismatches', 'PAGE_LINK_PARTIAL_BUFFS',
]

DEFAULT_PVPOKE_ROOT = Path(__file__).resolve().parents[1].parent / 'pvpoke'
_HERE = Path(__file__).resolve().parent
SPEC_DRIVER = _HERE / 'pvpoke_sandbox_driver.js'  # spec -> Battle.js
URL_DRIVER = _HERE / 'pvpoke_url_run.js'      # URL string -> Battle.js
HOST = 'https://pvpoke.com'

SHADOW_TYPES = ('normal', 'shadow', 'purified')

#: How dive-page links treat a partial-chance buff move (owner decision O7,
#: open; PLAN2 recommends this value). ``'assume_none'`` scripts every such
#: move with its buffs digit 0 and relies on :func:`replay_mismatches`,
#: which compares the final stat stages, to reject a battle where the buff
#: landed in our engine; ``'refuse'`` gives those battles no link (30 of
#: 171 strat-differing cells in the PLAN2 sample).
PAGE_LINK_PARTIAL_BUFFS = 'assume_none'


class SandboxLinkRefused(ValueError):
    """A link this module will not build, with a short machine code.

    ``code``: ``'m'`` mirror the display log cannot attribute (no
    ``charged_events``), ``'c'`` one charged move in a move-id segment,
    ``'l'`` a level-cap segment on a sandbox link.
    """

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


@lru_cache(maxsize=4)
def load_gamemaster(pvpoke_root=None):
    """The gamemaster blob the verifier will also use (see module docs)."""
    root = Path(pvpoke_root or DEFAULT_PVPOKE_ROOT)
    return json.loads((root / 'src' / 'data' / 'gamemaster.json').read_text())


def _resolve_gamemaster(gamemaster, pvpoke_root):
    canonical = load_gamemaster(str(pvpoke_root or DEFAULT_PVPOKE_ROOT))
    if gamemaster is None:
        return canonical
    if (gamemaster.get('pokemon') != canonical.get('pokemon')
            or gamemaster.get('moves') != canonical.get('moves')):
        raise ValueError(
            'supplied gamemaster disagrees with '
            f'{pvpoke_root or DEFAULT_PVPOKE_ROOT}/src/data/gamemaster.json; '
            'indices computed against one blob cannot be verified against '
            'the other')
    return canonical


# ---------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------

@dataclass
class PokeSpec:
    """One side of a battle, in PvPoke's vocabulary.

    ``species_id`` is PvPoke's speciesId (``'cramorant'``,
    ``'lapras_shadow'``); ``fast``/``charged`` are gamemaster moveIds.
    Leaving ``level``/``ivs`` as ``None`` means "whatever the visitor's
    Default IV's setting produces" -- fine for exploration, **not** for
    anything you publish (see INITIAL-STATE KNOBS).

    ``start_hp='full'`` emits a sentinel that PvPoke clamps to max HP,
    which is how you leave one side alone while giving the other an HP or
    energy lead (the URL segment pair is all-or-nothing).
    """
    species_id: str
    fast: str
    charged: list[str]
    ivs: "tuple[int, int, int] | None" = None      # (atk, def, hp)
    level: "float | None" = None
    shadow_type: str = 'normal'                    # normal | shadow | purified
    start_buffs: "tuple[int, int]" = (0, 0)        # (atk, def) stages, -4..4
    bait_shields: int = 1           # 0 none / 1 selective / 2 always
    optimize_move_timing: bool = True
    start_hp: "int | str | None" = None            # int, or 'full'
    start_energy: "int | None" = None
    start_cooldown: "int | None" = None            # ms, e.g. 1000

    def __post_init__(self):
        if len(self.charged) not in (1, 2, 3):
            raise ValueError(
                f'{self.species_id}: charged must hold 1-3 moves, got '
                f'{self.charged!r}. The third slot indexes '
                'extraChargedMovePool and exists only for a mega '
                '(Pokemon.hasThirdChargedMove() == hasTag("mega"), pvpoke '
                '574aeb0da).')
        if self.shadow_type not in SHADOW_TYPES:
            raise ValueError(f'shadow_type must be one of {SHADOW_TYPES}')
        for i, stage in enumerate(self.start_buffs):
            if not (-4 <= int(stage) <= 4):
                raise ValueError(
                    f'{self.species_id}: start_buffs[{i}]={stage} is outside '
                    "PvPoke's -4..4 clamp (PokeSelect.js:1407); the URL would "
                    'be silently dropped or split wrong')
        if self.bait_shields not in (0, 1, 2):
            raise ValueError('bait_shields must be 0, 1 or 2')
        if self.start_energy is not None and not (0 <= self.start_energy <= 100):
            raise ValueError('start_energy must be 0..100')
        if (self.ivs is not None) != (self.level is not None):
            raise ValueError('pin ivs and level together, or neither: the '
                             'parser reads the whole numeric block or none of it')
        if self.ivs is not None and not all(0 <= v <= 15 for v in self.ivs):
            raise ValueError('IVs must be 0..15')

    def pinned(self) -> bool:
        """True when the numeric level/IV block has to be emitted."""
        return (self.ivs is not None
                or tuple(self.start_buffs) != (0, 0)
                or self.bait_shields != 1
                or not self.optimize_move_timing)

    def hp_segment_value(self, max_hp=None):
        if self.start_hp == 'full':
            return 9999          # setStartHp clamps to stats.hp
        return self.start_hp


@dataclass
class Action:
    """One forced sandbox action.

    Serialises to ``turn.TAVSBC`` where the six digits are

    ==  ==================================================================
    T   action type: 1 = charged, 2 = wait
    A   actor: the acting Pokemon's PLAYER index -- 0 = p1, 1 = p2
        (``Battle.js:774`` matches ``a.actor == poke.index``)
    V   value: index into that Pokemon's *selected* charged moves (0/1)
    S   shielded: 1 if the DEFENDER shielded this charged move
    B   buffs: 1 to force a partial-chance buff to land (guaranteed
        buffs apply regardless)
    C   charge multiplier index into [1, .95, .75, .5, .25]; 0 = full
    ==  ==================================================================

    For ``wait``, ``turn`` is the INITIATION turn of the suppressed fast
    move, not a resolution turn (see the module docstring).

    There is deliberately no ``fast`` type: ``TimelineAction.typeToInt``
    maps fast and charged to the same digit ``1``, and the parser rebuilds
    every ``1`` as a charged move, so a "fast" action would silently
    become a charged one.
    """
    turn: int
    actor: int
    value: int = 0
    shielded: bool = False
    buffs: bool = False
    charge: int = 0
    type: str = 'charged'

    def token(self) -> str:
        if self.type not in ('charged', 'wait'):
            raise ValueError("Action.type must be 'charged' or 'wait'")
        if self.actor not in (0, 1):
            raise ValueError('Action.actor must be the player index 0 or 1')
        t = 1 if self.type == 'charged' else 2
        return (f'{self.turn}.{t}{self.actor}{self.value}'
                f'{int(self.shielded)}{int(self.buffs)}{self.charge}')


def action_str(actions) -> str:
    """``-``-joined action tokens, or ``'0'`` when there are none."""
    if isinstance(actions, str):
        return actions
    return '-'.join(a.token() for a in actions) if actions else '0'


# ---------------------------------------------------------------------------
# Timeline -> actions
# ---------------------------------------------------------------------------

# gopvpsim BattleResult.timeline charged-move lines, e.g.
#   "T 15: Cramorant uses Dive → 22 dmg"
#   "T 19: Jellicent uses Surf → SHIELDED (1 dmg)"
_CHARGED_RE = re.compile(r'^T\s*(\d+): (.+?) uses (.+?) → (SHIELDED|\d+) ')

# gopvpsim BattleResult.timeline cancelled-charged lines (battle.py
# log_cancel), e.g.
#   "T 37: Lapras Sparkling Aria CANCELLED (cmp_ko)"
# The body is "<species> <move name>" and BOTH halves can contain spaces
# ("Cramorant (Gulping) Sparkling Aria"), so the split is done by matching
# the tail against the acting player's selected charged-move names rather
# than by a regex group boundary.
_CANCEL_RE = re.compile(r'^T\s*(\d+): (.+) CANCELLED \((\w+)\)$')

#: Cancel reasons that PvPoke's Battle.js applies to a SCRIPTED action for
#: the same reason (Battle.js:462-490: the priority-KO check, the lethal-fast
#: check, and the ``poke.energy >= move.energy`` validity test).  Emitting the
#: action for these makes the sandbox replay our fight exactly: PvPoke queues
#: a charged action, cancels it, and -- crucially -- does NOT substitute the
#: naturally-due fast move it would otherwise throw on that turn.
#:
#: ``defender_ko`` is deliberately NOT here.  There the ATTACKER is alive and
#: PvPoke has no dead-defender guard on charged actions at all, so a scripted
#: action would fire at the corpse (spending energy and possibly landing a
#: debuff) where we skip it.  Omitting it is already faithful: PvPoke's
#: substituted fast is itself invalidated by ``opponent.hp < 1``
#: (Battle.js:452-454), so that turn is a no-op on both sides.
_CANCEL_REPLAYABLE = frozenset({'cmp_ko', 'attacker_ko', 'no_energy'})

#: Charged moves Battle.js injects itself and that must NOT be encoded as
#: actions.  The Gulp Missile splice at Battle.js:1658 / :1673 is the only
#: ``turnActions.splice`` site at pvpoke 78c64048a; add here if that changes.
AUTO_FIRED_PREFIXES = ('Gulp Missile',)


_FORM_SUFFIX_RE = re.compile(r'\s*\([^()]*\)\s*$')


def _base_name(species):
    """Drop a trailing form parenthetical: 'Cramorant (Gulping)' -> 'Cramorant'.

    ``BattlePokemon.species`` is rewritten in place on a form change, so the
    object's name after a sim need not equal the name in earlier log lines.
    """
    return _FORM_SUFFIX_RE.sub('', species)


def _charged_names(bp):
    return [m.get('name', m['moveId']) for m in bp.charged_moves]


def _partial_buff_moves(bp):
    out = []
    for m in bp.charged_moves:
        if not m.get('buffs'):
            continue
        chance = float(m.get('buffApplyChance', 1) or 1)
        if 0 < chance < 1:
            out.append(m['moveId'])
    return out


def _attribute(who, n0, n1, turn):
    """Player index for a logged species name -- exact match first, then
    form-stripped match. Raises rather than guessing."""
    if who == n0 and who != n1:
        return 0
    if who == n1 and who != n0:
        return 1
    b, b0, b1 = _base_name(who), _base_name(n0), _base_name(n1)
    if b == b0 and b != b1:
        return 0
    if b == b1 and b != b0:
        return 1
    raise ValueError(
        f'turn {turn}: cannot tell which player {who!r} is ({n0!r} vs {n1!r}). '
        'Pass actors=[...] with the true player index per charged line.')


def timeline_to_actions(result, p0, p1, *, actors=None,
                        partial_buffs='refuse'):
    """Translate a ``BattleResult`` timeline into sandbox actions.

    ``result`` must come from ``simulate(..., log=True)``.  ``p0``/``p1``
    are the two ``BattlePokemon`` objects that were simulated -- passing
    the objects (rather than name prefixes and move-name lists) is what
    keeps the emitted ``value`` digit tied to the same slot order the
    ``PokeSpec`` used.

    Returns ``(actions, auto_fired)``; ``auto_fired`` is the list of
    ``(turn, move_name)`` pairs skipped because Battle.js fires them
    itself.

    Actor attribution.  The action's actor digit is the acting Pokemon's
    **player index**.  ``BattleResult.timeline`` is a display log that
    carries only species names, so this function derives the index from
    the name and then *proves* the derivation is sound:

    * it matches names exactly (falling back to a form-stripped compare,
      because ``BattlePokemon.species`` is rewritten in place on a form
      change) and refuses when a line could belong to either side -- in
      particular it refuses a mirror outright, where the old
      ``startswith`` heuristic silently tagged every action to p0;
    * it refuses on any duplicate ``(turn, actor)`` pair, which is what
      such a misattribution produces downstream.

    ``partial_buffs='assume_none'`` opts out of the refusal above for a
    moveset with a ``0 < buffApplyChance < 1`` charged move, on the
    understanding that the caller then proves equivalence with
    :func:`verify_url` -- comparing ``finalStatBuffs`` as well as
    score/HP/shields, so a proc that fired in one engine and not the
    other is observable, not merely improbable.

    Cancelled decisions.  A charged move our engine DECIDED and then
    cancelled (CMP loser KO'd, attacker killed by a lethal fast, ...)
    is encoded too, for the reasons in :data:`_CANCEL_REPLAYABLE`.  It
    never resolves in either engine, but PvPoke's sandbox throws that
    Pokemon's naturally-due FAST move on any turn with no listed action,
    so omitting it silently replays a different fight -- the KO-edge
    encoder gap resolved 2026-08-27 (UL Cramorant vs Lapras 1-1 read 656
    through the link against 662 in the sim, exactly one phantom Psywave).

    Structured events.  When ``result.charged_events`` is non-empty (any
    ``log=True`` sim with a charged move) and ``actors`` is not given, the
    actions come from the events: they carry the player index, so a mirror
    is transcribable.  On a non-mirror battle the display timeline is
    parsed as well and a disagreement is a hard error.

    Pass ``actors=[...]`` (one player index per charged line, in timeline
    order, excluding auto-fired moves and non-replayable cancels) to
    supply the indices yourself; the display parse then uses them and the
    events are not read.
    """
    if not result.timeline:
        raise ValueError('empty timeline: re-run simulate() with log=True')

    n0, n1 = p0.species, p1.species
    slots = (_charged_names(p0), _charged_names(p1))

    if partial_buffs not in ('refuse', 'assume_none'):
        raise ValueError("partial_buffs must be 'refuse' or 'assume_none'")
    for bp in (p0, p1):
        bad = _partial_buff_moves(bp)
        if bad and partial_buffs == 'refuse':
            raise ValueError(
                f'{bp.species} carries partial-chance buff move(s) {bad}. '
                'In sandbox the buff lands ONLY if the action\'s buffs digit '
                'is 1, and our timeline never logs a buff proc, so an emitted '
                'link could silently diverge from this sim. Either set the '
                'buffs digit by hand, or pass partial_buffs="assume_none" AND '
                'prove it with verify_url: compare BOTH the score/HP/shields '
                'and the final stat stages (verify_url returns '
                '"finalStatBuffs"; replay_mismatches compares both), which is '
                'what makes a missed or spurious proc observable rather than '
                'merely unlikely.')

    mirror = _base_name(n0) == _base_name(n1)
    events = getattr(result, 'charged_events', None)
    if events and actors is None:
        parsed, auto = _parse_events(events, p0, p1)
        if not mirror:
            check, check_auto = _parse_timeline(result, slots)
            check = _attributed(check, None, n0, n1)
            if (check, check_auto) != (parsed, auto):
                raise ValueError(
                    'BattleResult.charged_events and the display timeline '
                    f'disagree:\n events   {parsed} {auto}\n timeline '
                    f'{check} {check_auto}')
    else:
        if actors is None and mirror:
            raise SandboxLinkRefused('m', (
                f'cannot attribute actions from the display log: both sides '
                f'are {_base_name(n0)!r} (a mirror), so every line names the '
                'same species, and the result has no charged_events. Re-run '
                'simulate() with log=True, or pass actors=[...] with the true '
                'player index per charged line, in timeline order.'))
        parsed, auto = _parse_timeline(result, slots)
        parsed = _attributed(parsed, actors, n0, n1)
    return _encode(parsed, slots), auto


def _parse_events(events, p0, p1):
    """``charged_events`` -> ``([(turn, actor, move name, shielded)], auto)``
    with the same filters as the display parse: auto-fired moves go to
    ``auto``, cancels are kept only for :data:`_CANCEL_REPLAYABLE` reasons.
    Moves are named the way the display log names them, so the slot lookup
    in :func:`_encode` is shared with the display path."""
    names = {}
    for bp in (p0, p1):
        for m in list(bp.charged_moves) + list(
                (getattr(bp, '_extra_charged', None) or {}).values()):
            names.setdefault(m['moveId'], m.get('name', m['moveId']))
    missing = {e.move_id for e in events} - set(names)
    if missing:
        from gopvpsim.moves import get_moves
        allc = get_moves()[1]
        for mid in missing:
            if mid in allc:
                names[mid] = allc[mid].get('name', mid)
    parsed, auto = [], []
    for e in events:
        name = names.get(e.move_id, e.move_id)
        if name.startswith(AUTO_FIRED_PREFIXES):
            auto.append((e.turn, name))
            continue
        if e.cancelled is not None and e.cancelled not in _CANCEL_REPLAYABLE:
            continue
        parsed.append((e.turn, int(e.actor), name,
                       bool(e.shielded) and e.cancelled is None,
                       e.cancelled is None))
    return parsed, auto


def _attributed(parsed, actors, n0, n1):
    """Display-parse rows ``(turn, who, move, shielded, resolved)`` ->
    ``(turn, actor, move, shielded, resolved)``."""
    if actors is not None and len(actors) != len(parsed):
        raise ValueError(f'actors has {len(actors)} entries but the timeline '
                         f'has {len(parsed)} encodable charged moves')
    out = []
    for i, (turn, who, move, shielded, resolved) in enumerate(parsed):
        if actors is not None:
            actor = int(actors[i])
            if actor not in (0, 1):
                raise ValueError('actors entries must be 0 or 1')
        else:
            actor = _attribute(who, n0, n1, turn)
        out.append((turn, actor, move, shielded, resolved))
    return out


def _parse_timeline(result, slots):
    """The display-log parse: ``([(turn, who, move, shielded, resolved)],
    auto)``, ``who`` being the logged species name."""
    # Longest-first so "Ice Beam" never eats the tail of a longer name.
    _move_names = sorted(set(slots[0]) | set(slots[1]), key=len, reverse=True)

    parsed, auto, saw_uses = [], [], False
    for line in result.timeline:
        if ' uses ' in line:
            saw_uses = True
        m = _CHARGED_RE.match(line)
        if m:
            turn, who, move, tail = (int(m.group(1)), m.group(2),
                                     m.group(3), m.group(4))
            if move.startswith(AUTO_FIRED_PREFIXES):
                auto.append((turn, move))
                continue
            parsed.append((turn, who, move, tail == 'SHIELDED', True))
            continue

        # A charged move that was DECIDED and then cancelled.  It must still
        # be scripted, or PvPoke throws a naturally-due fast move on that
        # turn instead and replays a different fight (see _CANCEL_REPLAYABLE).
        m = _CANCEL_RE.match(line)
        if not m:
            if ' CANCELLED (' in line:
                raise ValueError(
                    f'unparseable cancelled-charged line {line!r} -- '
                    'battle.py log_cancel\'s wording has probably changed '
                    'and _CANCEL_RE needs updating (see module docstring, '
                    '"Coupling to watch")')
            continue
        turn, body, reason = int(m.group(1)), m.group(2), m.group(3)
        move = next((nm for nm in _move_names if body.endswith(' ' + nm)), None)
        if move is None:
            raise ValueError(
                f'turn {turn}: cancelled-charged line {line!r} names no '
                f'selected charged move of either player ({slots[0]} / '
                f'{slots[1]}); it cannot be encoded')
        who = body[:-(len(move) + 1)]
        if move.startswith(AUTO_FIRED_PREFIXES):
            auto.append((turn, move))
            continue
        if reason not in _CANCEL_REPLAYABLE:
            continue
        parsed.append((turn, who, move, False, False))

    if saw_uses and not parsed and not auto:
        raise ValueError(
            'the timeline contains " uses " lines but none matched the charged-'
            'move pattern -- BattleResult.timeline\'s wording has probably '
            'changed and _CHARGED_RE needs updating (see module docstring, '
            '"Coupling to watch")')
    return parsed, auto


def _encode(parsed, slots):
    """``(turn, actor, move name, shielded, resolved)`` rows -> sandbox
    actions on PvPoke's turn clock."""
    # our-clock turns on which a thrown charged move RESOLVED
    resolved_turns = {turn for turn, _a, _m, _s, resolved in parsed
                      if resolved}
    actions, seen = [], set()
    for turn, actor, move, shielded, _resolved in parsed:
        if move not in slots[actor]:
            raise ValueError(
                f'turn {turn}: {move!r} is not a selected charged move of '
                f'player {actor} ({slots[actor]}); it cannot be encoded')
        if (turn, actor) in seen:
            raise ValueError(
                f'two actions for player {actor} on turn {turn}: PvPoke keeps '
                'only the last match for a (turn, actor) pair, so this line '
                'cannot be replayed. Usually a sign of misattribution.')
        seen.add((turn, actor))
        actions.append(Action(turn=turn, actor=actor,
                              value=slots[actor].index(move), shielded=shielded))

    # TURN-CLOCK CORRECTION (2026-09-10, rule corrected 2026-09-12). Our turn
    # counter and PvPoke's run at different rates once charged moves start
    # landing: after a ROUND in which any charged move was used, Battle.js
    # gives BOTH Pokemon a 500 ms (= one turn) cooldown
    # (Battle.js:540, `if(roundChargedMoveUsed){ poke.cooldown = 500; }`
    # inside the per-Pokemon loop; on master since the 2026-09-08 Twilight
    # Trails merge acb3ce461), and our engine does not count that turn.
    #
    # So PvPoke's clock runs one turn later per DISTINCT PRIOR TURN on which
    # a thrown charged move resolved -- a same-turn pair (CMP double throw)
    # costs ONE turn, not two. The 2026-09-10 version counted prior ACTIONS
    # and so over-shifted everything after a same-turn pair by +1 per pair;
    # a 2026-09-12 skeptic measured 17/17 such cells mis-encoded (e.g.
    # Cramorant vs Swampert UL 0-0: sim 703 [64,0], link 815 [99,0]) and
    # 17/17 fixed by counting distinct turns. Measured on two all-agreeing
    # fights with no same-turn pairs, deltas are 0,+1,+2,+3,+4 either way:
    #
    #   Medicham/Azu  ours 15,25,28,38,41   pvpoke 15,26,30,41,45
    #   Registeel/Azu ours 15,22,28,41,42   pvpoke 15,23,30,44,46
    #
    # Without this, an action lands on a turn PvPoke cannot execute, is
    # SILENTLY dropped, and the replay degrades toward PvPoke's own AI --
    # which is what broke the UL Cramorant/Lapras link after the turn-system
    # merge (tests/test_pvpoke_sandbox.py).
    # Only RESOLVED throws count: AUTO-FIRED moves (Cramorant's Gulp Missile,
    # fired by Battle.js as part of the form-change mechanic) and CANCELLED
    # decisions never set roundChargedMoveUsed. In practice a missile fires
    # on the turn of the charged hit that triggered it and a CMP-cancelled
    # move shares its turn with the KO that cancelled it, so those turns are
    # already counted; measured 2026-09-10 on the Lapras cell, counting the
    # missile separately replayed 656/[49,0] against the sim's 662/[51,0].
    shifted = []
    for a in actions:
        prior = sum(1 for t in resolved_turns if t < a.turn)
        shifted.append(dataclasses.replace(a, turn=a.turn + prior))
    return shifted


# ---------------------------------------------------------------------------
# Move-select indices
# ---------------------------------------------------------------------------

def move_pools(species_id, cp, gamemaster=None, *, pvpoke_root=None):
    """Return ``(fast_pool, charged_pool)`` as moveId lists in dropdown order.

    Mirrors ``Pokemon.js`` pool construction + the ``moveId`` sort.  The
    charged dropdown puts "None" at option 0, so a charged move's URL
    index is ``charged_pool.index(id) + 1`` (see :func:`move_index_str`).

    ``RETURN`` is added only when the entry has a ``level25CP`` field that
    is ``<= cp``: ``Pokemon.js:230`` tests ``data.level25CP <= b.getCP()``
    and JS evaluates ``undefined <= 1500`` as false, so the seven
    shadow-eligible entries with no such field (krabby, kingler,
    kadabra_shadow, sharpedo_shadow, slowbro_mega, aerodactyl_mega,
    steelix_mega) must NOT get one -- a phantom RETURN shifts the index of
    every charged move sorting after it.

    ``extraChargedMoves`` (Cramorant's Gulp Missiles, the 13 mega-exclusive
    ``*_PLUS`` attacks) are deliberately excluded from THIS pool: they live
    in a separate dropdown indexed by its own ``extraChargedMovePool``, and
    they do not shift the main pool's indices. That separation is why a mega's
    third slot is encoded as a 4th move-segment part, not as another index
    here.
    """
    gm = _resolve_gamemaster(gamemaster, pvpoke_root)
    entry = next((p for p in gm['pokemon'] if p['speciesId'] == species_id), None)
    if entry is None:
        raise ValueError(f'unknown speciesId {species_id!r} in the gamemaster')
    known = {m['moveId'] for m in gm['moves']}
    fast = sorted(m for m in entry.get('fastMoves', []) if m in known)
    charged = list(entry.get('chargedMoves', []))
    tags = entry.get('tags') or []
    if ('shadoweligible' in tags and 'level25CP' in entry
            and entry['level25CP'] <= cp):
        charged.append('RETURN')
    if 'shadow' in tags:
        charged.append('FRUSTRATION')
    charged = sorted(m for m in charged if m in known)
    return fast or ['SPLASH'], charged or ['STRUGGLE']


def move_index_str(spec: PokeSpec, cp, gamemaster=None, *, pvpoke_root=None):
    """The ``{m1}``/``{m2}`` URL segment for ``spec``.

    Always emits two charged slots, padding a single-move set with ``0``
    ("None") exactly as PvPoke's own generator does -- the parser loops
    over whatever elements are present, so a missing slot leaves the
    auto-selected move in place.

    A THIRD charged move adds a 4th part, which indexes a DIFFERENT pool:
    Interface.js:1986-1992 sends parts 1-2 to the ``.move-select.charged``
    options and part 3 to ``.move-select.extra-charged``, whose option list is
    "None" followed by ``extraChargedMovePool`` (PokeSelect.js:229-238) --
    hence the same ``+ 1`` convention against a different list.

    Emitting only 3 parts for a mega is NOT neutral: Interface.js:1995-1998
    actively deselects slot 2 when the segment has fewer than 4 parts, so a
    3-part link opens a two-move fight and returns HTTP 200 while doing it.
    """
    fast, charged = move_pools(spec.species_id, cp, gamemaster,
                              pvpoke_root=pvpoke_root)
    if spec.fast not in fast:
        raise ValueError(f'{spec.fast} not in {spec.species_id} fast pool {fast}')
    parts = [str(fast.index(spec.fast))]
    for c in spec.charged[:2]:
        if c not in charged:
            raise ValueError(f'{c} not in {spec.species_id} charged pool {charged}')
        parts.append(str(charged.index(c) + 1))
    while len(parts) < 3:
        parts.append('0')
    if len(spec.charged) > 2:
        extra = extra_charged_pool(spec.species_id, gamemaster,
                                   pvpoke_root=pvpoke_root)
        third = spec.charged[2]
        if third not in extra:
            raise ValueError(
                f'{third} not in {spec.species_id} extraChargedMovePool '
                f'{extra}; the third slot indexes that pool, not the main '
                f'charged pool')
        parts.append(str(extra.index(third) + 1))
    return '-'.join(parts)


def extra_charged_pool(species_id, gamemaster=None, *, pvpoke_root=None):
    """The species' ``extraChargedMovePool`` move ids, in gamemaster order.

    This is the pool the 4th move-segment part indexes. Only mega-tagged
    species have a usable one (``hasThirdChargedMove()`` gates the dropdown),
    though the gamemaster field itself is also present on Cramorant's forms.
    """
    gm = _resolve_gamemaster(gamemaster, pvpoke_root)
    entry = next((p for p in gm['pokemon'] if p['speciesId'] == species_id), None)
    if entry is None:
        raise ValueError(f'unknown speciesId {species_id!r} in the gamemaster')
    known = {m['moveId'] for m in gm['moves']}
    return [m for m in (entry.get('extraChargedMoves') or []) if m in known]


# ---------------------------------------------------------------------------
# URL assembly
# ---------------------------------------------------------------------------

def poke_url_segment(spec: PokeSpec) -> str:
    """The ``{p1}``/``{p2}`` segment, including any pinned initial state."""
    seg = spec.species_id
    if spec.pinned():
        if spec.ivs is None:
            raise ValueError(
                f'{spec.species_id}: pinning buffs/bait/timing also requires '
                'ivs and level -- the parser reads the numeric block as a unit')
        a, d, h = spec.ivs
        # PvPoke emits a JS number: 26, not 26.0 (half-levels keep the .5).
        lvl = spec.level
        lvl = int(lvl) if float(lvl) == int(lvl) else lvl
        seg += '-' + '-'.join(str(x) for x in (
            lvl, a, d, h,
            int(spec.start_buffs[0]) + 4, int(spec.start_buffs[1]) + 4,
            spec.bait_shields, int(spec.optimize_move_timing)))
    if spec.shadow_type != 'normal':
        seg += '-' + spec.shadow_type
    if spec.start_cooldown:
        seg += f'-d-{spec.start_cooldown}'
    return seg


def _warn_cp(spec, cp, pvpoke_root):
    """PvPoke does not enforce the cap on a pinned spread; we at least say so."""
    if spec.ivs is None or cp >= 10000:
        return
    try:
        import sys
        sys.path.insert(0, str(Path.home() / 'coding' / 'gopvpsim' / 'src'))
        from gopvpsim.pokemon import get_species, cp as cp_of
    except Exception:
        return
    try:
        base = get_species(spec.species_id.replace('_', ' ').title())
    except Exception:
        return
    got = cp_of(base['atk'], base['def'], base['hp'], *spec.ivs, spec.level)
    if got > cp:
        warnings.warn(f'{spec.species_id} at level {spec.level} IVs {spec.ivs} '
                      f'is CP {got}, over the {cp} cap; pvpoke only logs a '
                      'console error and will run it anyway')


def _shields_segment(shields):
    a, b = shields
    for v in (a, b):
        if v not in (0, 1, 2):
            raise ValueError(f'shields must each be 0, 1 or 2 (got {shields!r}); '
                             'the segment is two single digits')
    return f'{a}{b}'


def move_id_str(spec: PokeSpec):
    """The move-id form of the ``{m1}``/``{m2}`` segment
    (``FAST-CHARGED1-CHARGED2[-CHARGED3]``), built by
    ``pvpoke_links.moveset_segment`` like every other hard-moveset link."""
    from pvpoke_links import moveset_segment
    seg = moveset_segment(spec.fast, list(spec.charged))
    if seg is None:
        raise SandboxLinkRefused('c', (
            f'{spec.species_id}: a move-id segment needs two charged moves '
            f'(got {spec.charged!r}); with one, PvPoke leaves slot 2 '
            'auto-selected. Use the dropdown-index form (move_ids=False).'))
    return seg


def _battle_path(cp, p1, p2, shields, gamemaster, sandbox, actions,
                 level_cap, pvpoke_root, move_ids=False):
    if sandbox and level_cap:
        raise SandboxLinkRefused('l',
            'a sandbox link cannot carry a level cap: the two '
            'battle/sandbox/ rewrite rules match the CP segment with '
            r'(\d+), so "%s-%s" matches no rule and the URL 404s. '
            'Upstream PvPoke bug -- use the default cap, or a plain '
            'battle link.' % (cp, level_cap))
    cp_seg = f'{cp}-{level_cap}' if level_cap else str(cp)
    path = ['battle']
    if sandbox:
        path.append('sandbox')
    for spec in (p1, p2):
        _warn_cp(spec, cp, pvpoke_root)
    path += [cp_seg, poke_url_segment(p1), poke_url_segment(p2),
             _shields_segment(shields)]
    if move_ids:
        path += [move_id_str(p1), move_id_str(p2)]
    else:
        path += [move_index_str(p1, cp, gamemaster, pvpoke_root=pvpoke_root),
                 move_index_str(p2, cp, gamemaster, pvpoke_root=pvpoke_root)]
    # Optional starting HP / energy pair -- both segments or neither.
    if any(x is not None for x in (p1.start_hp, p2.start_hp,
                                   p1.start_energy, p2.start_energy)):
        if p1.start_hp is None or p2.start_hp is None:
            raise ValueError(
                'the HP/energy segments are all-or-nothing: set start_hp on '
                "BOTH specs (use start_hp='full' for the side you are not "
                'changing)')
        path.append(f'{p1.hp_segment_value()}-{p2.hp_segment_value()}')
        path.append(f'{p1.start_energy or 0}-{p2.start_energy or 0}')
    if sandbox:
        path.append(action_str(actions))
    return '/'.join(path) + '/'


def plain_battle_url(cp, p1: PokeSpec, p2: PokeSpec, shields, *,
                     gamemaster=None, level_cap=None, host=HOST,
                     pvpoke_root=None, move_ids=False):
    """A normal (AI-driven) pvpoke.com battle link for this matchup.
    ``move_ids=True``: move-id segments (see URL GRAMMAR)."""
    return f'{host}/' + _battle_path(cp, p1, p2, shields, gamemaster,
                                     False, None, level_cap, pvpoke_root,
                                     move_ids)


def sandbox_url(cp, p1: PokeSpec, p2: PokeSpec, shields, actions, *,
                gamemaster=None, level_cap=None, host=HOST, pvpoke_root=None,
                move_ids=False):
    """A sandbox link that replays ``actions`` instead of PvPoke's AI.
    ``move_ids=True``: move-id segments (see URL GRAMMAR)."""
    return f'{host}/' + _battle_path(cp, p1, p2, shields, gamemaster,
                                     True, actions, level_cap, pvpoke_root,
                                     move_ids)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verify_url(url, *, pvpoke_root=None, default_ivs='gamemaster',
               driver=URL_DRIVER, page=True):
    """**The pre-publish gate.**  Run a URL string through PvPoke's engine.

    ``page=True`` (the default, and the only setting that gates a
    publish) reproduces what pvpoke.com DISPLAYS: for a sandbox link the
    page simulates twice on the same Pokemon objects and shows the second
    run, which can differ from the first because ``Pokemon.reset()`` does
    not clear ``hasActed`` (see SANDBOX SEMANTICS).  ``page=False`` runs
    the engine once -- the encoder-level round trip, useful for isolating
    an encoder question from that upstream bug, never for publishing.

    Decodes ``url`` independently of everything above -- ``src/.htaccess``
    routing, then ``Interface.js loadGetData()``, with the dropdown option
    lists rebuilt as ``PokeSelect.js`` builds them -- and runs PvPoke's
    real ``Battle.js``.  Because it starts from the string, it exercises
    the dropdown-index encoding, the pinned-spread block and the action
    script, none of which :func:`run_pvpoke` can reach.

    ``default_ivs`` emulates the visitor's *Settings -> Default IV's*
    (``gamemaster`` = shipped default, ``maximize``, ``scale``).  Run a
    published link under all three, or pin the spread so it cannot matter.

    Returns the driver's JSON dict, including ``resolved`` -- the moveset
    PvPoke actually built from the indices, which is what makes a
    mis-indexed link obvious.  Raises on a URL that matches no rewrite
    rule (i.e. would 404).
    """
    cmd = ['node', str(driver), url, '--default-ivs', default_ivs]
    if not page:
        cmd.append('--single-run')
    out = subprocess.run(
        cmd, capture_output=True, text=True,
        env={**os.environ,
             'PVPOKE_ROOT': str(pvpoke_root or DEFAULT_PVPOKE_ROOT)})
    if out.returncode:
        raise RuntimeError(f'url driver failed:\n{out.stderr}')
    res = json.loads(out.stdout)
    if res.get('error'):
        raise ValueError(f'{res["error"]}: {url}')
    return res


#: Fewest URLs a node batch of :func:`verify_urls` gets when the URLs are
#: split over several processes: PvPoke's boot (a fraction of a second)
#: stays small beside the batch (~0.3 ms a URL).
VERIFY_MIN_BATCH = 500


def verify_urls(urls, *, pvpoke_root=None, default_ivs='gamemaster',
                driver=URL_DRIVER, page=True, processes=1):
    """:func:`verify_url` for many URLs in ONE node process (the driver's
    ``--batch`` mode): PvPoke is booted once instead of once per URL.

    Returns one dict per URL, in order.  Unlike :func:`verify_url` a bad
    URL does not raise: its dict carries ``'error'`` (the driver's code,
    or ``'EXCEPTION: ...'``), so one bad link cannot hide the rest.  A
    driver crash still raises.

    ``processes`` > 1 splits the URLs into contiguous batches of at least
    :data:`VERIFY_MIN_BATCH`, run in that many node processes at once.
    The driver builds every battle fresh per URL, so the results are the
    same, and they are returned in the same order.
    """
    urls = list(urls)
    if not urls:
        return []
    if any('\n' in u for u in urls):
        raise ValueError('a URL contains a newline; the batch is line-based')
    n = min(processes, len(urls) // VERIFY_MIN_BATCH)
    if n < 2:
        return _verify_batch(urls, pvpoke_root, default_ivs, driver, page)
    from concurrent.futures import ThreadPoolExecutor
    size = -(-len(urls) // n)
    parts = [urls[i:i + size] for i in range(0, len(urls), size)]
    with ThreadPoolExecutor(len(parts)) as ex:
        done = ex.map(lambda part: _verify_batch(
            part, pvpoke_root, default_ivs, driver, page), parts)
        return [rep for part in done for rep in part]


#: Node processes a batch of :func:`verify_urls` may take before a driver
#: crash raises. The driver is a pure function of its URLs, so a second
#: run returns the same results; node has exited non-zero right after
#: 'gamemaster loaded' with no message on a 23,340-URL dive and passed
#: unchanged on a rerun (twice, 2026-12-18), and one failed dive stops a
#: whole bake.
VERIFY_BATCH_TRIES = 3


def _verify_batch(urls, pvpoke_root, default_ivs, driver, page):
    """One node process of :func:`verify_urls` on ``urls`` (a crashed
    driver is run again, up to :data:`VERIFY_BATCH_TRIES` in all)."""
    cmd = ['node', str(driver), '--batch', '--default-ivs', default_ivs]
    if not page:
        cmd.append('--single-run')
    for tries_left in reversed(range(VERIFY_BATCH_TRIES)):
        out = subprocess.run(
            cmd, input='\n'.join(urls) + '\n', capture_output=True,
            text=True,
            env={**os.environ,
                 'PVPOKE_ROOT': str(pvpoke_root or DEFAULT_PVPOKE_ROOT)})
        if not out.returncode:
            break
        if not tries_left:
            raise RuntimeError(
                f'url driver failed (exit {out.returncode}, '
                f'{VERIFY_BATCH_TRIES} tries):\n{out.stderr}')
        warnings.warn(
            f'url driver exited {out.returncode} on a batch of {len(urls)} '
            f'URLs; running it again ({tries_left} tries left). stderr '
            f'tail: {out.stderr[-300:]!r}', RuntimeWarning, stacklevel=2)
    res = [json.loads(line) for line in out.stdout.splitlines() if line]
    if len(res) != len(urls):
        raise RuntimeError(f'url driver returned {len(res)} results for '
                           f'{len(urls)} URLs')
    return res


def replay_mismatches(rep, result, p0, p1):
    """How a :func:`verify_url` replay differs from our battle; ``[]`` =
    the link replays it.

    Compares what the page shows (score of both sides, ending HP, final
    stat stages) and the page's FIRST run's HP (so a link that matches
    only because of the double-run leak is not accepted).  The stat-stage
    check is what makes ``partial_buffs='assume_none'`` safe: a
    partial-chance buff that landed in our engine (deterministic meter)
    never lands in the sandbox (buffs digit 0), and the stages differ.
    Shields are not compared: the page gives both sides 2 shields when a
    sandbox link loads, so its end count means nothing for other starts.
    ``p0``/``p1`` are the simulated ``BattlePokemon`` objects, read after
    the sim.
    """
    if rep.get('error'):
        return [f'error {rep["error"]}']
    out = []
    ours = [result.pvpoke_score(0), result.pvpoke_score(1)]
    theirs = [round(x) for x in rep['score']]
    if theirs != ours:
        out.append(f'score {theirs} != ours {ours}')
    if list(rep['hp']) != list(result.hp_remaining):
        out.append(f'hp {rep["hp"]} != ours {result.hp_remaining}')
    stages = [[p.atk_stage, p.def_stage] for p in (p0, p1)]
    if [list(b) for b in rep['finalStatBuffs']] != stages:
        out.append(f'finalStatBuffs {rep["finalStatBuffs"]} != ours {stages}')
    if 'firstRun' in rep and list(rep['firstRun']['hp']) != list(
            result.hp_remaining):
        out.append(f'first-run hp {rep["firstRun"]["hp"]} != ours '
                   f'{result.hp_remaining}')
    return out


def run_pvpoke(cp, p1: PokeSpec, p2: PokeSpec, shields, *, actions=None,
               level_cap=None, pvpoke_root=None, driver=SPEC_DRIVER):
    """Run this matchup through PvPoke's ``Battle.js`` **from the spec**.

    Useful for a baseline ("what does PvPoke's AI do here?", by passing
    ``actions=None``) and for isolating an engine question from the URL
    codec.  It is NOT the publication gate -- it takes moveIds and never
    parses a URL, so it cannot see a wrong dropdown index.  Use
    :func:`verify_url`.
    """
    cmd = ['node', str(driver), '--pvpoke-root',
           str(pvpoke_root or DEFAULT_PVPOKE_ROOT), '--cp', str(cp)]
    if level_cap:
        cmd += ['--level-cap', str(level_cap)]
    for name, spec, sh in (('p1', p1, shields[0]), ('p2', p2, shields[1])):
        cmd += [f'--{name}', spec.species_id, f'--{name}-fast', spec.fast,
                f'--{name}-charged', ','.join(spec.charged),
                f'--{name}-shields', str(sh),
                f'--{name}-bait', str(spec.bait_shields)]
        if spec.ivs is not None:
            cmd += [f'--{name}-ivs', '/'.join(str(x) for x in spec.ivs)]
        if spec.level is not None:
            cmd += [f'--{name}-level', str(spec.level)]
        if spec.start_hp is not None:
            cmd += [f'--{name}-hp', str(spec.hp_segment_value())]
        if spec.start_energy is not None:
            cmd += [f'--{name}-energy', str(spec.start_energy)]
        if spec.start_cooldown is not None:
            cmd += [f'--{name}-cooldown', str(spec.start_cooldown)]
        if tuple(spec.start_buffs) != (0, 0):
            cmd += [f'--{name}-buffs', ','.join(str(x) for x in spec.start_buffs)]
        if spec.shadow_type != 'normal':
            cmd += [f'--{name}-shadow-type', spec.shadow_type]
    if actions is not None:
        cmd += ['--actions', action_str(actions)]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f'pvpoke driver failed:\n{out.stderr}')
    return json.loads(out.stdout)
