#!/usr/bin/env python
"""Selective sweep-cache invalidation after a localized engine OR gamemaster
change.

The sweep cache stamps each column with the engine hash AND (v7) the
sim-relevant gamemaster hash that produced it (in the .json sidecar). After a
localized change, most columns are provably unaffected and only a
characterizable subset changed. This tool BLESSES the unaffected columns
(rewrites their stamp to the current value, so a re-dive serves them warm) and
DELETES the affected ones (so they re-sim cold), instead of cold-rebaking the
whole cache.

Two migration modes:

  ENGINE  (--from-engine <oldhash> [--predicate ...]): a localized engine fix.
          A PROVEN predicate (not guessed) marks the affected columns.

  GAMEMASTER (--from-gamemaster <stamp> --old-gamemaster-file <path>): a
          gamemaster data change. Unlike the engine predicates, the affected
          set is COMPUTED from the actual old-vs-current pokemon/moves delta —
          no per-change predicate to hand-prove. A column is affected iff a
          gamemaster entry the battle READS for it changed or was removed.

Engine predicates (PROVEN, not guessed):

  signature_regroup_20260923 — the signature-dedup exactness fix f2401cd
                plus the neutral legacy guard cc87298 (--from-engine
                9ac12a2754a1). COMPUTED per column: affected iff the old and
                new signatures partition the column's profiles differently
                (old grouping rebuilt from a frozen pre-fix movable_axes and
                the old atk/1.2 CMP operand; parity with the real pre-fix
                module verified 1,504/1,504 columns, 2026-09-23).
  signature_fix_slayer_20260923 — the slayer side of the same bump
                (--slayer --from-engine 9ac12a2754a1). Fully blessing: the
                slayer worker never groups by signature.

  no_shadow_either_side_20260920 — the cmp_atk 1-ULP shadow-tie fix
                (--from-engine 36037e51a2ee). CMP now reads a CARRIED
                pre-shadow attack instead of `atk / SHADOW_ATK_BONUS`, whose
                round trip is one ULP low for some spreads. A column with no
                shadow on either side is bit-identical (effective_stats
                returns a non-shadow pair unchanged, so raw_atk == atk);
                anything with a shadow on either side can move, INCLUDING
                both-shadow, so shadow_xor is not a substitute here. Full
                delta proof in the predicate's docstring.

  shadow_xor  — bug #1 (the fire_now CMP gate using cmp_atk instead of
                shadow-boosted atk). A matchup's score changes ONLY when
                exactly one side is shadow. both-non-shadow: cmp_atk == atk
                on both sides, so the gate boolean is unchanged. both-shadow:
                dividing both atks by 1.2 preserves the `>` inequality, so
                the gate boolean is unchanged. Hence affected = (focal.shadow
                XOR opp.shadow). Proof pinned by tests/test_migrate_cache.py
                and the engine test tests/test_fire_now_cmp_shadow.py.

  self_debuff_either_side — bandaid[910] (the [910] defer gate using the
                defender's MAX-DAMAGE move instead of its bestChargedMove;
                --from-engine acdb94e0df72). The fix's behavioral delta is
                reachable ONLY when the ACTING pokemon's selected first charged
                move is self-debuffing, which requires it to own a
                self-debuffing charged move. A column simulates both
                orientations, so affected = (focal OR opponent owns a
                self-debuffing CM); a column is provably unchanged iff NEITHER
                does (BOTH-SIDED — an opponent-side self-debuff holder changes a
                non-self-debuff focal's column). Proof + completeness pinned by
                tests/test_migrate_cache.py and the engine A/B regression in
                tests/test_bandaid910_bestcm.py.

  cram_0v1_surf_gate_20260927 -- sheet v7: the (0,1) row's Surf-normalized
                gate (--from-engine 5a813036625c). Affected iff a pogodives
                column whose FOCAL is Cramorant with SURF plus a non-DIVE,
                non-SURF charged move; slayer fully blesses. Proof in the
                predicate's docstring.

  aegislash_blade_atk_20260927 -- Shield-form Aegislash charged-move
                estimates priced at the Blade atk (--from-engine
                32a20be48379; slayer 9b90c8d8b434). Affected iff EITHER
                side's species starts with 'Aegislash'; the slayer mirror is
                affected iff the scenario species does. Proof in the
                predicate's docstring.

  cram_0v1_rule_r_20260928 -- sheet v8 rule R: the (0,1) Surf gate keeps
                3.0 while behind on HP fraction (--from-engine 9f1947ee5614;
                slayer 587f61940e6f). Same affected set as
                cram_0v1_surf_gate_20260927 (a superset of what can move);
                slayer fully blesses. Proof in the predicate's docstring.

  inhash_deadcode_20260928 -- zero-caller dead-code deletions in the
                engine-hashed files (--from-engine 45cf73a2d23d; slayer
                0c54e07bc21b). Blesses everything; the proof (zero-reader
                evidence per symbol + oracle audit + a 60-column cached
                re-sim) is in the predicate's docstring.

  farmdown_order_20260928 -- DP farm-down state inserted before the
                charged-move expansions, PvPoke's order (--from-engine
                20d9f018970b; slayer 5dfdafc264f6). Affected iff EITHER
                side's fast move (or its form-change swap) is a 1-turn
                move; the slayer mirror iff the scenario's is. Proof in the
                predicate's docstring.

  neutral_batch_20260810 — the 2026-08-10 behavior-neutral bump
                (--from-engine 1415857072fa): comment rewording + the
                parse_types relocation into moves.py. Blesses everything
                (see the predicate's docstring for the proof sketch).

Preconditions enforced here:
  - ENGINE mode: only columns whose engine stamp == --from-engine are touched
    (scopes the predicate to the exact characterized delta), AND only columns
    whose per-column gamemaster stamp == the current gamemaster (so the
    from->to delta is engine-only — the predicate models nothing about
    gamemaster). v7: the gamemaster lives in the per-COLUMN sidecar, not the
    focal-dir meta, so a single dir can hold mixed vintages.
  - GAMEMASTER mode: only columns whose gamemaster stamp == --from-gamemaster
    are touched, AND only columns whose engine stamp == the current engine (so
    the from->to delta is gamemaster-only).

Default is --dry-run (report only). Pass --apply to write.

Usage:
  python scripts/migrate_cache.py --list-stamps
  python scripts/migrate_cache.py --from-engine <oldhash> [--predicate shadow_xor]
  python scripts/migrate_cache.py --from-engine <oldhash> --apply
  python scripts/migrate_cache.py --from-gamemaster <stamp> \
      --old-gamemaster-file <path-to-old-gamemaster.json> [--apply]
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sweep_cache  # noqa: E402
import slayer_cache  # noqa: E402


_SELF_DEBUFF_CM_IDS = None


def _self_debuff_charged_ids():
    """The set of charged moveIds flagged selfDebuffing by the ENGINE
    (moves.get_moves(), which sets the derived flag at moves.py:199).

    Memoized. MUST come from the engine path, not raw gamemaster move dicts —
    the raw dicts lack the computed ``selfDebuffing`` flag, and reading it off
    them silently yields all-False (the 2026-06-28 feasibility harness hit this
    exact trap and produced a false "gate never reached" reading)."""
    global _SELF_DEBUFF_CM_IDS
    if _SELF_DEBUFF_CM_IDS is None:
        from gopvpsim.moves import get_moves
        _, charged = get_moves()
        _SELF_DEBUFF_CM_IDS = {mid for mid, m in charged.items()
                               if m.get('selfDebuffing')}
    return _SELF_DEBUFF_CM_IDS


def _self_debuff_either_side(f, c):
    """bandaid[910] engine fix (pinned --from-engine acdb94e0df72).

    A column's score changes under the fix ONLY when, in some orientation, the
    ACTING pokemon's selected first charged move is self-debuffing — which
    requires that pokemon to OWN a self-debuffing charged move. A column
    simulates both orientations, so it is provably unchanged iff NEITHER side
    owns a self-debuffing charged move (BOTH-SIDED). Affected = the complement.

    The triage's earlier focal-only complement was UNSOUND: an opponent-side
    self-debuff holder changes a non-self-debuff focal's column (Lickitung
    focal vs Pangoro 92->284). Hence both sides.

    CAVEAT — the "owns a self-debuffing CM" test reads STATIC gamemaster flags,
    but battle.py's Registeel/Zap-Cannon clause (Pokemon.js:734-744 port)
    MUTATES selfDebuffing=True onto FOCUS_BLAST at battle time when it is paired
    with ZAP_CANNON within the buff-adjusted-DPE window — neither move is
    statically flagged, so this predicate can technically bless a
    FOCUS_BLAST+ZAP_CANNON column the [910] gate reaches (F2, 2026-07-02). That
    was MEASURED HARMLESS 2026-07-03: across every realistic FB+ZC carrier x all
    cached opponent variants (24,768 cells, clause firing in 502/688 pairs) the
    fix moved only the KO turn, never a stored cache plane, and 0/1616 live
    columns even carry the pair. But a future battle-time flag mutation is a
    trap: a sound predicate over MUTATING flags must union in the mutation's
    triggers, not read only the static gamemaster dict.

    FAIL-SAFE: if either side's moveset is missing/unresolvable, return True
    (AFFECTED, re-sim) — never bless a column we can't prove unchanged."""
    if not f or not c:
        return True
    fch = f.get('charged')
    cch = c.get('charged')
    if not fch or not cch:
        return True
    sd = _self_debuff_charged_ids()
    return bool(set(fch) & sd) or bool(set(cch) & sd)


def _cached_damage_refresh_20260925(f, c):
    """Moltres-G near-KO fix (pin --from-engine d78c67fd06a7 -> 5a813036625c;
    slayer --from-engine b22f67b6ca64 -> d3ce425c2ce4).

    The delta: the `_cached_damage` memo on each charged-move dict is now
    written at PvPoke's four refresh points (simulate start, OMT for BOTH
    sides' moves with no energy gate, would_shield, apply_form_change)
    instead of only for affordable moves inside OMT. The memo has exactly
    two readers: (1) OMT's own "can KO" test, which reads the value it just
    wrote in the same loop iteration and still gates on affordability, so
    its verdict is unchanged for every battle; (2) the post-DP bandaid[866],
    which fires only when the acting side's DP-chosen first move is
    self-debuffing (`cm_self_debuf[first_idx]`). A pokemon whose charged
    moves are all non-self-debuffing can never satisfy (2), so a column is
    provably unchanged iff NEITHER side owns a self-debuffing charged move
    (both orientations are simulated) -- the same shape and proof as
    `self_debuff_either_side`, including its Zap-Cannon battle-time
    mutation caveat (measured harmless 2026-07-03). Verified 2026-09-25 by
    the 243-cell oracle audit (only the six Moltres-G cells moved) and the
    full battle tier. Fail-safe: unreadable movesets -> affected.
    """
    return _self_debuff_either_side(f, c)


def _cram_0v1_surf_gate_20260927(f, c):
    """Sheet v7 Surf-normalized 0v1 gate (pin --from-engine 5a813036625c ->
    32a20be48379; slayer --from-engine d3ce425c2ce4 -> 9b90c8d8b434).

    The ENTIRE delta is in battle.py: row (0,1) of _POGODIVES_SHEET gains
    'surf_gate_dpe': 2.25, _cram_dive_gate_dpe gains a ``gulp_move_id``
    kwarg that substitutes that value for _POGODIVES_DIVE_GATE_DPE when the
    id is 'SURF', and pvpoke_dp's Cramorant gulp-prep site passes
    ``cms[_gulp_slot]['moveId']``. Nothing else changed.

    Reachability: _cram_dive_gate_dpe's sheet branch runs only under
    ``attacker._pogodives`` and is called only when the ATTACKER is in
    Cramorant form. In a sweep column only the FOCAL side gets the
    pogodives policy (deep_dive_lib/sweep.py; the opponent plays
    pvpoke_dp, so an opponent Cramorant is unmarked and gets 1.5 as
    before). So a column can change only if (a) policy == 'pogodives' and
    (b) the focal species is a Cramorant.

    Moveset narrowing, from the focal meta's stored 'charged' list: the new
    value is read only when the gulp slot (first charged move that is DIVE
    or SURF) is SURF. (c) no SURF -> never read. (d) SURF present but every
    other charged move is DIVE or SURF -> either the gulp slot is DIVE
    (field not read) or it is SURF and the non-gulp slot (PvPoke's typo'd
    predicate: first move != DIVE) is also SURF, so the compared DPE ratio
    is exactly 1.0, below both 1.5 and 2.25 -- same verdict. Hence affected
    iff Cramorant focal AND pogodives column AND SURF in the focal's charged
    moves AND some focal charged move is neither DIVE nor SURF (e.g. Fly +
    Surf, Hydro Pump + Surf; the latter over-deletes safely -- its Hydro
    Pump / Surf ratio is ~1.07, never near 2.25).

    Slayer mirrors are simmed with pvpoke_dp on both sides (never
    pogodives; no 'policy' in the scenario), so affected(scen, scen) is
    False and the slayer side fully blesses. Fail-safe: missing focal or
    column fields, or an unreadable focal moveset -> AFFECTED when the
    column is (or may be) a pogodives column.
    """
    if c is None or c.get('policy') != 'pogodives':
        return c is None
    if not f:
        return True
    sp = f.get('species')
    ch = f.get('charged')
    if not isinstance(sp, str) or not isinstance(ch, list):
        return True
    if not sp.startswith('Cramorant'):
        return False
    return 'SURF' in ch and any(m not in ('DIVE', 'SURF') for m in ch)


def _cram_0v1_rule_r_20260928(f, c):
    """Sheet v8 rule R (pin --from-engine 9f1947ee5614 -> 4b42f9d83690;
    slayer 587f61940e6f -> 3a2ed21a79ce: merged 2026-09-28 right after
    the farmdown_order_20260928 bump, so the from-engine hash is that
    bump's TO hash; the hash is the CLI's --from-engine argument, not
    baked in here).

    The ENTIRE delta is in battle.py: row (0,1) of _POGODIVES_SHEET gains
    'surf_early_when_behind': True, and _cram_dive_gate_dpe, inside the
    existing ``gulp_move_id == 'SURF' and 'surf_gate_dpe' in entry`` branch,
    skips the 2.25 substitution (keeping _POGODIVES_DIVE_GATE_DPE 3.0) when
    that key is set and attacker.hp / attacker.max_hp < defender.hp /
    defender.max_hp. Nothing else changed (the rest is comments/docstring).

    Touched set is a SUBSET of cram_0v1_surf_gate_20260927's: the new
    condition sits strictly inside the branch that predicate's proof
    characterizes (reachable only under ``attacker._pogodives``, attacker in
    Cramorant form, which in a sweep column means a pogodives column with a
    Cramorant focal; and the branch is entered only when the gulp slot is
    SURF, which with the typo'd non-gulp predicate needs SURF plus a
    non-DIVE, non-SURF charged move to compare anything other than a ratio
    of exactly 1.0). Outside that branch v7 and v8 return the same value, so
    the v7 predicate's affected set covers every column v8 can move. It
    over-deletes safely: HP + Surf columns (same-type ratio ~1.07, below
    both 2.25 and 3.0) cannot actually move. Slayer mirrors use pvpoke_dp on
    both sides, so the slayer side fully blesses. Fail-safe as the v7
    predicate (unreadable fields -> affected for a possible pogodives
    column). One-shot; never re-run against another --from-engine hash.
    """
    return _cram_0v1_surf_gate_20260927(f, c)


def _aegislash_blade_atk_20260927(f, c):
    """Shield-form charged estimate at the Blade atk (pin --from-engine
    32a20be48379 -> 45cf73a2d23d; slayer --from-engine 9b90c8d8b434 ->
    0c54e07bc21b).

    The ENTIRE delta is in battle.py: a new BattlePokemon._charged_atk_base
    feeds the charged-move rows of _ensure_dmg_cache, _ensure_dp_init_cache
    and the buff-delta stage rows of _ensure_dp_cache; the rest is comments
    (including the separate commit rewording the stale "EXPERIMENTAL /
    UNVALIDATED" mechanics='new' header -- comment-only, in this delta).
    It returns something other than ``self.atk`` only when the mon's CURRENT
    form's trigger is 'activate_charged' -- in the gamemaster, only
    aegislash_shield. So the change lives inside the damage caches OF a
    Shield-form Aegislash, and only a battle that contains an Aegislash can
    build one:
      * Shield-start Aegislash: from turn one.
      * Blade-start Aegislash: too -- a shielded Blade throw reverts it to
        Shield form, which then rebuilds these caches (38 such builds across
        the 36 Aegislash oracle cells), so Blade columns are affected as well.
      * The OTHER side of such a battle is affected even when it is not an
        Aegislash: its would_shield / turns-to-live read the Aegislash's
        cached charged damage (defender._cached_charged_dmgs), so the
        non-Aegislash side's decisions move with it.
    A battle with no Aegislash on either side never builds a Shield-form
    cache, so its columns are byte-identical -- blessed. Measured: the
    243-cell oracle audit moved exactly the six Aegislash x Azumarill
    cluster cells; a 1080-cell Aegislash sample moved 153 cells per seat.

    Slayer: mirrors are the focal vs itself, so a slayer entry contains an
    Aegislash iff its scenario species does -> affected(scen, scen) is True
    exactly for Aegislash scenarios.

    Fail-safe: missing side or species metadata -> AFFECTED. One-shot; never
    re-run against another --from-engine hash.
    """
    def _hit(side):
        if not side:
            return True
        sp = side.get('species')
        if not isinstance(sp, str) or not sp:
            return True
        return sp.startswith('Aegislash')
    return _hit(f) or _hit(c)


def _inhash_deadcode_20260928(f, c):
    """Dead-code deletions in the engine-hashed files (pin --from-engine
    45cf73a2d23d -> 20d9f018970b; slayer --from-engine 0c54e07bc21b ->
    5dfdafc264f6).

    The ENTIRE engine delta is deletions of code nothing reads, plus
    comments. Each symbol's zero-reader evidence is an AST scan of src/,
    scripts/ and tests/ (imports, attribute reads, string constants,
    keyword args), a repo-wide grep, and ruff F401/F841:
      * battle.py ``from .moves import type_effectiveness, stab`` -- every
        other importer takes both from gopvpsim.moves directly; no module
        reads them via gopvpsim.battle.
      * battle.py ``pvpoke_shield`` -- no caller; its one reference was an
        unused name in tests/test_battle.py's import list (removed with it).
      * battle.py pvpoke_dp local ``best_idx = dp_cache['best_idx']`` --
        never read; the key is always present (_ensure_dp_cache builds it
        unconditionally), so dropping the lookup cannot drop a KeyError.
      * battle.py _ensure_dp_cache local ``n = len(cms)`` -- never read;
        ``cms`` is a list, so len() has no side effect.
      * battle.py _resolve_charged parameter ``allow_dead_attacker`` -- both
        call sites pass the default False, so ``and not allow_dead_attacker``
        was always True; the guard is now just ``attacker.hp <= 0``.
      * _dp_jit.py _near_ko_dp_jit parameter ``fast_damage`` (+ its numba
        signature slot and the ``int(fast_damage)`` argument at the single
        call site in pvpoke_dp) -- documented "unused, kept for signature
        stability"; the kernel body never read it. pvpoke_dp's local
        ``fast_damage`` stays (it has other readers).
      * pokemon.py ``_LEVEL_CAP_EXCLUSIONS`` -- no reader anywhere.
      * Comments: the orphaned BattlePokemon "Deferred charged move" field
        comment (the field is long gone) and the stale "step 1.5 deferred
        charged" references in simulate(), now "step 2.5".
    No arithmetic, control-flow or data change anywhere in the hashed
    closure, so nothing is affected and every column (and slayer entry) is
    blessed. Proofs, 2026-09-28: (a) the battle tier (test_battle,
    test_form_change_oracle, test_pogodives*, test_new_turn_mechanics,
    test_dp_jit_equivalence, test_cramorant) green; (b) the full oracle
    audit ``audit_oracle_harness.py --mechanics new`` byte-identical to
    main's output (279 cells, 268 exact, 11 documented, 0 new, 0
    vanished); (c) 60 cached sweep columns stamped 45cf73a2d23d
    (stratified over GL/UL x focal shadow x opponent shadow x
    pvpoke/pogodives policy, bait and nobait) re-simulated at every stored
    IV row and scenario through deep_dive_lib.sweep.build_battle_pair +
    the worker's simulate call: 60/60 score AND energy planes exactly equal
    (2,211,840 cells); (d) profile_slayer A/B within noise. One-shot; never
    re-run against another --from-engine hash."""
    return False


_ONE_TURN_FAST_IDS = None


def _one_turn_fast_ids():
    """Fast moveIds whose ENGINE turn count is 1: ``cooldown // 500 == 1``,
    exactly how simulate() and apply_form_change derive ``_turns`` (a missing
    cooldown defaults to 500, i.e. 1 turn). Memoized; from moves.get_moves()."""
    global _ONE_TURN_FAST_IDS
    if _ONE_TURN_FAST_IDS is None:
        from gopvpsim.moves import get_moves
        fast, _ = get_moves()
        _ONE_TURN_FAST_IDS = {mid for mid, m in fast.items()
                              if m.get('cooldown', 500) // 500 == 1}
    return _ONE_TURN_FAST_IDS


def _farmdown_order_20260928(f, c):
    """DP farm-down insertion order ported to PvPoke's (pin --from-engine
    20d9f018970b -> 9f1947ee5614; slayer --from-engine 5dfdafc264f6 ->
    587f61940e6f).

    The ENTIRE engine delta: in pvpoke_dp's near-KO loop (battle.py) and its
    numba twin (_dp_jit.py), the farm-down state of a popped state is now
    inserted BEFORE that state's charged-move expansions instead of after
    them; the rest is comments. The inserted states and every insertion rule
    are unchanged, so the resulting queue can differ only in where the
    farm-down state FD (turn fd = t + fm_to_ko * fast_turns) sits relative
    to the expansion states X of the same pop:
      * old order: FD goes after every state with turn <= fd, so X precedes
        FD iff turn(X) <= fd;
      * not-ready X (strict-< insert) lands before all same-turn states,
        FD included, so X precedes FD iff turn(X) <= fd -- identical;
      * ready X (turn t+1, <= insert, with a dedup scan over turn == t+1)
        now lands after FD iff fd <= t+1, and its dedup can see FD only if
        fd == t+1. Both differ from the old order only when fd == t+1.
    Relative order among non-FD states is untouched (every insertion index
    is a pure turn comparison). So the DP output can change only when
    fm_to_ko * fast_turns == 1; fm_to_ko >= 1 (hp > 0), so the DP-running
    side's fast move must be a 1-turn move. Both sides run pvpoke_dp in
    a column (and pogodives columns reach the same near-KO loop), so a
    column is affected iff EITHER side's fast move is 1-turn.

    Form change: apply_form_change swaps in the alt form's fast move, and
    only Aegislash's differs from the stored one (the CHARGE_* <-> plain
    Psycho Cut / Air Slash map; Cramorant/Mimikyu/Morpeko keep theirs). The
    stored fast id is unioned with formchange.form_change_swapped_moves, so
    any swapped-in fast move is checked too (none of the current swaps is
    1-turn; this is the conservative reading).

    Slayer: mirrors -> affected(scen, scen) iff the scenario's fast move
    (or its swap) is 1-turn.

    Measured: the 297-cell oracle audit is byte-identical to main's; the
    1080-cell Aegislash sample moved 7 cells per seat, all to PvPoke-exact,
    every one with a 1-turn fast move on the moving side (Sand Attack,
    Dragon Breath, Dunsparce's Bite; Registeel's Lock On for F4).

    Fail-safe: missing side, missing/non-string fast id, or a fast id the
    engine cannot resolve -> AFFECTED. One-shot; never re-run against
    another --from-engine hash.
    """
    from gopvpsim.formchange import form_change_swapped_moves
    from gopvpsim.moves import get_moves
    known_fast = get_moves()[0]
    one_turn = _one_turn_fast_ids()

    def _hit(side):
        if not side:
            return True
        fid = side.get('fast')
        if not isinstance(fid, str) or fid not in known_fast:
            return True
        ids = {fid} | form_change_swapped_moves([fid])
        return bool(ids & one_turn)
    return _hit(f) or _hit(c)


def _neutral_batch_20260810(f, c):
    """2026-08-10 behavior-neutral engine-hash batch (pinned --from-engine
    1415857072fa). The ENTIRE engine delta at this bump is: (a) comment-only
    rewording in battle.py (the would_shield/always-shield reattribution per
    docs/reviews/2026-08-09_would_shield_diagnosis.md; bytecode-identical),
    (b) parse_types relocated VERBATIM from data.py (unhashed) into moves.py
    (hashed; test-suite review F5), and (c) the matching import-statement
    reshuffles in battle.py/formchange.py. No arithmetic, control-flow, or
    data change anywhere in the hashed closure, so no column's scores can
    change: nothing is affected, every column is blessed. One-shot; never
    re-run against any other --from-engine hash."""
    return False


def _cramorant_port_20260824(f, c):
    """Cramorant / Gulp Missile engine port (pin --from-engine 5839391a7596).

    The port's hashed engine delta (battle.py + formchange.py +
    deep_dive_signature.py) changes a column's scores ONLY when:
      (a) a Cramorant (any form) participates -- every new mechanic is
          species-gated: the 'variable' formchange branch, the
          _holding_prey / _base_species_id gates on missile insertion,
          the Dive/Surf-ASAP rule, the [918] widening, would_shield tail
          rules 2-4, both pvpoke_simulate_shield gates, and the mirror
          use_priority rule; or
      (b) an Aegislash participates -- would_shield tail rule 1 (the
          upstream 78c64048a relocation into wouldShield) changes the
          ATTACKER's model of an aegislash_shield defender at DP sites.
    For every other battle the refactor is behavior-identical:
    _form_idx == int(_form_is_alt) for 2-form configs, matches_move
    preserves the ANY/exact semantics, the index-driven _resolve_charged
    iterates exactly like the for-loop it replaced when nothing is
    inserted (insertion requires a prey-holding Cramorant), the
    used_shield hoisting is an exact refactor, the instant/ignoresFaint
    tag guards are vacuous for every non-missile move, and the signature
    changes only append moves for entries carrying extraChargedMoves +
    formChange (Cramorant alone). data.py's rankings-'none' fix is NOT
    part of the hashed delta, and a changed moveset resolution produces a
    different column KEY (clean miss), never stale content. Evidence:
    the full suite, the 243-cell oracle audit with all 207 pre-existing
    cells unchanged, a flat perf A/B, and the 2026-08-24 adversarial
    review -- see DEVELOPER_NOTES "Form change gotchas" item 5.

    Fail-safe: missing species metadata -> AFFECTED.
    """
    def _hit(side):
        if not side:
            return True
        sp = side.get('species')
        if not sp:
            return True
        return sp.startswith(('Cramorant', 'Aegislash'))
    return _hit(f) or _hit(c)


_FORM_CHANGE_SPECIES_PREFIXES = ('Aegislash', 'Cramorant', 'Mimikyu', 'Morpeko')


def _form_change_either_side(f, c):
    """Aegislash reuse leak fix, clone commit e3de87d (pin --from-engine
    e4d380ec3e5e, the 2026-09-12/14 rebake's engine).

    The hashed delta is two edits to battle.py, both reachable ONLY through
    a Pokemon that owns a form change:
      (1) priority-shuffle clause 4 now snapshots the three keys it stamps
          (guarded by `active_form_sid == 'aegislash_shield'`, i.e. an
          Aegislash in Shield form) and reset_for_battle restores them --
          a dict that was never stamped is untouched (_restore_shuffle_stamp
          returns on a missing snapshot);
      (2) reset_for_battle's `self._form_change is not None` branch grew an
          `else` (form-changer ending in its base form) that invalidates the
          damage / DP caches on both sides.
    A pair with NO form-change species on either side never enters either
    branch, so its columns are byte-identical -- blessed. Any pair with a
    form-change species on EITHER side (the opponent's form change reaches
    the focal's caches through the both-sides invalidation) is re-simmed.
    Form-change species = the gamemaster entries carrying `formChange`:
    Aegislash (Blade/Shield), Cramorant (+ Gulping/Gorging), Mimikyu
    (+ Busted), Morpeko (Full Belly). Measured blast radius is narrower
    (only Aegislash (Blade) columns actually moved: 24% of a Cramorant-vs-
    Blade column, every column of the Blade dive; Cramorant / Mimikyu /
    Morpeko / Shield seq-vs-fresh identical on 128 IVs x 76 opponents), but
    the PROVABLE superset is what a predicate must be. Fail-safe: missing
    species metadata -> AFFECTED. Pinned by tests/test_migrate_cache.py and
    the engine reuse test (aegislash-blade-azumarill param)."""
    def _hit(side):
        if not side:
            return True
        sp = side.get('species')
        if not sp:
            return True
        return str(sp).startswith(_FORM_CHANGE_SPECIES_PREFIXES)
    return _hit(f) or _hit(c)


def _no_shadow_either_side_20260920(f, c):
    """cmp_atk 1-ULP shadow-tie fix (pin --from-engine 36037e51a2ee).

    The hashed delta at this bump is exactly three edits, and all three are
    about ONE number: the pre-shadow attack that charge-move priority reads.
      (1) ``pokemon.Pokemon.raw_atk`` -- a NEW property. Nothing else reads
          it; no existing expression changed.
      (2) ``formchange`` -- ``FormData`` gains ``raw_atk``, the three
          builders name the raw attack they were already passing INTO
          ``effective_stats`` as its first argument (an extracted local,
          not a new computation), and ``apply_form_change`` copies it onto
          the BattlePokemon beside the ``atk`` it already copied.
      (3) ``battle.BattlePokemon`` -- a new ``raw_atk`` init field, a
          ``__post_init__`` fallback, and ``cmp_atk`` returning that field
          instead of ``self.atk / SHADOW_ATK_BONUS``.

    Where can a score move? Only through ``cmp_atk``, and only when the two
    expressions disagree:
      * NEITHER side shadow: ``cmp_atk`` was ``self.atk`` before and is
        ``raw_atk`` now, and ``effective_stats`` returns a non-shadow pair
        UNCHANGED, so ``raw_atk == atk`` bit for bit on both sides. Every
        comparison, every DP table, every damage number is identical.
        BLESSED.
      * EITHER side shadow: the old value was ``fl(fl(x * 6/5) / (6/5))``,
        which is one ULP low for some x (Quagsire 0/15/14 is the measured
        case). A one-sided shadow can therefore lose an exact CMP tie it
        should hold; a TWO-sided shadow can gain a false tie, because the
        round trip can map two distinct raw attacks onto one float. Both
        directions flip who throws first, which is winner-affecting.
        AFFECTED. (This is why the pre-existing ``shadow_xor`` predicate is
        NOT reusable here: it blesses both-shadow columns, which this delta
        can move.)

    Nothing else in the delta is reachable: ``raw_atk`` has exactly one
    consumer, and a mon built by a path that does not supply it gets the
    old division back from ``__post_init__``, so the blessing is if
    anything conservative.

    Fail-safe: missing side metadata -> AFFECTED, never bless what we
    cannot read. One-shot; never re-run against another --from-engine hash.
    Pinned by tests/test_migrate_cache.py and the engine tests in
    tests/test_fire_now_cmp_shadow.py.
    """
    for side in (f, c):
        if not side:
            return True
        if 'shadow' not in side:
            return True
        if side.get('shadow'):
            return True
    return False


# ---------------------------------------------------------------------------
# 2026-09-23: signature-dedup exactness fix (f2401cd) + legacy guard (cc87298)
# ---------------------------------------------------------------------------

def _movable_axes_pre_20260923(side, other):
    """deep_dive_signature.movable_axes EXACTLY as it was before f2401cd
    (frozen copy: no DP-projection attack clause). Used only to rebuild the
    OLD grouping for signature_regroup_20260923."""
    import deep_dive_signature as sig
    own_all, own_charged = sig._side_moves(side)
    oth_all, oth_charged = sig._side_moves(other)

    def b(m):
        return m.get('buffs') or (0, 0)

    atk_mov = side['native_atk'] or any(
        b(m)[0] != 0 and sig._chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('self', 'both')
        for m in own_all if m.get('buffs')
    ) or any(
        b(m)[0] > 0 for m in own_charged if m.get('buffs')
    ) or any(
        b(m)[0] != 0 and sig._chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('opponent', 'both')
        for m in oth_all if m.get('buffs')
    )
    def_mov = side['native_def'] or any(
        b(m)[1] != 0 and sig._chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('self', 'both')
        for m in own_all if m.get('buffs')
    ) or any(
        b(m)[1] != 0 and sig._chance(m) > 0
        and m.get('buffTarget', 'opponent') in ('opponent', 'both')
        for m in oth_all if m.get('buffs')
    ) or any(
        b(m)[0] <= 0 and b(m)[1] != 0 for m in oth_charged if m.get('buffs')
    )
    return atk_mov, def_mov


def _with_pre_20260923_cmp(side):
    """Copy of a signature side whose CMP operand is the OLD expression:
    effective atk / 1.2 on a shadow side, effective atk otherwise."""
    div = 1.2 if side.get('shadow') else 1.0
    return {**side, 'forms': [{**f, 'cmp_atk': f['atk'] / div}
                              for f in side['forms']]}


def _old_and_new_groups(focal_side, opp_side):
    import deep_dive_signature as sig
    new = sig._signature_groups(focal_side, opp_side, False)
    saved = sig.movable_axes
    sig.movable_axes = _movable_axes_pre_20260923
    try:
        old = sig._signature_groups(_with_pre_20260923_cmp(focal_side),
                                    _with_pre_20260923_cmp(opp_side), False)
    finally:
        sig.movable_axes = saved
    return old, new


_FOCAL_SIDE_MEMO = {}


def _focal_side_for(meta):
    """Signature focal side for a focal dir's meta (memoized: every column
    of one dir shares it). Built exactly the way iv_sweep builds it."""
    key = json.dumps(meta, sort_keys=True, default=str)
    if key not in _FOCAL_SIDE_MEMO:
        import deep_dive_signature as sig
        from deep_dive_lib.sweep import (compute_iv_metadata,
                                         group_ivs_by_stat_profile)
        from gopvpsim.moves import get_moves, parse_types
        from gopvpsim.pokemon import LEAGUE_CAPS, get_pokemon_entry
        fast_db, charged_db = get_moves()
        fmon = get_pokemon_entry(meta['species'])
        iv_meta = compute_iv_metadata(
            meta['species'], meta['league'], shadow=meta['shadow'],
            iv_floor=meta.get('iv_floor'),
            focal_max_level=meta.get('focal_max_level'))
        _p2i, pdata = group_ivs_by_stat_profile(
            iv_meta, per_iv=fmon.get('formChange') is not None)
        plist = [(pk, *d) for pk, d in pdata.items()]
        _FOCAL_SIDE_MEMO.clear()      # one focal dir at a time (sorted walk)
        _FOCAL_SIDE_MEMO[key] = sig.build_focal_side(
            fmon, parse_types(fmon), dict(fast_db[meta['fast']]),
            [dict(charged_db[c]) for c in meta['charged']], plist,
            LEAGUE_CAPS[meta['league']], meta['shadow'])
    return _FOCAL_SIDE_MEMO[key]


def _signature_regroup_20260923(f, c):
    """Signature-dedup exactness fix (pin --from-engine 9ac12a2754a1).

    The hashed delta 9ac12a2754a1 -> d78c67fd06a7 is exactly two files:
      (1) battle.py, cc87298: simulate() RAISES on mechanics='legacy'
          without an env opt-in, plus a docstring rewrite. A battle either
          runs byte-identically or refuses to start; no cached column (all
          simmed on 'new') can change. Neutral.
      (2) deep_dive_signature.py, f2401cd: the CMP column uses the carried
          pre-shadow attack instead of atk / 1.2, and movable_axes counts a
          side's own chance-1 opponent-def-debuff charged moves as moving
          its attack axis (pvpoke_dp's _cm_buff_delta projection).

    The signature only chooses WHICH profiles share a representative sim;
    a column's scores are a function of that partition (every member gets
    its representative's result). So a column is unchanged iff the old and
    new signatures partition its profiles identically -- computed here
    exactly, per column, by rebuilding both groupings from the stored focal
    meta and opponent fields the way iv_sweep builds them. The OLD grouping
    uses a frozen copy of the pre-fix movable_axes and the old CMP operand.

    An identical partition is sufficient but not necessary for unchanged
    scores (a changed partition can still land on the same numbers), so
    this over-deletes slightly and never blesses a changed column.

    Fail-safe: any missing field, unknown species/move, an opponent level
    the stored IVs do not reproduce, or any exception -> AFFECTED.
    Measured 2026-09-23 on a 3,008-column sample: 15.6% affected.
    """
    try:
        import deep_dive_signature as sig
        from gopvpsim.moves import get_moves, parse_types
        from gopvpsim.pokemon import (LEAGUE_CAPS, Pokemon, get_pokemon_entry,
                                      get_species)
        if not f or not c:
            return True
        fast_db, charged_db = get_moves()
        base = get_species(c['species'])
        a, d, s = c['ivs']
        p = Pokemon(c['species'], base['atk'], base['def'], base['hp'],
                    a, d, s, float(c['level']), bool(c.get('shadow', False)))
        omon = get_pokemon_entry(c['species'])
        opp = {'species': c['species'], 'types': parse_types(omon),
               'atk': p.atk, 'def_': p.def_, 'hp': p.hp,
               'fm': dict(fast_db[c['fast']]),
               'cms': [dict(charged_db[x]) for x in c['charged']],
               'shadow': bool(c.get('shadow', False)), 'mon': omon,
               'ivs': (a, d, s), 'level': float(c['level'])}
        old, new = _old_and_new_groups(
            _focal_side_for(f),
            sig.build_opp_side(opp, LEAGUE_CAPS[f['league']]))
        norm = lambda g: sorted(tuple(m) for _r, m in g)  # noqa: E731
        return norm(old) != norm(new)
    except Exception:
        return True


def _signature_fix_slayer_20260923(f, c):
    """Slayer-cache side of the same bump (pin --slayer --from-engine
    9ac12a2754a1: the 2026-09-20 bake stamped slayer entries with the SWEEP
    hash, before e871341 gave the slayer cache its own stamp).

    The slayer stamp is sha(sweep engine hash + deep_dive_slayer.py), so it
    moved only because the sweep hash did. Of that delta: (1) the battle.py
    legacy guard is neutral (see signature_regroup_20260923); (2) the
    signature file is never used on the slayer path -- deep_dive_slayer.py
    does not import deep_dive_signature (pinned by
    tests/test_migrate_cache.py), so slayer scores cannot depend on it.
    deep_dive_slayer.py is byte-identical since bed2c9e (09-20 13:33, before
    the bake); e871341 and d5281ed changed only slayer_cache.py's stamp
    scheme and key-function signature (same key values for mechanics='new',
    which the bake used). Fully blessing.
    """
    return False


def _mega_ml_cap_20261117(f, c):
    """Mega Level 4 Master League ceiling (pin --from-engine 3d125a0e165f).

    The hashed delta since 3d125a0e165f is ONE behavior edit plus comments:
      (1) ``pokemon.Pokemon.at_best_level`` raises a supermega's ceiling to
          52 only when ``max_cp < LEAGUE_CAPS['master']`` (pvpoke 426e5e9f3).
          In a capped league the condition is unchanged, so every GL/UL/
          Little column is byte-identical. In Master League only a
          ``supermega``-tagged species (``mega_level == 4``) ever took the
          raise, so a Master column with no supermega on either side is
          identical too.
      (2) comment/docstring-only edits in battle.py and formchange.py
          (citation pointers, the Morpeko toggle fallback note).
    Affected iff league is Master AND either side is a supermega. Slayer:
    affected(scen, scen), same test. Fail-safe: missing league or species
    -> AFFECTED. One-shot; never re-run against another --from-engine.
    """
    from gopvpsim.pokemon import MEGA_LEVEL_SUPERMEGA, mega_level
    league = (f or {}).get('league') or (c or {}).get('league')
    if not isinstance(league, str):
        return True
    if league != 'master':
        return False
    for side in (f, c):
        sp = (side or {}).get('species')
        if not isinstance(sp, str) or not sp:
            return True
        if mega_level(sp) == MEGA_LEVEL_SUPERMEGA:
            return True
    return False


# affected(focal_fields, col_fields) -> True if the engine change changed
# this column's scores (must be re-simmed); False if provably unchanged.
PREDICATES = {
    'mega_ml_cap_20261117': _mega_ml_cap_20261117,
    'no_shadow_either_side_20260920': _no_shadow_either_side_20260920,
    'form_change_either_side_20260912': _form_change_either_side,
    # 2026-09-12 sheet v6 (pin --from-engine 1436a17ffbb2, the engine AFTER
    # the Aegislash fix): (1,0) 'lead_ready_ko' and (2,2) 'lead_ready_chip'
    # -- two new tank_rule branches inside _cram_tank_mult, reachable only
    # under `defender._pogodives` (the sheet lookup is inside that guard),
    # plus the two sheet-row strings. Unmarked battles are byte-identical
    # (stride-61 adjacency: 560 slices of the unchanged rows identical to
    # the shipped tensors; full battle tier green). Affected = pogodives-
    # tier columns only, same shape as the v3/v4/v5 sheet migrations;
    # fail-safe on unreadable fields.
    'pogodives_sheet_v6_20260912': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    'shadow_xor': lambda f, c: bool(f.get('shadow')) != bool(c.get('shadow')),
    'self_debuff_either_side': _self_debuff_either_side,
    'cached_damage_refresh_20260925': _cached_damage_refresh_20260925,
    'cram_0v1_surf_gate_20260927': _cram_0v1_surf_gate_20260927,
    'aegislash_blade_atk_20260927': _aegislash_blade_atk_20260927,
    'cram_0v1_rule_r_20260928': _cram_0v1_rule_r_20260928,
    'neutral_batch_20260810': _neutral_batch_20260810,
    'inhash_deadcode_20260928': _inhash_deadcode_20260928,
    'farmdown_order_20260928': _farmdown_order_20260928,
    'cramorant_port_20260824': _cramorant_port_20260824,
    # 2026-08-24 policy-lab knob plumbing (pin --from-engine bf1601ae0dc1):
    # module globals defaulting to the exact literals they replaced
    # (_CRAM_DIVE_GATE_DPE 1.5, _CRAM_DIVE_GATE_HP 1.3, _CRAM_TANK_MULT 2.2,
    # _CRAM_DELAY_GORGING/False adds a vacuous `not False and ...` clause,
    # _CRAM_LETHAL_DIVE_SHIELD_FIX/False makes `use_shield = bool(False)`).
    # Behavior-identical for EVERY column (knob-liveness + default pins in
    # tests/test_cramorant.py; the 36 Cramorant oracle cells re-verified
    # exact post-plumbing) -- fully-blessing, like neutral_batch_20260810.
    'cramorant_knobs_20260824': lambda f, c: False,
    # (legacy_guard_20260922 was REMOVED unrun on 2026-09-23: it blessed
    # everything from 9ac12a2754a1, but the signature fix f2401cd landed in
    # the same hash delta, so running it would have blessed the ~15% of
    # columns that fix changes. Both deltas are covered by the two
    # *_20260923 predicates below -- see their docstrings.)
    'signature_regroup_20260923': _signature_regroup_20260923,
    'signature_fix_slayer_20260923': _signature_fix_slayer_20260923,
    # 2026-08-25 pogodives overlay (pin --from-engine <pre-overlay hash>):
    # per-side _pogodives flag threading + the pogodives_dp/pogodives_shield
    # policies + POGODIVES_CASE_SPECIES_PREFIXES. Behavior-identical for
    # every battle without the flag (full suite + 243-cell audit + the
    # non-Cram fallback-invariant tests), and NO cached column was ever
    # simmed with the flag set -- fully-blessing.
    'pogodives_overlay_20260825': lambda f, c: False,
    # 2026-08-25 late: the 2-0 start exemption (round-7 verdict) changes
    # ONLY pogodives-tier behavior -- the flag gate in simulate()'s
    # marking loop is inert for unmarked battles (full suite + the
    # 36-cell oracle audit unchanged). Affected = columns simmed under
    # the pogodives tier (the 'policy' column-key field); everything
    # else blesses. Fail-safe: unreadable column fields -> affected.
    'pogodives_2_0_exemption_20260825': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    # 2026-08-26 overnight strict-bar campaign: the per-start-scenario
    # strategy sheet (_POGODIVES_SHEET + sheet-conditioned gate/tank
    # helpers + _start_shields threading). Every change is inside
    # `_pogodives`-gated branches or the marking loop; unmarked battles
    # are byte-identical (full suite incl. the non-Cram fallback
    # invariant + 319-test battle tier green post-thread). Affected =
    # pogodives-tier columns only; fail-safe on unreadable fields.
    'pogodives_sheet_20260826': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    # 2026-08-26 sheet v3 (skeptic round): 2v2 row goes gate-only, the
    # 2v1 ready-nuke row and gate hooks land. Same shape: every change
    # is _pogodives-gated; affected = pogodives-tier columns only.
    'pogodives_sheet_v3_20260826': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    # 2026-08-26 sheet v4 (margin survey + 2v2 loaded-tank discovery):
    # same shape again -- every change _pogodives-gated.
    'pogodives_sheet_v4_20260826': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    # 2026-08-26 sheet v5 (0v0 cmp_e_or_dive gate + 1v0 loaded-tank at
    # 1.9, post-skeptic): same shape -- _pogodives-gated only.
    'pogodives_sheet_v5_20260826': lambda f, c: (
        c is None or c.get('policy') == 'pogodives'),
    # 2026-08-27 cancelled-charged timeline logging (pin --from-engine
    # bff4191c3cfe). The ENTIRE
    # delta since that hash is display-only: a new log_cancel() closure
    # plus four `if log: log_cancel(...)` statements added INSIDE the four
    # existing charged-move cancel branches in _resolve_charged, each
    # immediately before a `continue` that is unchanged. No stat, energy,
    # HP, shield, buff or control-flow value is read or written, and the
    # timeline is not consulted by simulate(); with log=False (how every
    # sweep column is simmed) nothing is even formatted. Fully-blessing,
    # like neutral_batch_20260810 / cramorant_knobs_20260824. Evidence:
    # the fast tier + the battle/cramorant/pogodives oracle tiers green,
    # a flat 3x3 perf A/B (5,973 -> 5,947 sims/s, 0.4% = noise), and the
    # UL Cramorant-vs-Lapras 1-1 reference cell unchanged at 662.
    'cancelled_charged_log_20260827': lambda f, c: False,
}


def _narrow_hash(gm):
    """Narrowed sim-relevant gamemaster hash of a parsed blob (matches
    sweep_cache.gamemaster_hash's value)."""
    blob = json.dumps(sweep_cache.gamemaster_subset(gm), sort_keys=True,
                      separators=(',', ':'))
    return hashlib.md5(blob.encode()).hexdigest()[:12]


def _name_index(gm):
    """speciesName -> [speciesId, ...] (a display name can map to several
    forms, e.g. Lanturn/Cradily/Golisopod)."""
    idx = {}
    for p in gm['pokemon']:
        idx.setdefault(p['speciesName'], []).append(p['speciesId'])
    return idx


def _id_map(gm, key, idkey):
    return {x[idkey]: x for x in gm[key]}


def build_gamemaster_delta(old_gm, new_gm):
    """Return (affected_fn, info) for the old->new gamemaster delta.

    ``affected_fn(focal_fields, col_fields)`` is True iff a gamemaster entry
    the battle READS for this column changed-or-was-removed. Computed from the
    actual data, not a hand-proven predicate. Soundness rests on:

      - Only gm['pokemon'] and gm['moves'] affect a score (everything else —
        CPM/type-chart/STAB/shadow mults — is hardcoded; see
        sweep_cache.gamemaster_subset). So touched = the pokemon/moves entries
        that differ.
      - touched is REMOVED-or-CHANGED only (not ADDED): a column baked at the
        old gm can only reference ids that existed THEN, so an added id touches
        nothing existing. (This also makes a purely-additive delta — e.g. "a
        new species was added" — a trivial bless-all.)
      - A column reads the BASE pokemon entry for its species (shadow stats =
        base x hardcoded mult, NOT the redundant gm '_shadow' entry), PLUS any
        form-change alternative-form entry read at battle time
        (formchange.py), PLUS the move entries both sides use — including
        form-change SWAPPED-IN moves that the stored moveset does not list
        (Aegislash's plain<->AEGISLASH_CHARGE_* fast move, Morpeko's Aura Wheel
        toggle; see form_change_swapped_moves).
      - If a column's stored display name can't be resolved to any id in either
        gm, we can't prove it unaffected -> AFFECTED (re-sim).
    """
    from gopvpsim.formchange import form_change_swapped_moves
    # Compare what the stamp hashes: entries minus the non-sim fields, so a
    # searchPriority-only edit touches nothing.
    old_gm = sweep_cache.gamemaster_subset(old_gm)
    new_gm = sweep_cache.gamemaster_subset(new_gm)
    old_pk = _id_map(old_gm, 'pokemon', 'speciesId')
    new_pk = _id_map(new_gm, 'pokemon', 'speciesId')
    old_mv = _id_map(old_gm, 'moves', 'moveId')
    new_mv = _id_map(new_gm, 'moves', 'moveId')
    old_names = _name_index(old_gm)
    new_names = _name_index(new_gm)

    def _dump(x):
        return json.dumps(x, sort_keys=True) if x is not None else None

    touched_species = {sid for sid in old_pk
                       if _dump(old_pk[sid]) != _dump(new_pk.get(sid))}
    touched_moves = {mid for mid in old_mv
                     if _dump(old_mv[mid]) != _dump(new_mv.get(mid))}

    def _form_expand(ids):
        """Transitively add formChange.alternativeFormId targets (read at
        battle time), using both gms so a form relationship present in either
        vintage is honored. alternativeFormId 'variable' is not a real id --
        its target set is species-specific (mirrors formchange.
        _build_variable_form_change / PvPoke Battle.js's switch); without the
        mapping the prey forms fall out of the read set and a prey-form-only
        gamemaster patch would wrongly bless Cramorant columns (F1-class
        hole, found by the 2026-08-24 port review)."""
        variable_targets = {
            'cramorant': ('cramorant_gulping', 'cramorant_gorging'),
        }
        out, stack = set(), list(ids)
        while stack:
            sid = stack.pop()
            if sid in out:
                continue
            out.add(sid)
            for pk in (old_pk, new_pk):
                e = pk.get(sid)
                if not e:
                    continue
                fc = e.get('formChange') or {}
                alt = fc.get('alternativeFormId')
                if alt == 'variable':
                    targets = variable_targets.get(sid)
                    if targets is None:
                        # A NEW variable form-changer this table doesn't
                        # know: we cannot enumerate its read set, so fail
                        # safe -- the caller treats None as unresolvable
                        # and marks the column AFFECTED (re-sim).
                        return None
                    stack.extend(t for t in targets if t not in out)
                elif alt and alt not in out:
                    stack.append(alt)
        return out

    def resolved_ids(name, shadow):
        cands = set(old_names.get(name, [])) | set(new_names.get(name, []))
        # Shadow combat stats come from the BASE entry; strip the suffix so a
        # base-entry change is caught even if the redundant '_shadow' copy
        # wasn't regenerated.
        cands = {c[:-7] if c.endswith('_shadow') else c for c in cands}
        if not cands:
            return None  # unresolvable -> caller treats as AFFECTED
        return _form_expand(cands)

    def affected(focal_fields, col_fields):
        if not touched_species and not touched_moves:
            return False  # purely-additive (or no-op) delta: nothing existing
        rf = resolved_ids(focal_fields.get('species'),
                          focal_fields.get('shadow'))
        ro = resolved_ids(col_fields.get('species'),
                          col_fields.get('shadow'))
        if rf is None or ro is None:
            return True
        if (rf | ro) & touched_species:
            return True
        used = {focal_fields.get('fast'), col_fields.get('fast')}
        used |= set(focal_fields.get('charged') or [])
        used |= set(col_fields.get('charged') or [])
        # Form-change species read gamemaster move entries NOT in the stored
        # moveset (Aegislash reverts its fast move to/from the plain variant;
        # Morpeko toggles Aura Wheel Electric/Dark). A patch touching only a
        # swapped-in counterpart changes such a column's scores, so union the
        # counterparts in or those columns would be wrongly blessed (F1).
        used |= form_change_swapped_moves(m for m in used if m)
        return bool(used & touched_moves)

    info = {
        'touched_species': sorted(touched_species),
        'touched_moves': sorted(touched_moves),
        'added_species': sorted(set(new_pk) - set(old_pk)),
        'added_moves': sorted(set(new_mv) - set(old_mv)),
    }
    return affected, info


def _iter_columns(cache_dir):
    """Yield (focal_dir, meta_fields, json_path, engine_stamp, gm_stamp,
    col_fields) for every stored column under ``cache_dir``. v7: the engine
    AND gamemaster stamps both live in the per-column sidecar."""
    cache_dir = Path(cache_dir)
    if not cache_dir.exists():
        return
    for focal_dir in sorted(cache_dir.iterdir()):
        if not focal_dir.is_dir():
            continue
        meta_p = focal_dir / 'meta.json'
        try:
            meta = json.loads(meta_p.read_text())
        except Exception:
            continue
        for jp in sorted(focal_dir.glob('*.json')):
            if jp.name == 'meta.json':
                continue
            side = sweep_cache.read_sidecar(jp)
            if side is None:
                continue
            yield (focal_dir, meta, jp, side.get('engine'),
                   side.get('gamemaster'), side.get('col'))


def _print_stamp_census(counts_by_label):
    for label, counts, cur in counts_by_label:
        print(f"\n{label} stamps:")
        if not counts:
            print("  (none)")
        for stamp, n in counts.most_common():
            tag = '  <- current' if stamp == cur else ''
            print(f"  {n:>8}  {stamp}{tag}")


def list_stamps(cache_dir, slayer_dir=None):
    eng = Counter()
    gm = Counter()
    for _fd, _meta, _jp, e_stamp, gm_stamp, _col in _iter_columns(cache_dir):
        eng[e_stamp] += 1
        gm[gm_stamp] += 1
    cur_e = sweep_cache.engine_hash()
    cur_gm = sweep_cache.gamemaster_hash()
    print("=== SWEEP cache ===")
    print(f"current engine hash:     {cur_e}")
    print(f"current gamemaster hash: {cur_gm}")
    _print_stamp_census((('engine', eng, cur_e), ('gamemaster', gm, cur_gm)))

    # The slayer cache has its OWN engine stamp as of 2026-09-22 (it also
    # hashes scripts/deep_dive_slayer.py), so printing only the sweep hash
    # here would hand the operator the wrong --from-engine for --slayer.
    sdir = Path(slayer_dir or slayer_cache.CACHE_DIR)
    seng = Counter()
    sgm = Counter()
    if sdir.exists():
        for jp in sorted(sdir.glob('*.json')):
            e_stamp, gm_stamp, _scen = slayer_cache.read_stamp(jp)
            seng[e_stamp] += 1
            sgm[gm_stamp] += 1
    cur_se = slayer_cache.slayer_engine_hash()
    print(f"\n=== SLAYER cache ({sdir}) ===")
    print(f"current slayer engine hash: {cur_se}")
    print(f"current gamemaster hash:    {cur_gm}")
    _print_stamp_census((('engine', seng, cur_se),
                         ('gamemaster', sgm, cur_gm)))


def _bless(jp, engine, gamemaster):
    """Update only the sidecar's stamps; the .npz (provably-valid scores) is
    left untouched. Routes through sweep_cache.bless_sidecar (read-modify-
    write) so every OTHER sidecar field -- including any a future
    put_column adds -- survives the migration verbatim (entry 3e; the old
    rewrite re-serialized a hardcoded field list)."""
    if not sweep_cache.bless_sidecar(jp, engine=engine, gamemaster=gamemaster):
        print(f"  WARN: unreadable sidecar, NOT blessed: {jp}")


def migrate_engine(cache_dir, from_engine, predicate_name, apply):
    affected = PREDICATES[predicate_name]
    to_engine = sweep_cache.engine_hash()
    cur_gm = sweep_cache.gamemaster_hash()
    if from_engine == to_engine:
        print(f"--from-engine {from_engine} equals the current engine; "
              "nothing to migrate.")
        return
    blessed = deleted = skipped_gm = skipped_other = 0
    for _fd, _meta, jp, e_stamp, gm_stamp, col in _iter_columns(cache_dir):
        # v7: the delta must be engine-only, so the column's gamemaster stamp
        # must already be current (per-column, not per-dir).
        if gm_stamp != cur_gm:
            skipped_gm += 1
            continue
        if e_stamp != from_engine:
            skipped_other += 1
            continue
        npz = jp.with_suffix('.npz')
        if affected(_meta, col):
            deleted += 1
            if apply:
                for p in (npz, jp):
                    try:
                        p.unlink()
                    except OSError:
                        pass
        else:
            blessed += 1
            if apply:
                _bless(jp, to_engine, gm_stamp)
    mode = 'APPLIED' if apply else 'DRY-RUN (use --apply to write)'
    print(f"ENGINE  predicate={predicate_name}  from={from_engine}  "
          f"to={to_engine}")
    print(f"  blessed (unaffected, served warm): {blessed}")
    print(f"  deleted (affected, will re-sim):   {deleted}")
    print(f"  skipped (other engine vintage):    {skipped_other}")
    print(f"  skipped (other gamemaster):        {skipped_gm}")
    print(f"  {mode}")


def _bless_slayer(jp, engine, gamemaster):
    """Update a slayer sidecar's stamps in place (the .pkl scores are
    provably valid, left untouched). Same read-modify-write primitive as
    _bless, so 'scenario' and any future field survive verbatim."""
    if not sweep_cache.bless_sidecar(jp, engine=engine, gamemaster=gamemaster):
        print(f"  WARN: unreadable sidecar, NOT blessed: {jp}")


def migrate_slayer_engine(slayer_dir, from_engine, predicate_name, apply):
    """Engine-migrate the v5 SLAYER cache (mirror of migrate_engine for sweep).

    Slayer entries are MIRRORS (focal species vs the same species + moveset),
    so the column-predicate's two sides are the SAME scenario: we evaluate
    ``affected(scenario, scenario)``. Only v5 sidecars exist (pre-v5 entries had
    no stored stamp/scenario and cold-rebake); a sidecar with no readable
    scenario is treated as AFFECTED by the predicate's own fail-safe."""
    affected = PREDICATES[predicate_name]
    # The SLAYER stamp, not sweep's: it additionally hashes
    # scripts/deep_dive_slayer.py (2026-09-22). Using sweep_cache.engine_hash()
    # here would bless slayer sidecars with a stamp the slayer loader then
    # rejects -- every blessed column a guaranteed miss.
    to_engine = slayer_cache.slayer_engine_hash()
    cur_gm = sweep_cache.gamemaster_hash()
    slayer_dir = Path(slayer_dir)
    if from_engine == to_engine:
        print(f"--from-engine {from_engine} equals the current engine; "
              "nothing to migrate.")
        return
    blessed = deleted = skipped_gm = skipped_other = 0
    if slayer_dir.exists():
        for jp in sorted(slayer_dir.glob('*.json')):
            e_stamp, gm_stamp, scen = slayer_cache.read_stamp(jp)
            if gm_stamp != cur_gm:
                skipped_gm += 1
                continue
            if e_stamp != from_engine:
                skipped_other += 1
                continue
            pkl = jp.with_suffix('.pkl')
            if affected(scen, scen):   # mirror: both sides are this scenario
                deleted += 1
                if apply:
                    for p in (pkl, jp):
                        try:
                            p.unlink()
                        except OSError:
                            pass
            else:
                blessed += 1
                if apply:
                    _bless_slayer(jp, to_engine, gm_stamp)
    mode = 'APPLIED' if apply else 'DRY-RUN (use --apply to write)'
    print(f"SLAYER  predicate={predicate_name}  from={from_engine}  "
          f"to={to_engine}")
    print(f"  blessed (unaffected, served warm): {blessed}")
    print(f"  deleted (affected, will re-sim):   {deleted}")
    print(f"  skipped (other engine vintage):    {skipped_other}")
    print(f"  skipped (other gamemaster):        {skipped_gm}")
    print(f"  {mode}")


def _gamemaster_delta_or_exit(from_gamemaster, old_gm_file, label):
    """Shared front half of the two gamemaster migrations: the guards, the
    delta, and the header print. Returns (affected, to_gamemaster, cur_engine)
    or None when there is nothing to migrate. One copy on purpose: the slayer
    variant was missing entirely until 2026-09-15 (``--slayer`` was silently
    ignored in gamemaster mode), and a second copy of the guards is how the
    two would drift apart again."""
    to_gamemaster = sweep_cache.gamemaster_hash()
    cur_engine = sweep_cache.engine_hash()
    if from_gamemaster == to_gamemaster:
        print(f"--from-gamemaster {from_gamemaster} equals the current "
              "gamemaster; nothing to migrate.")
        return None
    old_gm = json.loads(Path(old_gm_file).read_text())
    from gopvpsim.data import load_gamemaster
    new_gm = load_gamemaster()
    # Guard: the supplied old blob must be the one named by --from-gamemaster.
    actual = _narrow_hash(old_gm)
    if actual != from_gamemaster:
        print(f"ERROR: --old-gamemaster-file narrows to {actual}, not "
              f"--from-gamemaster {from_gamemaster}. Refusing to migrate.")
        sys.exit(2)
    # Guard: the current gamemaster on disk must match what we're migrating TO.
    cur_actual = _narrow_hash(new_gm)
    if cur_actual != to_gamemaster:
        print(f"ERROR: current gamemaster narrows to {cur_actual} but "
              f"gamemaster_hash() reports {to_gamemaster}. Refusing.")
        sys.exit(2)

    affected, delta = build_gamemaster_delta(old_gm, new_gm)
    print(f"{label}  from={from_gamemaster}  to={to_gamemaster}")
    print(f"  delta: {len(delta['touched_species'])} species changed/removed, "
          f"{len(delta['touched_moves'])} moves changed/removed, "
          f"{len(delta['added_species'])} species added, "
          f"{len(delta['added_moves'])} moves added")
    if delta['touched_species']:
        print(f"  changed/removed species: {delta['touched_species'][:40]}")
    if delta['touched_moves']:
        print(f"  changed/removed moves:   {delta['touched_moves'][:40]}")
    return affected, to_gamemaster, cur_engine


def migrate_slayer_gamemaster(slayer_dir, from_gamemaster, old_gm_file, apply):
    """Gamemaster-migrate the v5 SLAYER cache (mirror of migrate_gamemaster).

    Slayer entries are mirrors, so the delta's ``affected(focal, col)`` is
    evaluated as ``affected(scenario, scenario)``; the scenario dict carries
    the same species / shadow / fast / charged fields the sweep sidecars do.
    A sidecar with no readable scenario cannot be proven unaffected and is
    deleted (re-sim), matching the sweep path's unresolvable rule."""
    res = _gamemaster_delta_or_exit(from_gamemaster, old_gm_file,
                                    'SLAYER GAMEMASTER')
    if res is None:
        return
    affected, to_gamemaster, _sweep_engine = res
    # _gamemaster_delta_or_exit returns the SWEEP engine hash (it is shared
    # with the sweep path). The slayer sidecars carry the slayer stamp, which
    # also hashes scripts/deep_dive_slayer.py (2026-09-22), so the
    # "is this column on the current engine?" test has to use that one.
    cur_engine = slayer_cache.slayer_engine_hash()
    slayer_dir = Path(slayer_dir)
    blessed = deleted = skipped_engine = skipped_other = 0
    if slayer_dir.exists():
        for jp in sorted(slayer_dir.glob('*.json')):
            e_stamp, gm_stamp, scen = slayer_cache.read_stamp(jp)
            if e_stamp != cur_engine:
                skipped_engine += 1
                continue
            if gm_stamp != from_gamemaster:
                skipped_other += 1
                continue
            pkl = jp.with_suffix('.pkl')
            if scen is None or affected(scen, scen):
                deleted += 1
                if apply:
                    for p in (pkl, jp):
                        try:
                            p.unlink()
                        except OSError:
                            pass
            else:
                blessed += 1
                if apply:
                    _bless_slayer(jp, e_stamp, to_gamemaster)
    mode = 'APPLIED' if apply else 'DRY-RUN (use --apply to write)'
    print(f"  blessed (unaffected, served warm): {blessed}")
    print(f"  deleted (affected, will re-sim):   {deleted}")
    print(f"  skipped (other engine vintage):    {skipped_engine}")
    print(f"  skipped (other gamemaster vintage):{skipped_other}")
    print(f"  {mode}")


def migrate_gamemaster(cache_dir, from_gamemaster, old_gm_file, apply):
    res = _gamemaster_delta_or_exit(from_gamemaster, old_gm_file, 'GAMEMASTER')
    if res is None:
        return
    affected, to_gamemaster, cur_engine = res

    blessed = deleted = skipped_engine = skipped_other = unresolved = 0
    for _fd, meta, jp, e_stamp, gm_stamp, col in _iter_columns(cache_dir):
        if e_stamp != cur_engine:
            skipped_engine += 1
            continue
        if gm_stamp != from_gamemaster:
            skipped_other += 1
            continue
        npz = jp.with_suffix('.npz')
        if affected(meta, col):
            deleted += 1
            if apply:
                for p in (npz, jp):
                    try:
                        p.unlink()
                    except OSError:
                        pass
        else:
            blessed += 1
            if apply:
                _bless(jp, e_stamp, to_gamemaster)
    mode = 'APPLIED' if apply else 'DRY-RUN (use --apply to write)'
    print(f"  blessed (unaffected, served warm): {blessed}")
    print(f"  deleted (affected, will re-sim):   {deleted}")
    print(f"  skipped (other engine vintage):    {skipped_engine}")
    print(f"  skipped (other gamemaster vintage):{skipped_other}")
    print(f"  {mode}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--list-stamps', action='store_true',
                    help='report the distinct engine/gamemaster stamps and exit')
    ap.add_argument('--from-engine',
                    help='engine-mode: migrate columns stamped with this '
                         'engine hash (the pre-fix hash; see --list-stamps)')
    ap.add_argument('--predicate', default='shadow_xor',
                    choices=sorted(PREDICATES),
                    help='engine-mode: which proven invalidation predicate to '
                         'apply (default: %(default)s)')
    ap.add_argument('--from-gamemaster',
                    help='gamemaster-mode: migrate columns stamped with this '
                         'gamemaster hash (see --list-stamps)')
    ap.add_argument('--old-gamemaster-file',
                    help='gamemaster-mode: path to the OLD gamemaster.json '
                         '(supplies the delta; must narrow to --from-gamemaster)')
    ap.add_argument('--apply', action='store_true',
                    help='actually write changes (default: dry-run)')
    ap.add_argument('--slayer', action='store_true',
                    help='migrate the SLAYER cache (v5 sidecars) instead of '
                         'the sweep cache; works in engine mode (same '
                         'predicate) and gamemaster mode (same delta)')
    ap.add_argument('--cache-dir', default=None,
                    help='override the sweep cache dir (for tests)')
    ap.add_argument('--slayer-dir', default=None,
                    help='override the slayer cache dir (for tests)')
    a = ap.parse_args()
    cache_dir = a.cache_dir or sweep_cache.CACHE_DIR

    if a.list_stamps:
        list_stamps(cache_dir, a.slayer_dir)
        return
    if a.from_gamemaster:
        if not a.old_gamemaster_file:
            ap.error('--from-gamemaster requires --old-gamemaster-file')
        if a.slayer:
            slayer_dir = a.slayer_dir or slayer_cache.CACHE_DIR
            migrate_slayer_gamemaster(slayer_dir, a.from_gamemaster,
                                      a.old_gamemaster_file, a.apply)
        else:
            migrate_gamemaster(cache_dir, a.from_gamemaster,
                               a.old_gamemaster_file, a.apply)
        return
    if not a.from_engine:
        ap.error('one of --list-stamps / --from-engine / --from-gamemaster '
                 'is required')
    if a.slayer:
        slayer_dir = a.slayer_dir or slayer_cache.CACHE_DIR
        migrate_slayer_engine(slayer_dir, a.from_engine, a.predicate, a.apply)
    else:
        migrate_engine(cache_dir, a.from_engine, a.predicate, a.apply)


if __name__ == '__main__':
    main()
