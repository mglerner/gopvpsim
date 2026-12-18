"""Phase-1 moveset screen and the parallel Phase-2 IV sweep.

Moved verbatim out of ``scripts/deep_dive.py`` by the DRY review 2026-08-05
entry 12 split (TODO.md "Split scripts/deep_dive.py", target 5).
``deep_dive.py`` keeps a re-export shim for every name defined here, so
existing importers keep working unchanged.

LOAD-BEARING (review section G, invariant 22): ``_sweep_worker`` and
``_sweep_worker_init`` are handed to ``multiprocessing.Pool``, which pickles
them BY QUALIFIED NAME -- now ``deep_dive_lib.sweep._sweep_worker``. A
spawn-mode child therefore imports this module directly (it inherits the
parent's ``sys.path``, which carries ``scripts/``); it must stay importable
without ``deep_dive`` itself. ``tests/test_deep_dive_lib_workers.py`` pins
that with a real Pool round-trip.
"""
import math
import os
import sys
import time

from dataclasses import dataclass
from typing import NamedTuple

from gopvpsim.pokemon import (
    Pokemon, get_pokemon_entry, get_species, iv_rank, CPM, best_level,
    LEAGUE_CAPS, LEAGUE_MAX_LEVEL, cp as calc_cp,
)
from gopvpsim.moves import get_moves
from gopvpsim.moves import parse_types
from gopvpsim.battle import (BattlePokemon, simulate, pvpoke_dp,
                             pogodives_dp, ENERGY_CAP)
from gopvpsim.formchange import attach_form_change

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import deep_dive_analysis as analysis
import deep_dive_rendering as rendering
from deep_dive_logging import get_logger, worker_log_setup
from deep_dive_lib.opponents import (
    parse_opponent_spec, resolve_opp_ivs, variant_ivs,
)

logger = get_logger()

_pretty_name = analysis.pretty_name
parse_mode = rendering.parse_mode
parse_energy = rendering.parse_energy
parse_policy = rendering.parse_policy


def make_battle_pokemon(species, fast_id, charged_ids, league, shields,
                        atk_iv, def_iv, sta_iv, shadow=False, max_level=None):
    """Build a BattlePokemon from species + IVs + move IDs.

    Routes through BattlePokemon.from_pokemon so form-change state
    (Aegislash, Morpeko, Mimikyu) is wired up like the oracle tests
    and the scripts/battle.py CLI.

    ``max_level`` overrides the league max power-up level (best-buddy / L51);
    ``None`` = league default.
    """
    pokemon = Pokemon.at_best_level(species, atk_iv, def_iv, sta_iv,
                                    league=league, shadow=shadow,
                                    max_level=max_level)
    fast_moves, charged_moves = get_moves()
    fm = dict(fast_moves[fast_id])
    cms = [dict(charged_moves[cid]) for cid in charged_ids]
    return BattlePokemon.from_pokemon(
        pokemon, fm, cms, shields=shields,
        league_cp=LEAGUE_CAPS[league],
    )


def sim_score(focal_species, fast_id, charged_ids, league, shields_focal,
              shields_opp, atk_iv, def_iv, sta_iv, shadow,
              opp_species, opp_fast, opp_charged, opp_shadow=False,
              opp_iv_mode='pvpoke', threshold_registry=None, mechanics='new',
              policy_tier='pvpoke'):
    """Run one sim and return the focal mon's PvPoke score (0-1000).
    ``policy_tier`` ('pvpoke' or 'pogodives') is the policy on both seats
    (``tier_policies``)."""
    bp0 = make_battle_pokemon(focal_species, fast_id, charged_ids, league,
                              shields_focal, atk_iv, def_iv, sta_iv, shadow)

    opp_name, variant, parsed_shadow = parse_opponent_spec(opp_species)
    opp_is_shadow = opp_shadow or parsed_shadow
    variant_iv = variant_ivs(opp_name, variant, league, threshold_registry)
    if variant_iv is not None:
        oa, od, os_ = variant_iv
    else:
        oa, od, os_ = resolve_opp_ivs(opp_name, league, opp_is_shadow, opp_iv_mode)
    bp1 = make_battle_pokemon(opp_name, opp_fast, opp_charged, league,
                              shields_opp, oa, od, os_, shadow=opp_is_shadow)

    pol0, pol1 = tier_policies(policy_tier, True)
    result = simulate(bp0, bp1,
                      charged_policy_0=pol0,
                      charged_policy_1=pol1,
                      mechanics=mechanics)
    return result.pvpoke_score(0)


def moveset_label(fast_id, charged_ids):
    """Short human-readable moveset label with pretty names."""
    fast = _pretty_name(fast_id)
    charged = ', '.join(_pretty_name(c) for c in charged_ids)
    return f"{fast} / {charged}"


def moveset_label_raw(fast_id, charged_ids):
    """Raw moveset label for internal parsing (e.g. _build_move_tuples)."""
    return f"{fast_id} / {', '.join(charged_ids)}"


# ---------------------------------------------------------------------------
# Phase 1: Quick screen
# ---------------------------------------------------------------------------

# Avg-score gap (out of 1000) within which the top moveset and the reference
# (meta) moveset are treated as a near-tie, so the reference is preferred for
# the landing page. ~1.5-2.5% of a typical pool avg -- small enough that a
# clearly-better moveset still keeps the landing.
_REF_TIE_MARGIN = 10.0


def screen_movesets(species, movesets, league, shadow, opponents, opp_movesets,
                    shield_scenarios, top_n, opp_iv_mode='pvpoke',
                    threshold_registry=None, mechanics='new',
                    reference_moveset=None, policy_tier='pvpoke'):
    """
    Quick screen: sim rank-1 IVs for each moveset against opponents.
    Return the top N movesets by average score. ``policy_tier`` is the
    tier the screen plays (``sim_score``): the dive's analysis tier.

    ``reference_moveset`` is the (fast_id, charged_ids) of the PvPoke meta
    moveset, if known. When it screens within ``_REF_TIE_MARGIN`` of the
    top-scoring moveset (a near-tie), it is promoted to the front so the
    landing page defaults to the meta pick rather than an off-meta move
    that only edged ahead by sim noise + the alphabetical sort tie-break.
    (Mimikyu GL 2026-06-26: Thunder vs Play Rough screen within ~0.3 pts;
    Thunder won the landing purely on 'THUNDER' > 'PLAY_ROUGH'.)
    """
    if top_n == 0 or len(movesets) <= 1:
        # top_n==0 is the explicit "keep my order, don't screen" opt-out;
        # a single moveset has nothing to order.
        logger.info(f"  {len(movesets)} moveset(s) - skipping screen phase.")
        return movesets

    # When len(movesets) <= top_n there's nothing to *prune*, but we still
    # run the screen to ORDER the movesets by score: the landing page is
    # moveset[0], and it must be the best-scoring moveset, not whatever
    # order the pool/enumeration produced. (Shadow Sableye 2026-06-25:
    # 4 FP-pairs == top_movesets=4, so the old early-return shipped
    # Dazzling Gleam as the landing page even though Drain Punch both
    # scores higher and is the reference moveset.) scored[:top_n] keeps
    # all of them when len <= top_n.
    logger.info(f"  Phase 1: Screening {len(movesets)} movesets (rank-1 IVs, "
                f"{len(opponents)} opponents, {len(shield_scenarios)} scenario(s))...")
    t0 = time.time()

    # Use rank-1 IVs for screening
    ranked = iv_rank(species, league=league, shadow=shadow)
    r1 = ranked[0]
    a_iv, d_iv, s_iv = r1['atk_iv'], r1['def_iv'], r1['sta_iv']

    scored = []
    for fast_id, charged_ids in movesets:
        total = 0.0
        count = 0
        for opp_name, (opp_fast, opp_charged) in zip(opponents, opp_movesets):
            for s_focal, s_opp in shield_scenarios:
                score = sim_score(species, fast_id, charged_ids, league,
                                  s_focal, s_opp, a_iv, d_iv, s_iv, shadow,
                                  opp_name, opp_fast, opp_charged,
                                  opp_iv_mode=opp_iv_mode,
                                  threshold_registry=threshold_registry,
                                  mechanics=mechanics,
                                  policy_tier=policy_tier)
                total += score
                count += 1
        avg = total / count if count else 0
        scored.append((avg, fast_id, charged_ids))

    scored.sort(reverse=True)

    # Near-tie -> prefer the reference (meta) moveset for the landing slot.
    # The sort tie-breaks alphabetically by move id, which can hand the
    # landing to an off-meta move that screened within sim noise of the
    # reference. If the reference is within _REF_TIE_MARGIN of the top, move
    # it to the front so the default page is the meta pick. Keep the moveset
    # it displaced as a survivor too (even if top_n would prune it) so it
    # stays a selectable page in the dropdown.
    _keep = top_n
    if reference_moveset is not None and scored:
        _ref_key = (reference_moveset[0], tuple(sorted(reference_moveset[1])))
        _ref_pos = next(
            (i for i, (_, f, c) in enumerate(scored)
             if (f, tuple(sorted(c))) == _ref_key), None)
        if _ref_pos is not None and _ref_pos != 0:
            if scored[0][0] - scored[_ref_pos][0] <= _REF_TIE_MARGIN:
                logger.info(
                    f"  Near-tie: promoting reference moveset "
                    f"{moveset_label(scored[_ref_pos][1], scored[_ref_pos][2])} "
                    f"(avg={scored[_ref_pos][0]:.1f}) to the landing over "
                    f"{moveset_label(scored[0][1], scored[0][2])} "
                    f"(avg={scored[0][0]:.1f}); within {_REF_TIE_MARGIN} pts.")
                scored.insert(0, scored.pop(_ref_pos))
                # Keep the displaced movesets too. If the reference came from
                # OUTSIDE the original top_n, promoting it would otherwise push
                # the original #(top_n) out of the kept window -- so keep
                # top_n + 1 (all original top_n plus the reference). If it was
                # already within top_n, the set is unchanged (just reordered).
                _keep = top_n + 1 if _ref_pos >= top_n else max(top_n, 2)

    elapsed = time.time() - t0
    logger.info(f"  Screened in {elapsed:.1f}s. Top movesets:")
    for i, (avg, fast_id, charged_ids) in enumerate(scored[:_keep]):
        logger.info(f"    {i+1:3d}. {moveset_label(fast_id, charged_ids):<45s} avg={avg:.0f}")
    if len(scored) > _keep:
        logger.info(f"    ... ({len(scored) - _keep} more pruned)")

    return [(fast_id, charged_ids) for _, fast_id, charged_ids in scored[:_keep]]


def union_movesets(own, partner):
    """Own screened movesets, then the partner form's that own lacks.

    Movesets compare as (fast, sorted charged). Own order is preserved so the
    landing page (index 0) is unchanged; partner-only entries are appended in
    the partner's screened order. Used by deep_dive.py --union-with-form so a
    shadow/plain pair renders the same moveset set from both pages
    (dive_registry "MOVESET RULES", rule 3).
    """
    def key(ms):
        return (ms[0], tuple(sorted(ms[1])))
    seen = {key(ms) for ms in own}
    out = list(own)
    for ms in partner:
        if key(ms) not in seen:
            seen.add(key(ms))
            out.append(ms)
    return out


# ---------------------------------------------------------------------------
# Phase 2: Full IV sweep (parallelized, deduped by stat profile)
# ---------------------------------------------------------------------------

# Worker state for multiprocessing (set via initializer, avoids pickling per call)
_worker_state = {}


def compute_iv_metadata(species, league, shadow=False, iv_floor=None,
                        focal_max_level=None):
    """
    Compute metadata for all valid IV spreads of a species/league.

    Returns list of dicts (one per valid IV) with keys:
        atk_iv, def_iv, sta_iv, level, cp, atk, def_, hp, stat_product
    The list is in canonical iteration order (a=0..15, d=0..15, s=0..15),
    skipping IVs that exceed CP cap at level 1.

    When ``iv_floor`` is a tuple ``(atk_floor, def_floor, sta_floor)``,
    any IV with ``atk<atk_floor``, ``def<def_floor``, or
    ``sta<sta_floor`` is pruned at enumeration time. This is used by
    ``deep_dive.py --species-iv-floor ATK,DEF,STA`` to trim the focal
    species' IV space for tight-league dives (e.g. UL at 13/13/13
    collapses 4096 candidates to 27).

    ``focal_max_level`` overrides the league max power-up level for this
    (focal) species only — used by the best-buddy/L51 toggle to build the
    focal one level higher WITHOUT touching opponents (who keep reading the
    global ``LEAGUE_MAX_LEVEL``). ``None`` = the league default (today's
    behavior, byte-identical).
    """
    from gopvpsim.pokemon import SHADOW_ATK_BONUS, SHADOW_DEF_MULT
    base = get_species(species)
    base_atk, base_def, base_sta = base['atk'], base['def'], base['hp']
    max_cp = LEAGUE_CAPS[league]
    if focal_max_level is None:
        focal_max_level = LEAGUE_MAX_LEVEL.get(league, 51.0)

    a_floor = d_floor = s_floor = 0
    if iv_floor is not None:
        a_floor, d_floor, s_floor = iv_floor

    # Aegislash (Blade) powers up in whole levels only; mirror the
    # rounding from Pokemon.at_best_level / iv_rank. See
    # DEVELOPER_NOTES "Form change gotchas" + S1 commit 1b6c075.
    _blade_round_down = (species == 'Aegislash (Blade)')

    iv_meta = []
    for a in range(a_floor, 16):
        for d in range(d_floor, 16):
            for s in range(s_floor, 16):
                lv = best_level(base_atk, base_def, base_sta, a, d, s,
                                max_cp=max_cp,
                                max_level=focal_max_level)
                if lv is None:
                    continue
                if _blade_round_down and lv % 1.0 != 0:
                    lv -= 0.5
                cpm = CPM[lv]
                atk_stat = (base_atk + a) * cpm
                def_stat = (base_def + d) * cpm
                if shadow:
                    atk_stat *= SHADOW_ATK_BONUS
                    def_stat *= SHADOW_DEF_MULT
                hp_stat = math.floor((base_sta + s) * cpm)
                mon_cp = calc_cp(base_atk, base_def, base_sta, a, d, s, lv)
                iv_meta.append({
                    'atk_iv': a, 'def_iv': d, 'sta_iv': s,
                    'level': lv, 'cp': mon_cp,
                    'atk': atk_stat, 'def_': def_stat, 'hp': hp_stat,
                    'stat_product': atk_stat * def_stat * hp_stat,
                })
    return iv_meta


def _stat_profile_key(meta, per_iv=False):
    """Profile key for sweep dedup. With per_iv, the key also carries
    (IVs, level) so every IV spread sims separately — required for
    form-change species, where the alt form's stats depend on the raw
    IVs and level (Blade-side whole-level rounding), not just the
    default form's effective stats."""
    key = (round(meta['atk'], 4), round(meta['def_'], 4), int(meta['hp']))
    if per_iv:
        key += (meta['atk_iv'], meta['def_iv'], meta['sta_iv'], meta['level'])
    return key


def group_ivs_by_stat_profile(iv_meta_list, per_iv=False):
    """
    Group IVs by effective (atk, def, hp) so we sim each profile once.
    With per_iv=True (form-change focal species), group per IV spread
    instead — measured cost 1.1-1.35x more sims (see _stat_profile_key).

    Returns:
        profile_to_indices: dict of profile_key -> [iv_idx, ...]
        profile_data: dict of profile_key ->
                      (atk, def, hp, atk_iv, def_iv, sta_iv, level)
                      (high-precision stats of the representative IV,
                      plus the IVs/level the worker needs to build
                      form-change state)
    """
    profile_to_indices = {}
    profile_data = {}
    for idx, meta in enumerate(iv_meta_list):
        key = _stat_profile_key(meta, per_iv)
        profile_to_indices.setdefault(key, []).append(idx)
        if key not in profile_data:
            profile_data[key] = (meta['atk'], meta['def_'], meta['hp'],
                                 meta['atk_iv'], meta['def_iv'],
                                 meta['sta_iv'], meta['level'])
    return profile_to_indices, profile_data


# ---------------------------------------------------------------------------
# Shared battle-pair construction (D10)
# ---------------------------------------------------------------------------

class BattleSide(NamedTuple):
    """One side's ingredients for ``build_battle_pair``.

    Exactly what a worker carries per (focal profile, opponent) cell: the
    effective stats it sims at, plus the raw IVs / level / gamemaster entry
    that ``attach_form_change`` needs to build the alt-form state.
    """
    species: str
    types: tuple
    atk: float
    def_: float
    hp: int
    shadow: bool
    # ``raw_atk`` is not carried here: it is re-derived in _build_side from
    # the IVs, level and gamemaster entry this tuple already holds, with the
    # same expression pokemon.Pokemon.raw_atk uses, so the two agree bit for
    # bit and no producer of a BattleSide has to learn a new field.
    fm_template: dict
    cms_template: list
    mon: dict               # gamemaster entry (form-change ingredients)
    ivs: tuple              # (atk_iv, def_iv, sta_iv)
    level: float
    initial_energy: int = 0


def _build_side(side, league_cp):
    # Pre-shadow attack, for CMP. Recovering it from side.atk by dividing
    # out SHADOW_ATK_BONUS is one ULP low for some spreads and loses the
    # shadow side an exact CMP tie (battle.BattlePokemon.cmp_atk), so it is
    # computed from the same ingredients the effective stat was.
    raw_atk = (side.mon['baseStats']['atk'] + side.ivs[0]) * CPM[side.level]
    bp = BattlePokemon(
        species=side.species, types=side.types,
        atk=side.atk, def_=side.def_, max_hp=side.hp,
        raw_atk=raw_atk,
        shadow=side.shadow,
        # Move dicts are PRIVATE per BattlePokemon (review section G,
        # invariant 1) -- copy the templates, never share them.
        fast_move=dict(side.fm_template),
        charged_moves=[dict(cm) for cm in side.cms_template],
    )
    # Energy-lead axis: reset_for_battle re-applies initial_energy before
    # every scenario, so setting it once here covers the caller's whole
    # shield-scenario loop.
    bp.initial_energy = side.initial_energy
    # Form-change state must be attached AFTER the move dicts are in place
    # (the FormData references bp's own dicts); no-op for species without a
    # formChange entry.
    attach_form_change(bp, side.mon, *side.ivs, side.level,
                       league_cp, side.shadow)
    return bp


def build_battle_pair(focal, opp, league_cp):
    """Build the (focal, opponent) BattlePokemon pair for one sim cell.

    ONE construction path for both process pools: ``_sweep_worker`` (focal
    vs a meta opponent) and ``deep_dive_slayer.slayer_iter_worker`` (focal
    vs a mirror of itself), plus ``scripts/profile_slayer.py``'s benchmark.
    They iterate DIFFERENT grids and stay separate workers on purpose (June
    review D10 / the 2026-08-05 DRY review's do-not-merge list); only this
    ~20-line core is shared, so a change to how a dive mon is built (shadow
    flags, form-change wiring, energy lead) can no longer land on one worker
    and miss the other.

    The pair is built ONCE per (profile, opponent) and the caller
    ``reset_for_battle()``s it between shield scenarios, which keeps the
    damage/DP caches warm across the scenario axis.
    """
    return _build_side(focal, league_cp), _build_side(opp, league_cp)


# Order MUST match the metric tuple the worker appends (won, hp, max_hp,
# shields). These are the extra per-cell fields the ML guide path needs
# beyond score/energy; they become cache planes of the same names.
_METRIC_NAMES = ('won', 'hp', 'max_hp', 'shields')


def _sweep_worker_init(species, focal_types, fm_template, cms_template,
                       opp_cache, shield_scenarios, focal_bait=True,
                       log_path=None, verbose=False,
                       focal_mon=None, league_cp=1500, focal_shadow=False,
                       focal_energy=0, mechanics='new',
                       capture_metrics=False, policy_tier='pvpoke'):
    """Initialize shared state in each sweep worker process."""
    # Spawn-mode workers (default on macOS) do not inherit the parent
    # logger's handlers; re-attach a FileHandler so any worker-side
    # log record lands in the same per-run file.
    worker_log_setup(log_path, verbose=verbose)
    _worker_state['species'] = species
    _worker_state['focal_types'] = focal_types
    _worker_state['fm_template'] = fm_template
    _worker_state['cms_template'] = cms_template
    _worker_state['opp_cache'] = opp_cache
    _worker_state['shield_scenarios'] = shield_scenarios
    _worker_state['focal_bait'] = focal_bait
    _worker_state['focal_mon'] = focal_mon
    _worker_state['league_cp'] = league_cp
    _worker_state['focal_shadow'] = focal_shadow
    _worker_state['focal_energy'] = focal_energy
    _worker_state['mechanics'] = mechanics
    _worker_state['capture_metrics'] = capture_metrics
    (_worker_state['focal_policy'],
     _worker_state['opp_policy']) = tier_policies(policy_tier, focal_bait)


def tier_policies(tier, focal_bait=True):
    """``(focal charged policy, opponent charged policy)`` for a sweep of
    policy ``tier`` ('pvpoke' or 'pogodives'): the tier's policy on BOTH
    seats, so no sim mixes tiers. The bait axis is the focal's only; the
    opponent always baits. The charged policy alone suffices for the
    strategy tier: simulate() marks each side from its policy's marker,
    and the default shield policy reads the flag via _cram_tank_mult."""
    base = pogodives_dp if tier == 'pogodives' else pvpoke_dp
    if focal_bait:
        return base, base
    import functools
    return functools.partial(base, bait_shields=False), base


# ---------------------------------------------------------------------------
# One worker pool for the whole dive
# ---------------------------------------------------------------------------
#
# A dive runs many pool phases (Phase-2 sweeps, per-mode re-sweeps, the
# mirror-population sweeps, every slayer round). Under the spawn and
# forkserver start methods each fresh Pool re-imports numpy, numba and the
# dive modules and reloads the cached kernels in every worker, which costs a
# fraction of a second per phase. ``pool_imap_unordered`` keeps one pool
# alive instead and ships each phase's worker state with its tasks as a
# pickled blob under a fresh key; a worker runs the phase's initializer the
# first time it sees the key, so every task runs against exactly the state a
# fresh pool's initializer would have installed. Under the fork start method
# a fresh pool inherits the parent's state as of the phase, which a long-lived
# pool would not, so that path keeps a fresh pool per phase.

_shared_pool = None     # (processes, multiprocessing.pool.Pool) or None
_state_seq = 0          # parent side: key of the latest phase's state
_installed_keys = {}    # worker side: initializer -> key of the state it holds
_background = None      # parent side: the active _BackgroundSweeps, if any


def _run_with_state(task):
    """Worker side of ``pool_imap_unordered``: install the phase's state on
    first sight of its key, then run the phase's worker on one item.

    Each initializer owns its own module state (the sweep's
    ``_worker_state``, the slayer's ``_slayer_state``), so the installed key
    is kept per initializer: tasks of a slayer round and of a sweep can
    alternate on one worker without reinstalling either state."""
    key, initializer, blob, func, item = task
    if _installed_keys.get(initializer) != key:
        import pickle
        initializer(*pickle.loads(blob))
        _installed_keys[initializer] = key
    return func(item)


def _discard_shared_pool():
    global _shared_pool
    if _shared_pool is not None:
        _shared_pool[1].terminate()
        _shared_pool = None


def pool_imap_unordered(processes, initializer, initargs, func, items):
    """``Pool(processes, initializer, initargs).imap_unordered(func, items)``,
    on the dive's long-lived pool when the start method allows it.

    The pool is replaced when ``processes`` differs from its size, so a
    caller's worker count (``--reserve-cpus``) is honored exactly. Results
    come back unordered, as from a fresh pool's ``imap_unordered``.
    """
    import multiprocessing
    global _shared_pool, _state_seq
    if _background is not None:
        # Sweeps are running beside this phase on the pool: run its items
        # ahead of theirs on the same stream (see background_sweeps).
        yield from _background.run_priority(initializer, initargs, func,
                                            items)
        return
    if multiprocessing.get_start_method() == 'fork':
        with multiprocessing.Pool(processes=processes,
                                  initializer=initializer,
                                  initargs=initargs) as pool:
            yield from pool.imap_unordered(func, items)
        return
    import pickle
    _ensure_shared_pool(processes)
    _state_seq += 1
    blob = pickle.dumps(initargs, protocol=pickle.HIGHEST_PROTOCOL)
    tasks = [(_state_seq, initializer, blob, func, item) for item in items]
    try:
        yield from _shared_pool[1].imap_unordered(_run_with_state, tasks)
    except BaseException:
        # A worker error or an interrupt leaves tasks queued on the pool;
        # drop it, as leaving a fresh pool's ``with`` block would.
        _discard_shared_pool()
        raise


def _ensure_shared_pool(processes):
    import multiprocessing
    global _shared_pool
    if _shared_pool is not None and _shared_pool[0] != processes:
        _discard_shared_pool()
    if _shared_pool is None:
        _shared_pool = (processes, multiprocessing.Pool(processes=processes))
        # Shut it down before interpreter teardown, not in Pool.__del__.
        import atexit
        atexit.unregister(_discard_shared_pool)
        atexit.register(_discard_shared_pool)
    return _shared_pool[1]


def _run_tagged(task):
    """Worker side of ``_PhaseStream``: ``_run_with_state`` on the inner
    task, returned beside the phase's tag."""
    tag, inner = task
    return tag, _run_with_state(inner)


class _PhaseStream:
    """Several phases' tasks streamed through ONE ``imap_unordered`` on the
    dive's long-lived pool (spawn/forkserver only; see
    ``pool_imap_unordered``). ``submit`` queues a phase's items behind the
    ones already queued, each carrying that phase's state key exactly as
    ``pool_imap_unordered`` sends it; ``close`` ends the stream; iterating
    yields ``(tag, result)`` in completion order.

    The pool's task queue is FIFO, so a worker sees each phase's key once
    and in order: it installs a phase's state once, as under
    ``pool_imap_unordered``. ``_run_with_state`` reinstalls on any key
    change, so correctness does not rest on that ordering.
    """

    def __init__(self, processes):
        import queue
        self._q = queue.SimpleQueue()
        self._it = _ensure_shared_pool(processes).imap_unordered(
            _run_tagged, iter(self._q.get, None))

    def submit(self, tag, initializer, initargs, func, items):
        import pickle
        global _state_seq
        _state_seq += 1
        blob = pickle.dumps(initargs, protocol=pickle.HIGHEST_PROTOCOL)
        for item in items:
            self._q.put((tag, (_state_seq, initializer, blob, func, item)))

    def close(self):
        self._q.put(None)

    def __iter__(self):
        try:
            yield from self._it
        except BaseException:
            # As in pool_imap_unordered: drop a pool left with queued tasks.
            _discard_shared_pool()
            raise


def _sweep_worker(pair_chunk):
    """
    Sim a chunk of (focal stat profile, opponent index) pairs across the
    shield-scenario axis.

    pair_chunk: list of ((profile_key, atk, def, hp, atk_iv, def_iv,
                          sta_iv, level), opp_idx) tuples.
    Returns ({(profile_key, opp_idx): [score per scenario]}, n_sims).
    """
    return _sweep_chunk(pair_chunk, False)[0]


def _sweep_worker_joint(pair_chunk):
    """``_sweep_worker`` for a bait sweep and its no-bait twin at once (see
    ``_twin_ok``): the worker state is the bait sweep's; returns the pair
    ``(bait result, no-bait result)``, each shaped like ``_sweep_worker``'s.

    Each cell's pair is built once and its 9 bait scenarios simmed with
    battle._BAIT_PROBE on the focal side. A scenario whose probe stays
    False is, decision for decision, the battle the no-bait policy fights
    (the opponent baits in both and the focal's bait_shields reads are all
    in pvpoke_dp), so its score, energy and metrics are copied; the others
    are simmed again with the no-bait policy, from the same shared opening
    (the opening is every decision's early wait, before any bait read).
    Each result's sim count is the sims run for it: the no-bait one counts
    only its re-sims."""
    return _sweep_chunk(pair_chunk, True)


def _sweep_worker_quad(pair_chunk):
    """``_sweep_worker_joint`` for a pvpoke-tier bait/no-bait twin and its
    pogodives-tier twin at once (see ``_quad_pair``): the worker state is
    the pvpoke bait sweep's. Returns the four results (pvpoke bait, pvpoke
    no-bait, pogodives bait, pogodives no-bait), each shaped like
    ``_sweep_worker``'s, each sim count the sims run for that result (a
    cell copied from another result's battle is not counted).

    Each pvpoke bait scenario is simmed with both battle._BAIT_PROBE and
    battle._TIER_PROBE on both seats (watched tuple ``(bp0, bp1)``). A
    cell whose tier probe stays False is the pogodives-tier battle too, so
    its cells are copied; the others are simmed again with pogodives_dp on
    both seats (``tier_policies``; with the bait probe, which likewise
    decides whether the pogodives no-bait cell is that battle).
    The pogodives no-bait cell comes from the pvpoke no-bait battle when
    that one's tier probe stayed False (the pvpoke no-bait cell is the
    bait cell when its bait probe stayed False, with the same tier reads),
    else from the pogodives bait battle when its bait probe stayed False,
    else it is simmed."""
    return _sweep_chunk(pair_chunk, True, quad=True)


def _sweep_worker_quad_patch(pair_chunk):
    """``_sweep_worker_quad`` with its two pogodives-tier results sent as
    patches: each is ``('patch', b, cells, n_sims)``, ``b`` the index of
    the pvpoke result it is applied over (0 for the bait result, 1 for the
    no-bait one) and ``cells`` the ``((profile_key, opp_idx), scenario
    index, score, energy, metric)`` of every cell not copied from that
    result's battle; every other cell is that result's. The parent applies
    them in ``_sweep_merge_rows``, so only the cells the tier probe sent
    to a re-sim (or that came from another row) cross the pipe."""
    return _sweep_chunk(pair_chunk, True, quad=True, patch=True)


def _sweep_chunk(pair_chunk, joint, quad=False, patch=False):
    import gopvpsim.battle as _battle
    ws = _worker_state
    species = ws['species']
    focal_types = ws['focal_types']
    fm_template = ws['fm_template']
    cms_template = ws['cms_template']
    opp_cache = ws['opp_cache']
    shield_scenarios = ws['shield_scenarios']
    focal_policy = ws.get('focal_policy', pvpoke_dp)
    opp_policy = ws.get('opp_policy', pvpoke_dp)
    focal_mon = ws['focal_mon']
    league_cp = ws['league_cp']
    focal_shadow = ws['focal_shadow']
    focal_energy = ws.get('focal_energy', 0)
    mechanics = ws.get('mechanics', 'new')
    capture_metrics = ws.get('capture_metrics', False)
    if joint:
        import functools
        # The no-bait twin's own policy (_sweep_worker_init with
        # focal_bait=False): pvpoke_dp or pogodives_dp, bait off.
        nobait_policy = (functools.partial(focal_policy, bait_shields=False),
                         opp_policy)
        # With a debug/trace log on, re-sim every no-bait scenario.
        probe_on = not (_battle._policy_debug or _battle._dp_trace
                        or _battle._shield_trace)
    if quad:
        # The pogodives twins' policies (both seats); the state is the
        # pvpoke bait one's.
        tier_policy = tier_policies('pogodives', True)
        tier_nobait_policy = tier_policies('pogodives', False)
    policies = (focal_policy, opp_policy)

    def sim_cell(bp0, bp1, s_focal, s_opp, policy, opening):
        """One battle; ``policy`` is the (focal, opponent) charged-policy
        pair."""
        bp0.reset_for_battle(s_focal, opponent=bp1)
        bp1.reset_for_battle(s_opp, opponent=bp0)
        result = simulate(bp0, bp1,
                          charged_policy_0=policy[0],
                          charged_policy_1=policy[1],
                          mechanics=mechanics,
                          opening=opening)
        sc0 = result.pvpoke_score(0)
        # Focal's leftover energy (0..100) at battle end -- the post-match
        # state for the compare widget's "banks N charged moves" line.
        metric = None
        if capture_metrics:
            metric = (
                sc0 > result.pvpoke_score(1),       # won
                max(0, result.hp_remaining[0]),     # hp
                result.max_hp[0],                   # max_hp
                result.shields_remaining[0],        # shields
            )
        return sc0, result.energy_remaining[0], metric

    # Energy is always captured: it is a free read of result.energy_remaining
    # and is persisted alongside score so --compare-energy re-dives serve warm.
    # capture_metrics additionally records (won, hp, max_hp, shields) per sim —
    # the extra per-cell fields the ML guide path needs (won_set / score_set /
    # result_metrics), so they too come from one shared sweep instead of a
    # separate sim loop. All are deterministic outputs of the same battle, so
    # the signature dedup fans them out exactly like score/energy.
    outs = [({}, {}, {}) for _ in range(4 if quad else 2 if joint else 1)]
    # Real sims per output row: a row's cells copied from another row's
    # battle are not counted, its re-sims are.
    n_rows = [0] * len(outs)
    if patch:
        # The pogodives rows' cells not copied from their pvpoke row
        # (_sweep_worker_quad_patch).
        patches = ([], [])
        outs = outs[:2]
    for (profile_key, atk_stat, def_stat, hp_stat, a_iv, d_iv, s_iv, lv), oi in pair_chunk:
        opp = opp_cache[oi]
        # One BattlePokemon pair per (profile, opponent), reset between
        # scenarios — keeps the damage/DP caches warm across the
        # shield-scenario axis instead of rebuilding them per sim.
        bp0, bp1 = build_battle_pair(
            BattleSide(species, focal_types, atk_stat, def_stat, hp_stat,
                       focal_shadow, fm_template, cms_template,
                       focal_mon, (a_iv, d_iv, s_iv), lv, focal_energy),
            BattleSide(opp['species'], opp['types'], opp['atk'], opp['def_'],
                       opp['hp'], opp['shadow'], opp['fm'], opp['cms'],
                       opp['mon'], opp['ivs'], opp['level']),
            league_cp)
        # The first scenario records the shield-independent opening; the
        # others start from it (simulate's `opening`, identical results).
        opening = {}
        cells = []
        sensitive = []
        tier_flags = []
        for s_focal, s_opp in shield_scenarios:
            if quad:
                probe = [bp0, not probe_on, True]
                # Both seats: the pogodives twins run the strat on both.
                tprobe = [(bp0, bp1), not probe_on]
                _battle._BAIT_PROBE = probe if probe_on else None
                _battle._TIER_PROBE = tprobe if probe_on else None
                try:
                    cells.append(sim_cell(bp0, bp1, s_focal, s_opp,
                                          policies, opening))
                finally:
                    _battle._BAIT_PROBE = None
                    _battle._TIER_PROBE = None
                sensitive.append(probe[1])
                tier_flags.append(tprobe[1])
            elif joint:
                probe = [bp0, not probe_on, True]
                _battle._BAIT_PROBE = probe if probe_on else None
                try:
                    cells.append(sim_cell(bp0, bp1, s_focal, s_opp,
                                          policies, opening))
                finally:
                    _battle._BAIT_PROBE = None
                sensitive.append(probe[1])
            else:
                cells.append(sim_cell(bp0, bp1, s_focal, s_opp,
                                      policies, opening))
            n_rows[0] += 1
        rows = [cells]
        if quad:
            more, n_more = _quad_rows(bp0, bp1, shield_scenarios, cells,
                                      sensitive, tier_flags, sim_cell,
                                      nobait_policy, tier_policy,
                                      tier_nobait_policy, opening, probe_on)
            rows += more
            for k, n in enumerate(n_more, 1):
                n_rows[k] += n
            if patch:
                # A copied cell is the very tuple of the row it came from.
                for cells_out, row, base in ((patches[0], rows[2], rows[0]),
                                             (patches[1], rows[3], rows[1])):
                    for si, (c, cb) in enumerate(zip(row, base)):
                        if c is not cb:
                            cells_out.append(((profile_key, oi), si, *c))
                rows = rows[:2]
        elif joint:
            rows.append([
                sim_cell(bp0, bp1, s_focal, s_opp, nobait_policy, opening)
                if flagged else cell
                for (s_focal, s_opp), cell, flagged
                in zip(shield_scenarios, cells, sensitive)])
            n_rows[1] += sum(sensitive)
        for (results, energy_results, metrics_results), row in zip(outs, rows):
            results[(profile_key, oi)] = [c[0] for c in row]
            energy_results[(profile_key, oi)] = [c[1] for c in row]
            if capture_metrics:
                metrics_results[(profile_key, oi)] = [c[2] for c in row]
    if patch:
        return [(*o, n) for o, n in zip(outs, n_rows)] + [
            ('patch', b, cells, n_rows[b + 2])
            for b, cells in enumerate(patches)]
    return [(*o, n) for o, n in zip(outs, n_rows)]


def _quad_rows(bp0, bp1, shield_scenarios, cells, sensitive, tier_flags,
               sim_cell, nobait_policy, tier_policy, tier_nobait_policy,
               opening, probe_on):
    """The pvpoke no-bait, pogodives bait and pogodives no-bait rows of one
    pair for ``_sweep_worker_quad``, from its pvpoke bait ``cells`` and their
    bait (``sensitive``) and tier (``tier_flags``) probe flags; with the
    number of sims each row ran (its cells copied from another row's battle
    are not counted)."""
    import gopvpsim.battle as _battle
    n_sims = [0, 0, 0]
    nobait, nobait_tier = [], []
    for (s_focal, s_opp), cell, flagged, tflag in zip(
            shield_scenarios, cells, sensitive, tier_flags):
        if flagged:
            tprobe = [(bp0, bp1), not probe_on]
            _battle._TIER_PROBE = tprobe if probe_on else None
            try:
                cell = sim_cell(bp0, bp1, s_focal, s_opp, nobait_policy,
                                opening)
            finally:
                _battle._TIER_PROBE = None
            tflag = tprobe[1]
            n_sims[0] += 1
        nobait.append(cell)
        nobait_tier.append(tflag)
    tier, tier_sensitive = [], []
    for (s_focal, s_opp), cell, tflag in zip(shield_scenarios, cells,
                                             tier_flags):
        flagged = True
        if tflag:
            probe = [bp0, not probe_on, True]
            _battle._BAIT_PROBE = probe if probe_on else None
            try:
                cell = sim_cell(bp0, bp1, s_focal, s_opp, tier_policy,
                                opening)
            finally:
                _battle._BAIT_PROBE = None
            flagged = probe[1]
            n_sims[1] += 1
        tier.append(cell)
        tier_sensitive.append(flagged)
    tier_nobait = []
    for (s_focal, s_opp), cell_n, ntflag, tflag, cell_t, bflag in zip(
            shield_scenarios, nobait, nobait_tier, tier_flags, tier,
            tier_sensitive):
        if not ntflag:
            cell = cell_n
        elif tflag and not bflag:
            cell = cell_t
        else:
            cell = sim_cell(bp0, bp1, s_focal, s_opp, tier_nobait_policy,
                            opening)
            n_sims[2] += 1
        tier_nobait.append(cell)
    return [nobait, tier, tier_nobait], n_sims


def _twin_ok(pb, pn):
    """Whether prepared sweeps ``pb`` (bait) and ``pn`` (no-bait) may run as
    one ``_sweep_worker_joint`` task per chunk: the same chunks and the same
    worker state but for ``focal_bait``, the pvpoke or pogodives policy
    tier and the new mechanics (the probe covers pvpoke_dp's bait reads;
    pogodives_dp delegates to pvpoke_dp with the same bait_shields, and
    its Cramorant rules, read through the side's ``_pogodives`` flag, never
    read bait_shields)."""
    a, b = _init_fields(pb), _init_fields(pn)
    return (bool(pb.chunks) and a['focal_bait'] is True
            and b['focal_bait'] is False
            and a['policy_tier'] in ('pvpoke', 'pogodives')
            and a['mechanics'] == 'new'
            and _fields_but(a, 'focal_bait') == _fields_but(b, 'focal_bait')
            and pb.chunks == pn.chunks)


def _init_fields(p):
    """Prepared sweep ``p``'s worker state, ``_sweep_worker_init``'s
    arguments by name (``p.initargs`` is positional)."""
    import inspect
    bound = inspect.signature(_sweep_worker_init).bind(*p.initargs)
    bound.apply_defaults()
    return dict(bound.arguments)


def _fields_but(fields, name):
    return {k: v for k, v in fields.items() if k != name}


def _quad_pair(calls, i, ib, pb, jn, pn, taken):
    """Pair the joint pvpoke-tier sweeps ``ib`` (bait, prepared ``pb``) and
    ``jn`` (no-bait, ``pn``), the twin pair that call ``i`` formed, with
    their pogodives-tier twins, to run as one ``_sweep_worker_quad`` task
    per chunk. Returns ``(it, jt, pt, pu)``, the twins' indices and fresh
    preps, or None. ``taken(k)`` says whether call ``k`` is already
    prepared or run. Used by ``iv_sweep_batch`` and ``_BackgroundSweeps``.

    Only when both twins come later in ``calls`` than ``i`` and pair as
    bait/no-bait themselves (``_twin_candidate``), and their preps match:
    the same chunks and missing columns as the pvpoke sweeps they share
    with (so with the disk sweep cache on, both tiers missed the same
    columns; each prep still writes its own in ``_sweep_finish``), joint
    twins themselves (``_twin_ok``), and the same worker state but for the
    policy tier. Otherwise the twins are left to run as they would have:
    every cell simmed, the same values."""
    if _init_fields(pb)['policy_tier'] != 'pvpoke':
        return None
    it = _tier_candidate(calls, ib)
    jt = _tier_candidate(calls, jn)
    if (it is None or jt is None or min(it, jt) <= i
            or taken(it) or taken(jt)
            or _twin_candidate(calls, min(it, jt)) != max(it, jt)):
        return None
    # The tier twin differs from ``calls[ib]`` only by the policy axis
    # (``_tier_candidate``), so it reuses ``pb``'s policy-free steps.
    pt = _sweep_prepare(**calls[it], _base=pb.head['base'])
    pu = _sweep_prepare_twin(pt, calls[jt])
    fb, ft = _init_fields(pb), _init_fields(pt)
    if not (ft['policy_tier'] == 'pogodives'
            and _fields_but(ft, 'policy_tier') == _fields_but(fb,
                                                               'policy_tier')
            and pt.chunks == pb.chunks and _twin_ok(pt, pu)
            and list(pt.missing_ois) == list(pb.missing_ois)
            and list(pu.missing_ois) == list(pn.missing_ois)):
        return None
    return it, jt, pt, pu


def _n_tier_twins(calls):
    """The number of pogodives-tier bait/no-bait twin pairs in ``calls``:
    the most quads a batch of them can form."""
    return sum(parse_policy(kw.get('opp_iv_mode', 'pvpoke')) == 'pogodives'
               and _twin_candidate(calls, i) is not None
               for i, kw in enumerate(calls))


# Keywords two calls may differ in and still pair as twins or tier siblings:
# the opp-IV mode (compared axis by axis) and ``want_results``, which only
# says what the sweep's own ``_sweep_finish`` returns.
_PAIR_FREE_KEYS = ('opp_iv_mode', 'want_results')


def _tier_candidate(calls, i):
    """The index of the pogodives-tier call that differs from the
    pvpoke-tier ``calls[i]`` only by the policy axis of its opp-IV mode,
    or None."""
    kw = calls[i]
    mode = kw.get('opp_iv_mode', 'pvpoke')
    if parse_policy(mode) != 'pvpoke':
        return None
    rest = {k: v for k, v in kw.items() if k not in _PAIR_FREE_KEYS}
    for j, kj in enumerate(calls):
        mj = kj.get('opp_iv_mode', 'pvpoke')
        if (parse_policy(mj) == 'pogodives'
                and parse_mode(mj) == parse_mode(mode)
                and parse_energy(mj) == parse_energy(mode)
                and {k: v for k, v in kj.items()
                     if k not in _PAIR_FREE_KEYS} == rest):
            return j
    return None


def _twin_candidate(calls, i):
    """The index j > i of the call that differs from ``calls[i]`` only by
    the bait axis of its opp-IV mode, or None. A candidate only: the pair
    runs jointly when its prepared sweeps pass ``_twin_ok``."""
    kw = calls[i]
    mode = kw.get('opp_iv_mode', 'pvpoke')
    rest = {k: v for k, v in kw.items() if k not in _PAIR_FREE_KEYS}
    om, bm = parse_mode(mode)
    for j in range(i + 1, len(calls)):
        kj = calls[j]
        mj = kj.get('opp_iv_mode', 'pvpoke')
        omj, bmj = parse_mode(mj)
        if (omj == om and bmj != bm
                and parse_energy(mj) == parse_energy(mode)
                and parse_policy(mj) == parse_policy(mode)
                and {k: v for k, v in kj.items()
                     if k not in _PAIR_FREE_KEYS} == rest):
            return j
    return None


@dataclass
class SweepConfig:
    """The run-wide ``iv_sweep`` knobs, resolved once per dive (D9).

    Everything here is CONSTANT across a dive's sweeps -- only the focal
    moveset, the composite opp-IV mode, and the two opt-in axes
    (``capture_energy`` / ``focal_max_level``) vary between the calls
    ``deep_dive.main`` makes. Before this, the same eight lines were
    hand-typed at five call sites (Phase 2, the extra composite modes, the
    reference sweep, the base-form census, the best-buddy pass), so adding a
    knob meant editing five argument lists and any miss was silent (commit
    7803f90 is the worked example).

    Defaults MIRROR ``iv_sweep``'s own defaults, so an omitted field passes
    through unchanged.
    """
    iv_floor: tuple = None
    log_path: str = None
    verbose: bool = False
    threshold_registry: object = None
    reserve_cpus: int = 0
    signature_dedup: bool = True
    use_sweep_cache: bool = False
    mechanics: str = 'new'

    @classmethod
    def from_args(cls, args, log_path=None, threshold_registry=None):
        """Build from the deep_dive CLI namespace. The two negated flags
        (``--no-signature-dedup`` / ``--no-sweep-cache``) are inverted HERE,
        once, instead of at every call site."""
        return cls(
            iv_floor=args.iv_floor,
            log_path=log_path,
            verbose=args.verbose,
            threshold_registry=threshold_registry,
            reserve_cpus=args.reserve_cpus,
            signature_dedup=not args.no_signature_dedup,
            use_sweep_cache=not args.no_sweep_cache,
            mechanics=args.mechanics,
        )

    def as_kwargs(self):
        """Pass-through kwargs for ``iv_sweep``: ``iv_sweep(..., **cfg.as_kwargs())``.

        NOT ``dataclasses.asdict`` -- that deep-copies, and
        ``threshold_registry`` must reach the sweep as the SAME object.
        """
        return dict(self.__dict__)


def iv_sweep(species, fast_id, charged_ids, league, shadow,
             opponents, opp_movesets, shield_scenarios, opp_iv_mode='pvpoke',
             iv_floor=None, log_path=None, verbose=False,
             threshold_registry=None, reserve_cpus=0, signature_dedup=True,
             use_sweep_cache=False, mechanics='new',
             focal_max_level=None, opp_max_level=None, capture_energy=False,
             capture_metrics=False, opp_ivs=None, column_memo=None,
             iv_subset=None, base_max_level=None, want_results=True):
    """
    Sim all 4096 IV spreads for one moveset against all opponents.
    Parallelized across focal stat profiles (deduped by atk/def/hp) using
    multiprocessing - IVs with identical effective stats produce identical
    battles, so we sim each profile once and copy the result to all
    matching IVs (~1.7x speedup).

    With ``signature_dedup`` (default), profiles are further grouped
    per-opponent by damage signature (see deep_dive_signature.py):
    profiles whose damage tables, CMP sign, and HP all match vs a given
    opponent fight bit-identical battles, so one representative sim per
    (signature, opponent) covers the whole group. Provably exact;
    ``--no-signature-dedup`` / signature_dedup=False restores the
    per-profile path (used by the verification script and tests).

    With ``use_sweep_cache``, per-opponent score columns are persisted
    to disk (see scripts/sweep_cache.py) and opponents whose column key
    hits are skipped entirely — an unchanged dive command re-runs
    all-hits, a pool edit sims only the new/changed columns. Off by
    default so library callers and tests always sim; the deep_dive CLI
    turns it on unless --no-sweep-cache is passed.

    opp_iv_mode may be a composite mode string encoding bait-shields and
    energy-lead axes:
      'pvpoke', 'rank1'        - bait-on (default pvpoke_dp behavior)
      'pvpoke:nobait', 'rank1:nobait'
                                - bait-off (pvpoke_dp bait_shields=False)
      'pvpoke:e1', 'pvpoke:nobait:e2'
                                - focal starts with 1 (2) fast moves of
                                  stored energy (safe-switch / closer
                                  carry-over). Raw energy = N x the
                                  moveset's fast energyGain, capped at
                                  (100 - cheapest charged cost) since
                                  higher leads are unreachable in play
                                  (the charged move would already have
                                  been thrown). Opponent always starts
                                  at 0.
    When the ``:nobait`` suffix is present, the focal uses a no-bait policy;
    the opponent still baits normally.

    ``focal_max_level`` raises ONLY the focal species' max power-up level
    (best-buddy/L51 toggle); opponents keep their league default unless
    ``opp_max_level`` is also set (the opponent over-level seam — e.g. an ML
    sweep, or a niche meta where everyone runs a best-buddied opponent). Both
    default ``None`` = league default (today's behavior).

    ``capture_energy`` (opt-in) also records the focal's post-match energy per
    (IV, scenario, opponent) -- the 5th return ``canonical_energy`` (parallel to
    ``canonical_scores``); it is ``None`` otherwise. Capturing does NOT bypass
    the disk cache: every column stores the energy plane (cache v5), so this
    flag only gates whether energy is returned.

    ``opp_ivs`` (opt-in) is a list parallel to ``opponents`` whose non-None
    entries are EXPLICIT (atk, def, sta) IVs for that opponent, bypassing the
    variant / opp-IV-mode resolution (the mirror-population sweep,
    ``deep_dive_lib/mirror_population.py``: the IVs are the point there, so
    the opp-IV mode must not touch them). The level is still the opponent's
    best level under the cap, and the column is keyed on the resolved IVs and
    level exactly like every other column, so nothing about how existing
    columns are keyed or computed changes. ``None`` = today's behavior.

    ``column_memo`` (opt-in, used only while ``use_sweep_cache`` is off) is
    a dict shared between the sweeps of one run: a column an earlier sweep
    simmed under the same disk-cache key is served from it instead of
    simmed again (see ``_memo_key``). ``None`` = always sim.

    ``iv_subset`` (opt-in, internal) is a sorted list of indices into the
    canonical ``compute_iv_metadata`` list: only those IVs are swept, and
    every return value covers just them, in canonical order (the best-buddy
    pass sweeps at the alt cap only the IVs whose level moves). It needs
    ``use_sweep_cache`` off and no ``column_memo``, whose columns are keyed
    on the whole IV grid. ``None`` = every IV.

    ``base_max_level`` (opt-in, internal; only with ``use_sweep_cache``) is
    the focal cap of an earlier sweep of the same moveset and mode whose
    columns are cached (the best-buddy pass: the L50 cap, for its L51
    sweep). An IV whose level and stats are the same at both caps fights the
    same battles, so a column that misses here sims only the stat profiles
    holding an IV that moves and takes every other cell from the base cap's
    column for the same opponent (``_seed_from_base``); the column written
    is still the whole IV grid. Hit columns are served as always. When a
    precondition fails (IV grids differ, nothing moves, a base column is not
    cached, a profile's representative differs) the sweep sims everything.
    Only ``n_sims`` differs from a full sweep (it counts the sims run).

    ``want_results=False`` (opt-in) says the caller discards ``results``:
    the sweep then returns None in its place and builds no per-IV dicts;
    every other return value is the same. A ``capture_metrics`` sweep that
    sims anything still returns ``results``.

    Returns (results, n_sims, canonical_scores, canonical_meta, canonical_energy)
    where results is one dict per IV, sorted by avg_score desc, and
    canonical_energy is None unless ``capture_energy``.
    """
    p = _sweep_prepare(
        species, fast_id, charged_ids, league, shadow, opponents,
        opp_movesets, shield_scenarios, opp_iv_mode=opp_iv_mode,
        iv_floor=iv_floor, log_path=log_path, verbose=verbose,
        threshold_registry=threshold_registry, reserve_cpus=reserve_cpus,
        signature_dedup=signature_dedup, use_sweep_cache=use_sweep_cache,
        mechanics=mechanics, focal_max_level=focal_max_level,
        opp_max_level=opp_max_level, capture_energy=capture_energy,
        capture_metrics=capture_metrics, opp_ivs=opp_ivs,
        column_memo=column_memo, iv_subset=iv_subset,
        base_max_level=base_max_level, want_results=want_results)

    import time as _time
    sim_start = _time.time()
    chunks = p.chunks
    if chunks:  # all-columns-hit sweeps skip the pool entirely
        last_print = sim_start
        completed = 0
        for result in pool_imap_unordered(
                p.n_workers, _sweep_worker_init, p.initargs,
                _sweep_worker, chunks):
            _sweep_merge(p, result)
            completed += 1
            now = _time.time()
            if now - last_print >= 10 and completed < len(chunks):
                elapsed = now - sim_start
                frac = completed / len(chunks)
                eta = (elapsed / frac) * (1 - frac)
                logger.info(f"      progress: {completed}/{len(chunks)} chunks "
                            f"({frac*100:.0f}%), eta {eta:.0f}s")
                last_print = now
    return _sweep_finish(p)


def iv_sweep_batch(calls, take=None):
    """Run several independent ``iv_sweep`` calls as one stream on the pool.

    ``calls`` is a list of keyword dicts, one ``iv_sweep(**kw)`` each; the
    return is the list of their results, in the same order and identical to
    calling ``iv_sweep`` on each in turn. ``take``, when given, is applied
    to each result as soon as it is ready and its value is kept instead, so
    the parts a caller discards (the per-IV dicts are large) are freed
    sweep by sweep, as with one ``iv_sweep`` call at a time; a list of
    them, one per call, applies each to its own call's result. Every
    sweep is prepared in the
    parent (opponent stats, IV metadata, signature groups, chunks) and its
    chunks are queued behind the previous sweep's, tagged with that sweep's
    worker state, so the pool stays busy across the boundaries between
    sweeps instead of draining and idling at each one. A sweep's merge runs
    as soon as its last chunk is back, while later sweeps' chunks still run.
    Each sweep's chunks, worker state and merge are the ones ``iv_sweep``
    uses; only the interleaving of progress-log lines differs.

    Under the fork start method (a fresh pool per sweep, see
    ``pool_imap_unordered``) the sweeps run one after another.
    """
    import multiprocessing
    if take is None:
        def take(result):
            return result
    takes = list(take) if isinstance(take, (list, tuple)) else [take] * len(calls)
    assert len(takes) == len(calls)
    n_twins = _n_tier_twins(calls)
    if len(calls) <= 1 or multiprocessing.get_start_method() == 'fork':
        logger.info(f"      tier quads: 0 of {n_twins} strat twin pairs "
                    f"shared with their PvPoke twins")
        return [tk(iv_sweep(**kw)) for kw, tk in zip(calls, takes)]
    out = [None] * len(calls)
    preps = [None] * len(calls)
    n_back = [0] * len(calls)
    n_quads = 0
    stream = None
    try:
        for i, kw in enumerate(calls):
            if preps[i] is not None or out[i] is not None:
                continue        # prepared with its twin
            p = preps[i] = _sweep_prepare(**kw)
            # A bait sweep and its no-bait twin run as one joint task per
            # chunk (see _sweep_worker_joint), and with their pogodives-tier
            # twins as one quad task when those pair (_quad_pair).
            j = _twin_candidate(calls, i)
            if j is not None and preps[j] is not None:
                j = None
            if j is not None:
                preps[j] = _sweep_prepare_twin(p, calls[j])
                ib, jn = (i, j) if _init_fields(p)['focal_bait'] else (j, i)
                if _twin_ok(preps[ib], preps[jn]):
                    if stream is None:
                        stream = _PhaseStream(p.n_workers)
                    quad = _quad_pair(
                        calls, i, ib, preps[ib], jn, preps[jn],
                        lambda k: preps[k] is not None or out[k] is not None)
                    if quad is not None:
                        it, jt, preps[it], preps[jt] = quad
                        n_quads += 1
                        stream.submit((ib, jn, it, jt), _sweep_worker_init,
                                      preps[ib].initargs,
                                      _sweep_worker_quad_patch,
                                      preps[ib].chunks)
                        continue
                    stream.submit((ib, jn), _sweep_worker_init,
                                  preps[ib].initargs, _sweep_worker_joint,
                                  preps[ib].chunks)
                    continue
            for k in (i, j):
                if k is None:
                    continue
                pk = preps[k]
                if not pk.chunks:
                    out[k] = takes[k](_sweep_finish(pk))
                    continue
                if stream is None:
                    stream = _PhaseStream(pk.n_workers)
                stream.submit(k, _sweep_worker_init, pk.initargs,
                              _sweep_worker, pk.chunks)
    except BaseException:
        if stream is not None:
            stream.close()
            _discard_shared_pool()
        raise
    logger.info(f"      tier quads: {n_quads} of {n_twins} strat twin pairs "
                f"shared with their PvPoke twins")
    if stream is not None:
        stream.close()
        for tag, result in stream:
            ids = tag if isinstance(tag, tuple) else (tag,)
            if not isinstance(tag, tuple):
                result = (result,)
            for i in _sweep_merge_rows([preps[k] for k in ids], ids, result):
                n_back[i] += 1
                if n_back[i] == len(preps[i].chunks):
                    out[i] = takes[i](_sweep_finish(preps[i]))
                    preps[i] = None
    return out


class _BackgroundSweeps:
    """Independent sweeps fed to the long-lived pool behind a priority
    phase (see ``background_sweeps``). One ``imap_unordered`` over a queue
    carries both; at most ``cap`` tasks are in flight, and each free slot
    takes the priority phase's next task first, so the pool's FIFO task
    queue never holds a long run of sweep chunks ahead of it."""

    def __init__(self, calls, takes, processes, cap):
        import collections
        import queue
        self._calls = calls
        self._takes = takes
        self.out = [None] * len(calls)
        self._next_call = 0
        self._preps = {}
        self._n_back = {}
        self._twin_done = set()
        self._n_quads = 0
        self._high = collections.deque()
        self._low = collections.deque()
        self._in_flight = 0
        self._cap = cap
        self._tasks = {}        # submitted task's number -> its handle
        self._task_seq = 0
        self._q = queue.SimpleQueue()
        self._it = _ensure_shared_pool(processes).imap_unordered(
            _run_tagged, iter(self._q.get, None))

    def _fill(self):
        global _state_seq
        import pickle
        while self._in_flight < self._cap:
            if self._high:
                self._q.put(self._high.popleft())
            elif self._low:
                self._q.put(self._low.popleft())
            elif self._next_call < len(self._calls):
                # Prepare the next sweep only when its chunks are needed.
                i = self._next_call
                self._next_call += 1
                if i in self._twin_done:
                    continue        # ran jointly with its twin
                p = _sweep_prepare(**self._calls[i])
                # Its bait/no-bait twin, if any, is prepared with it and
                # the two run as one joint task per chunk (with their
                # pogodives-tier twins as one quad task, _quad_pair).
                j = _twin_candidate(self._calls, i)
                q = None
                if j is not None and j not in self._twin_done:
                    q = _sweep_prepare_twin(p, self._calls[j])
                    ib, pb, jn, pn = ((i, p, j, q)
                                      if _init_fields(p)['focal_bait']
                                      else (j, q, i, p))
                    if _twin_ok(pb, pn):
                        self._twin_done.add(j)
                        for k, pk in ((ib, pb), (jn, pn)):
                            self._preps[k] = pk
                            self._n_back[k] = 0
                        _state_seq += 1
                        blob = pickle.dumps(pb.initargs,
                                            protocol=pickle.HIGHEST_PROTOCOL)
                        quad = _quad_pair(self._calls, i, ib, pb, jn, pn,
                                          self._twin_done.__contains__)
                        if quad is not None:
                            it, jt, pt, pu = quad
                            self._n_quads += 1
                            self._twin_done.update((it, jt))
                            for k, pk in ((it, pt), (jt, pu)):
                                self._preps[k] = pk
                                self._n_back[k] = 0
                            for chunk in pb.chunks:
                                self._low.append((
                                    ('joint', ib, jn, it, jt), (
                                        _state_seq, _sweep_worker_init,
                                        blob, _sweep_worker_quad_patch,
                                        chunk)))
                            continue
                        for chunk in pb.chunks:
                            self._low.append((('joint', ib, jn), (
                                _state_seq, _sweep_worker_init, blob,
                                _sweep_worker_joint, chunk)))
                        continue
                for k, pk in ((i, p), (j, q)):
                    if pk is None:
                        continue
                    if k == j:
                        self._twin_done.add(j)
                    if not pk.chunks:
                        self._finish(k, pk)
                        continue
                    self._preps[k] = pk
                    self._n_back[k] = 0
                    _state_seq += 1
                    blob = pickle.dumps(pk.initargs,
                                        protocol=pickle.HIGHEST_PROTOCOL)
                    for chunk in pk.chunks:
                        self._low.append((('sweep', k), (
                            _state_seq, _sweep_worker_init, blob,
                            _sweep_worker, chunk)))
                continue
            else:
                return
            self._in_flight += 1

    def _receive(self):
        """The next result off the pool: a sweep's is merged here and None
        returned, as is a submitted task's (kept in its handle); a
        priority task's result is returned."""
        tag, result = next(self._it)
        self._in_flight -= 1
        if tag[0] == 'task':
            self._tasks.pop(tag[1])._set(result)
            return None
        if tag[0] == 'sweep':
            ids, result = (tag[1],), (result,)
        elif tag[0] == 'joint':
            ids = tag[1:]
        else:
            return (result,)
        for i in _sweep_merge_rows([self._preps[k] for k in ids], ids,
                                   result):
            p = self._preps[i]
            self._n_back[i] += 1
            if self._n_back[i] == len(p.chunks):
                self._finish(i, p)
                del self._preps[i]
        return None

    def _finish(self, i, p):
        self.out[i] = self._takes[i](_sweep_finish(p))

    def run_priority(self, initializer, initargs, func, items):
        """``pool_imap_unordered`` for a phase run while the sweeps are
        queued: its items go ahead of theirs; results come back unordered."""
        import pickle
        global _state_seq
        _state_seq += 1
        key = _state_seq
        blob = pickle.dumps(initargs, protocol=pickle.HIGHEST_PROTOCOL)
        n = 0
        for item in items:
            self._high.append((('high', key),
                               (key, initializer, blob, func, item)))
            n += 1
        while n:
            self._fill()
            got = self._receive()
            if got is not None:
                n -= 1
                yield got[0]

    def submit(self, func, args_list):
        """Queue ``func(*args)`` for each ``args`` ahead of the sweeps'
        chunks without waiting for it; returns one handle each, whose
        ``get()`` gives the result (or raises the task's error) once the
        stream has run it (``background_sweeps`` returns only then)."""
        import pickle
        global _state_seq
        _state_seq += 1
        key = _state_seq
        blob = pickle.dumps((), protocol=pickle.HIGHEST_PROTOCOL)
        handles = []
        for args in args_list:
            h = _TaskHandle()
            n = self._task_seq
            self._task_seq += 1
            self._tasks[n] = h      # the tag carries n: it is pickled
            self._high.append((('task', n), (key, _no_state, blob,
                                             _call_caught, (func, args))))
            handles.append(h)
        return handles

    def extend(self, calls, takes):
        """Queue more sweeps behind the ones already given; their outs
        follow. No priority phase may follow: the in-flight cap is lifted,
        so the next ``_fill`` prepares and queues every remaining sweep at
        once, as ``iv_sweep_batch`` does, and the pool works through the
        queued chunks while the parent prepares the next sweep."""
        self._calls += list(calls)
        self._takes += list(takes)
        self.out += [None] * len(calls)
        self._cap = float('inf')

    def drain(self):
        """Run the sweeps still queued or unprepared to the end."""
        while True:
            self._fill()
            if not self._in_flight:
                break
            self._receive()
        self._q.put(None)
        logger.info(f"      tier quads: {self._n_quads} of "
                    f"{_n_tier_twins(self._calls)} strat twin pairs shared "
                    f"with their PvPoke twins")


def background_sweeps(calls, takes, fn):
    """Run ``fn()`` with the independent sweeps ``calls`` (one ``iv_sweep``
    keyword dict each) filling the pool beside it; return ``(fn(), outs)``,
    ``outs[i]`` being ``takes[i](iv_sweep(**calls[i]))``.

    While ``fn`` runs, every ``pool_imap_unordered`` phase it starts (the
    slayer rounds) goes ahead of the sweeps' chunks on the same stream, and
    the sweeps' chunks keep the workers busy through the phase's last wave
    and between its rounds; the rest of the sweeps run after ``fn``
    returns. Each sweep's chunks, worker state and merge are those of
    ``iv_sweep``, and each phase's tasks run against the state its own
    initializer installs, so the results are those of running ``fn`` and
    then each sweep in turn; only the interleaving of log lines differs.
    Under the fork start method (a fresh pool per phase) that is what runs.
    """
    import multiprocessing
    global _background
    if (not calls or _background is not None
            or multiprocessing.get_start_method() == 'fork'):
        r = fn()
        logger.info(f"      tier quads: 0 of {_n_tier_twins(calls)} strat "
                    f"twin pairs shared with their PvPoke twins")
        return r, [take(iv_sweep(**kw)) for kw, take in zip(calls, takes)]
    processes = max(1, multiprocessing.cpu_count()
                    - calls[0].get('reserve_cpus', 0))
    bg = _BackgroundSweeps(list(calls), list(takes), processes,
                           cap=processes + max(4, processes // 2))
    _background = bg
    try:
        r = fn()
        bg.drain()
    except BaseException:
        # As in pool_imap_unordered: drop a pool left with queued tasks.
        bg._q.put(None)
        _discard_shared_pool()
        raise
    finally:
        _background = None
    return r, bg.out


def _no_state():
    """Initializer of a submitted task: it needs no phase state."""


def _call_caught(item):
    """Worker side of ``_BackgroundSweeps.submit``: ``(True, func(*args))``,
    or ``(False, the error's repr)`` (always picklable) so one task's
    failure does not end the stream the sweeps share."""
    func, args = item
    try:
        return True, func(*args)
    except Exception as e:                               # noqa: BLE001
        return False, repr(e)


class _TaskHandle:
    """A submitted task's result, with ``AsyncResult.get``'s contract."""

    def __init__(self):
        self._got = None

    def _set(self, got):
        self._got = got

    def get(self):
        if self._got is None:
            raise RuntimeError("background task has not run")
        ok, value = self._got
        if not ok:
            raise RuntimeError(f"background task failed: {value}")
        return value


def submit_background(func, args_list):
    """From inside ``background_sweeps``' ``fn``: run ``func(*args)`` for
    each ``args`` on the pool ahead of the sweeps' queued chunks, without
    waiting; one handle each (``.get()``), filled by the time
    ``background_sweeps`` returns. None when no background sweeps are
    active."""
    if _background is None:
        return None
    return _background.submit(func, args_list)


def extend_background(calls, takes):
    """From inside ``background_sweeps``' ``fn``, after its last priority
    phase: queue more sweeps behind its ``calls``; their outs follow the
    earlier ones in its return. False (nothing queued) when no background
    sweeps are active."""
    if _background is None:
        return False
    _background.extend(calls, takes)
    return True


# Column memo (iv_sweep's ``column_memo``): a dict the caller shares
# between the sweeps of one run while the disk sweep cache is off
# (deep_dive.main under --no-sweep-cache). A column one sweep simmed is
# served to a later sweep with the same disk-cache key (focal_key_fields +
# column_key_fields), plus the signature_dedup flag, since the stored rows
# are per signature-group representative. None (the default) = off, so
# library callers and tests always sim.
def _memo_key(fields):
    import json
    return json.dumps(fields, sort_keys=True, separators=(',', ':'))


class _SweepPrep:
    """One sweep's parent-side state between ``_sweep_prepare`` and
    ``_sweep_finish``."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def _seed_from_base(species, league, shadow, fast_id, charged_ids, iv_floor,
                    shield_scenarios, bait_mode, focal_energy, mechanics,
                    base_max_level, iv_meta, focal_per_iv,
                    profile_to_indices, profile_data, missing_keys):
    """For ``iv_sweep``'s ``base_max_level``: ``(moved_pks, base_planes)``,
    the profile keys holding an IV whose level or stats differ at the base
    cap and, per missing column key, that column cached at the base cap;
    or None when the missing columns cannot be built from them.

    A cell copied from the base column at a profile's first IV is the
    battle the base sweep simmed for that IV's base-cap profile, so every
    profile without a moving IV must have the same representative battle
    inputs at both caps: effective stats, plus the attack IV and level the
    worker derives the CMP attack from (and, for a form-change focal, whose
    profiles are per IV, the IVs and level too)."""
    import sweep_cache as swc
    base_meta = compute_iv_metadata(species, league, shadow=shadow,
                                    iv_floor=iv_floor,
                                    focal_max_level=base_max_level)
    fields = ('atk_iv', 'def_iv', 'sta_iv', 'level', 'atk', 'def_', 'hp')
    if (len(base_meta) != len(iv_meta)
            or any(a[f] != b[f] for a, b in zip(base_meta, iv_meta)
                   for f in fields[:3])):
        return None
    moved = {i for i, (a, b) in enumerate(zip(base_meta, iv_meta))
             if any(a[f] != b[f] for f in fields[3:])}
    if not moved:
        return None
    moved_pks = {pk for pk, idxs in profile_to_indices.items()
                 if not moved.isdisjoint(idxs)}
    _, base_data = group_ivs_by_stat_profile(base_meta, per_iv=focal_per_iv)
    view = ((lambda d: d) if focal_per_iv
            else (lambda d: (d[0], d[1], d[2], d[3], d[6])))
    for pk, dat in profile_data.items():
        if pk not in moved_pks and (pk not in base_data
                                    or view(base_data[pk]) != view(dat)):
            return None
    base_cache = swc.SweepCache(swc.focal_key_fields(
        species, league, shadow, fast_id, charged_ids,
        iv_floor, shield_scenarios, bait_mode,
        energy_lead=focal_energy, focal_max_level=base_max_level,
        mechanics=mechanics))
    cols = []
    for key in missing_keys:
        col = base_cache.get_column(key, len(iv_meta), len(shield_scenarios))
        if col is None:
            return None
        cols.append(col)
    logger.info(f"      best-buddy: {len(moved)}/{len(iv_meta)} IVs move; "
                f"{len(cols)} missing columns built from the "
                f"L{base_max_level:g} columns")
    return moved_pks, cols


def _sweep_prepare(species, fast_id, charged_ids, league, shadow,
                   opponents, opp_movesets, shield_scenarios,
                   opp_iv_mode='pvpoke', iv_floor=None, log_path=None,
                   verbose=False, threshold_registry=None, reserve_cpus=0,
                   signature_dedup=True, use_sweep_cache=False,
                   mechanics='new', focal_max_level=None, opp_max_level=None,
                   capture_energy=False, capture_metrics=False, opp_ivs=None,
                   column_memo=None, iv_subset=None, base_max_level=None,
                   want_results=True, _base=None):
    """``iv_sweep``'s parent-side setup, up to the chunks for the pool.

    ``_base`` is the ``head['base']`` of an earlier prep whose call differs
    from this one only by the bait and policy axes of its opp-IV mode and
    the ``_PAIR_FREE_KEYS`` (a twin or tier sibling): the opponent stats,
    IV metadata, profiles and signature groups read neither axis, so they
    are taken from it; the cache lookup and everything after it is redone."""
    # Split composite mode into opponent-IV, bait, and energy-lead axes.
    opp_iv_mode_simple, bait_mode = parse_mode(opp_iv_mode)
    energy_mult = parse_energy(opp_iv_mode)
    policy_tier = parse_policy(opp_iv_mode)
    if _base is None:
        _base = _sweep_prepare_base(
            species, fast_id, charged_ids, league, shadow, opponents,
            opp_movesets, opp_iv_mode_simple, energy_mult, iv_floor,
            threshold_registry, use_sweep_cache, focal_max_level,
            opp_max_level, opp_ivs, column_memo, iv_subset)
    (focal_mon, focal_types, fm_template, cms_template, focal_energy,
     opp_cache, focal_per_iv, iv_meta, _eff_focal_cap, profile_to_indices,
     profile_data, profile_list, sig_memo) = (
        _base[k] for k in ('focal_mon', 'focal_types', 'fm_template',
                           'cms_template', 'focal_energy', 'opp_cache',
                           'focal_per_iv', 'iv_meta', 'eff_focal_cap',
                           'profile_to_indices', 'profile_data',
                           'profile_list', 'sig_memo'))
    return _sweep_prepare_rest(
        _base, species, fast_id, charged_ids, league, shadow,
        shield_scenarios, iv_floor, log_path, verbose, reserve_cpus,
        signature_dedup, use_sweep_cache, mechanics, capture_energy,
        capture_metrics, column_memo, base_max_level, want_results,
        bait_mode, policy_tier, focal_mon, focal_types, fm_template,
        cms_template, focal_energy, opp_cache, focal_per_iv, iv_meta,
        _eff_focal_cap, profile_to_indices, profile_data, profile_list,
        sig_memo)


def _sweep_prepare_base(species, fast_id, charged_ids, league, shadow,
                        opponents, opp_movesets, opp_iv_mode_simple,
                        energy_mult, iv_floor, threshold_registry,
                        use_sweep_cache, focal_max_level, opp_max_level,
                        opp_ivs, column_memo, iv_subset):
    """``_sweep_prepare``'s steps that read neither the bait nor the policy
    axis of the opp-IV mode, as a dict a twin or tier sibling reuses
    (``sig_memo`` collects each opponent's signature groups as they are
    first built)."""
    fast_moves_db, charged_moves_db = get_moves()

    # Raise-on-miss, as the bare next() here always did -- an unknown focal
    # is a caller bug, not something this sweep should paper over.
    focal_mon = get_pokemon_entry(species)
    focal_types = parse_types(focal_mon)
    fm_template = dict(fast_moves_db[fast_id])
    cms_template = [dict(charged_moves_db[cid]) for cid in charged_ids]

    # Energy-lead in raw energy points: fast-move multiples from the
    # mode string x this moveset's energy gain, capped at the highest
    # reachable carry-over (you'd have thrown the cheapest charged
    # move before exceeding it).
    focal_energy = 0
    if energy_mult:
        _eg = fm_template.get('energyGain', 0)
        _cap = ENERGY_CAP - min(cm['energy'] for cm in cms_template)
        focal_energy = min(energy_mult * _eg, max(0, _cap))

    # Cache opponent stats (BattlePokemon is mutated by simulate, but stats are fixed)
    opp_cache = []
    if opp_ivs is not None and len(opp_ivs) != len(opponents):
        raise ValueError(f"opp_ivs has {len(opp_ivs)} entries for "
                         f"{len(opponents)} opponents")
    for oi, (opp_name, (opp_fast, opp_charged)) in enumerate(
            zip(opponents, opp_movesets)):
        opp_clean, variant, opp_is_shadow = parse_opponent_spec(opp_name)
        variant_iv = variant_ivs(opp_clean, variant, league, threshold_registry)
        if opp_ivs is not None and opp_ivs[oi] is not None:
            oa, od, os_ = (int(v) for v in opp_ivs[oi])
        elif variant_iv is not None:
            oa, od, os_ = variant_iv
        else:
            oa, od, os_ = resolve_opp_ivs(opp_clean, league, opp_is_shadow, opp_iv_mode_simple)
        opp_pokemon = Pokemon.at_best_level(opp_clean, oa, od, os_,
                                            league=league, shadow=opp_is_shadow,
                                            max_level=opp_max_level)
        opp_mon = get_pokemon_entry(opp_clean)
        opp_types = parse_types(opp_mon)
        opp_fm = dict(fast_moves_db[opp_fast])
        opp_cms = [dict(charged_moves_db[cid]) for cid in opp_charged]
        opp_cache.append({
            'species': opp_clean, 'types': opp_types,
            'atk': opp_pokemon.atk, 'def_': opp_pokemon.def_,
            'hp': opp_pokemon.hp, 'fm': opp_fm, 'cms': opp_cms,
            'shadow': opp_is_shadow,
            # Form-change ingredients (worker calls attach_form_change;
            # no-op for species without a formChange entry).
            'mon': opp_mon, 'ivs': (oa, od, os_),
            'level': opp_pokemon.level,
            # Sweep-cache column key ingredients (resolved move IDs;
            # display-name differences with identical resolution
            # correctly share a column).
            'fast_id': opp_fast, 'charged_ids': list(opp_charged),
        })

    # Pre-compute IV metadata and group by stat profile (focal-side dedup).
    # Form-change species group per IV spread instead: the alt form's
    # stats depend on raw IVs + level, so identical default-form stats
    # do NOT imply identical battles (see _stat_profile_key).
    focal_per_iv = focal_mon.get('formChange') is not None
    iv_meta = compute_iv_metadata(species, league, shadow=shadow,
                                  iv_floor=iv_floor,
                                  focal_max_level=focal_max_level)
    if iv_subset is not None:
        # Cache and memo columns hold the whole IV grid under a key that
        # does not name the subset, so a subset sweep must use neither.
        if use_sweep_cache or column_memo is not None:
            raise ValueError("iv_subset needs use_sweep_cache=False and "
                             "column_memo=None")
        iv_meta = [iv_meta[i] for i in iv_subset]
    # Effective focal level cap for cache keying. ``focal_max_level`` covers the
    # best-buddy path; the legacy ``--max-level`` flag instead mutates the
    # global LEAGUE_MAX_LEVEL in place (and does NOT pass focal_max_level), so
    # key on the resolved cap to keep an L50 and L51 sweep distinct regardless
    # of which path raised the focal level.
    _eff_focal_cap = (focal_max_level if focal_max_level is not None
                      else LEAGUE_MAX_LEVEL.get(league, 51.0))
    profile_to_indices, profile_data = group_ivs_by_stat_profile(
        iv_meta, per_iv=focal_per_iv)
    profile_list = [(pk, *dat) for pk, dat in profile_data.items()]
    return dict(
        focal_mon=focal_mon, focal_types=focal_types,
        fm_template=fm_template, cms_template=cms_template,
        focal_energy=focal_energy, opp_cache=opp_cache,
        focal_per_iv=focal_per_iv, iv_meta=iv_meta,
        eff_focal_cap=_eff_focal_cap, profile_to_indices=profile_to_indices,
        profile_data=profile_data, profile_list=profile_list, sig_memo={})


def _sweep_prepare_rest(_base, species, fast_id, charged_ids, league, shadow,
                        shield_scenarios, iv_floor, log_path, verbose,
                        reserve_cpus, signature_dedup, use_sweep_cache,
                        mechanics, capture_energy, capture_metrics,
                        column_memo, base_max_level, want_results, bait_mode,
                        policy_tier, focal_mon, focal_types, fm_template,
                        cms_template, focal_energy, opp_cache, focal_per_iv,
                        iv_meta, _eff_focal_cap, profile_to_indices,
                        profile_data, profile_list, sig_memo):
    """``_sweep_prepare`` from the sweep-cache lookup on."""
    # Sweep disk cache: load per-opponent score columns from previous
    # runs (see scripts/sweep_cache.py); only cache-miss opponents get
    # simmed below. Columns store post-fan-out per-IV float64 scores in
    # canonical iv_meta order, so hits are bit-identical to a fresh sim.
    n_ivs_total = len(iv_meta)
    sweep_cache = None
    cached_cols = {}  # oi -> {'score': ndarray, 'energy': ndarray}
    # The turn-mechanics model IS part of the sweep cache key as of
    # 2026-09-02 (sweep_cache.focal_key_fields, keyed the same way as
    # `policy`: the base value adds no field, so legacy columns were not
    # invalidated by introducing it). A 'new'-mechanics run therefore keys
    # distinctly and can be cached like any other.
    #
    # This used to force use_sweep_cache=False under 'new'. That was safe but
    # meant a new-mechanics dive could never be warm -- every re-dive cold,
    # forever, with no migration path. Now that the in-game turn system has
    # moved, that would have made a whole season's bakes uncacheable.
    # Energy is now always captured + stored in the column (v5), so
    # capture_energy no longer bypasses the cache — a --compare-energy re-dive
    # serves warm. capture_energy only gates whether energy is exposed on the
    # returned results.
    # Planes a column must carry to count as a hit. Dives keep score+energy;
    # the ML guide path also caches the (won, hp, max_hp, shields) metric
    # planes (_METRIC_NAMES) so its warm re-bake re-sims nothing.
    req_planes = (('score', 'energy') + _METRIC_NAMES if capture_metrics
                  else ('score', 'energy'))
    col_keys = {}
    if use_sweep_cache:
        import sweep_cache as swc
        sweep_cache = swc.SweepCache(swc.focal_key_fields(
            species, league, shadow, fast_id, charged_ids,
            iv_floor, shield_scenarios, bait_mode,
            energy_lead=focal_energy, focal_max_level=_eff_focal_cap,
            mechanics=mechanics))
        for oi, opp in enumerate(opp_cache):
            col_keys[oi] = swc.column_key_fields(
                opp['species'], opp['shadow'],
                opp['ivs'], opp['level'],
                opp['fast_id'], opp['charged_ids'],
                policy=swc.normalize_policy_for_pair(
                    policy_tier, species, opp['species']))
            col = sweep_cache.get_column(
                col_keys[oi],
                n_ivs_total, len(shield_scenarios),
                required_planes=req_planes)
            if col is not None:
                cached_cols[oi] = col
        # Logged on an all-miss sweep too (0/n). This line was once gated on
        # `if cached_cols:`, so all-miss sweeps were silent and
        # overnight_eta._agg_hit_ratio -- which sums these lines -- counted
        # only the sweeps that hit something: the 2026-09-20 bake read as 61%
        # warm when 42% of its 268,024 columns actually hit.
        logger.info(f"      sweep cache: {len(cached_cols)}/"
                    f"{len(opp_cache)} opponent columns hit")
    missing_ois = [oi for oi in range(len(opp_cache))
                   if oi not in cached_cols]
    base_cols = moved_pks = None
    if (base_max_level is not None and sweep_cache is not None
            and missing_ois and not capture_metrics):
        seed = _seed_from_base(
            species, league, shadow, fast_id, charged_ids, iv_floor,
            shield_scenarios, bait_mode, focal_energy, mechanics,
            base_max_level, iv_meta, focal_per_iv, profile_to_indices,
            profile_data, [col_keys[oi] for oi in missing_ois])
        if seed is not None:
            moved_pks, cols = seed
            base_cols = dict(zip(missing_ois, cols))

    # Opponent-side dedup: two missing columns whose opponents are built
    # from identical ingredients fight identical battles against every
    # focal profile, so only the first (the representative) is simmed and
    # its results are copied to the others in _sweep_merge. The key holds
    # everything the worker's battle and the signature grouping read from
    # an opp_cache entry: effective stats, the raw_atk _build_side derives
    # for CMP, types, shadow, species (the gamemaster entry) and moves; plus
    # the raw IVs and level when the species has a formChange, since
    # attach_form_change builds the alt form from them. (The mirror
    # population's stamina-only spreads with equal floored HP collapse.)
    dups_of_rep = {}   # rep oi -> [duplicate ois], in missing_ois order
    sim_ois = []
    _rep_by_key = {}
    for oi in missing_ois:
        opp = opp_cache[oi]
        mon = opp['mon']
        key = (opp['species'], opp['shadow'], tuple(opp['types']),
               opp['atk'], opp['def_'], opp['hp'],
               (mon['baseStats']['atk'] + opp['ivs'][0]) * CPM[opp['level']],
               opp['fast_id'], tuple(opp['charged_ids']))
        if mon.get('formChange') is not None:
            key += (opp['ivs'], opp['level'])
        rep = _rep_by_key.get(key)
        if rep is None:
            _rep_by_key[key] = oi
            sim_ois.append(oi)
        else:
            dups_of_rep.setdefault(rep, []).append(oi)

    # Signature dedup: per opponent, group profiles whose battles are
    # provably bit-identical (same damage tables both ways, same CMP
    # sign, same HP — see deep_dive_signature.py) and sim one
    # representative per group.
    n_profiles = len(profile_list)
    if signature_dedup and sim_ois:
        import deep_dive_signature as sig
        focal_side = _base.get('focal_side')
        if focal_side is None and any(oi not in sig_memo for oi in sim_ois):
            focal_side = _base['focal_side'] = sig.build_focal_side(
                focal_mon, focal_types, fm_template, cms_template,
                profile_list, LEAGUE_CAPS[league], shadow)
        groups_by_opp = {}
        for oi in sim_ois:
            groups = sig_memo.get(oi)
            if groups is None:
                groups = sig_memo[oi] = sig.signature_groups(
                    focal_side,
                    sig.build_opp_side(opp_cache[oi], LEAGUE_CAPS[league]))
            groups_by_opp[oi] = groups
    else:
        trivial = [(pos, [pos]) for pos in range(n_profiles)]
        groups_by_opp = {oi: trivial for oi in sim_ois}
    if base_cols is not None:
        # Base-seeded columns: sim only the groups holding a profile whose
        # IVs move; _sweep_finish takes every other cell from base_cols.
        groups_by_opp = {
            oi: [g for g in groups
                 if any(profile_list[pos][0] in moved_pks for pos in g[1])]
            for oi, groups in groups_by_opp.items()}

    return _sweep_prepare_tail(dict(
        species=species, fast_id=fast_id, charged_ids=charged_ids,
        league=league, shadow=shadow, iv_floor=iv_floor,
        shield_scenarios=shield_scenarios, bait_mode=bait_mode,
        focal_energy=focal_energy, eff_focal_cap=_eff_focal_cap,
        mechanics=mechanics, signature_dedup=signature_dedup,
        column_memo=column_memo, sweep_cache=sweep_cache,
        capture_metrics=capture_metrics, capture_energy=capture_energy,
        sim_ois=sim_ois, opp_cache=opp_cache, policy_tier=policy_tier,
        groups_by_opp=groups_by_opp, profile_list=profile_list,
        missing_ois=missing_ois, dups_of_rep=dups_of_rep,
        reserve_cpus=reserve_cpus, focal_types=focal_types,
        fm_template=fm_template, cms_template=cms_template,
        log_path=log_path, verbose=verbose, focal_mon=focal_mon,
        iv_meta=iv_meta, focal_per_iv=focal_per_iv,
        profile_to_indices=profile_to_indices, n_ivs_total=n_ivs_total,
        cached_cols=cached_cols, base_cols=base_cols, moved_pks=moved_pks,
        want_results=want_results, base=_base))


def _sweep_prepare_twin(p, kw):
    """``_sweep_prepare(**kw)`` where ``kw`` differs from the call that made
    ``p`` only by the bait axis of its opp-IV mode (``_twin_candidate``).

    Nothing up to the signature groups reads the bait axis (opponent stats,
    IV metadata, opponent dedup and the groups come from the opp-IV, energy
    and policy axes and the other keywords, all shared), so those are taken
    from ``p``, which only reads them; the memo lookup, the chunks and the
    worker state, which carry the bait axis, are built afresh. With the disk
    sweep cache on, the column hits depend on the bait axis too, so the
    prepare runs again from the cache lookup on (``_base``)."""
    head = p.head
    if head['sweep_cache'] is not None:
        return _sweep_prepare(**kw, _base=head['base'])
    _om, bait_mode = parse_mode(kw.get('opp_iv_mode', 'pvpoke'))
    return _sweep_prepare_tail(dict(head, bait_mode=bait_mode,
                                    column_memo=kw.get('column_memo'),
                                    want_results=kw.get('want_results',
                                                        True)))


def _sweep_prepare_tail(head):
    """``_sweep_prepare`` from the column memo on: ``head`` holds what the
    steps before it computed."""
    species = head['species']
    fast_id = head['fast_id']
    charged_ids = head['charged_ids']
    league = head['league']
    shadow = head['shadow']
    iv_floor = head['iv_floor']
    shield_scenarios = head['shield_scenarios']
    bait_mode = head['bait_mode']
    focal_bait = (bait_mode == 'bait')
    focal_energy = head['focal_energy']
    _eff_focal_cap = head['eff_focal_cap']
    mechanics = head['mechanics']
    signature_dedup = head['signature_dedup']
    column_memo = head['column_memo']
    sweep_cache = head['sweep_cache']
    capture_metrics = head['capture_metrics']
    capture_energy = head['capture_energy']
    sim_ois = head['sim_ois']
    opp_cache = head['opp_cache']
    policy_tier = head['policy_tier']
    groups_by_opp = head['groups_by_opp']
    profile_list = head['profile_list']
    n_profiles = len(profile_list)
    missing_ois = head['missing_ois']
    dups_of_rep = head['dups_of_rep']
    reserve_cpus = head['reserve_cpus']
    focal_types = head['focal_types']
    fm_template = head['fm_template']
    cms_template = head['cms_template']
    log_path = head['log_path']
    verbose = head['verbose']
    focal_mon = head['focal_mon']
    iv_meta = head['iv_meta']
    focal_per_iv = head['focal_per_iv']
    profile_to_indices = head['profile_to_indices']
    n_ivs_total = head['n_ivs_total']
    cached_cols = head['cached_cols']
    import multiprocessing

    # Column memo (see iv_sweep's column_memo): a hit's rows are merged below
    # instead of simmed. Only representative columns (sim_ois) are memoized;
    # their opponent-dedup duplicates are filled from them in _sweep_merge.
    # The opponent stays in missing_ois, so the merge's per-profile dicts
    # keep the key order of a run without the memo.
    memo_keys = {}
    memo_rows = {}
    if (column_memo is not None and sweep_cache is None
            and not capture_metrics and sim_ois):
        import numpy as _np
        import sweep_cache as swc
        focal_mk = _memo_key([swc.focal_key_fields(
            species, league, shadow, fast_id, charged_ids,
            iv_floor, shield_scenarios, bait_mode,
            energy_lead=focal_energy, focal_max_level=_eff_focal_cap,
            mechanics=mechanics), bool(signature_dedup)])
        for oi in sim_ois:
            opp = opp_cache[oi]
            mk = (focal_mk, _memo_key(swc.column_key_fields(
                opp['species'], opp['shadow'], opp['ivs'], opp['level'],
                opp['fast_id'], opp['charged_ids'],
                policy=swc.normalize_policy_for_pair(
                    policy_tier, species, opp['species']))))
            memo_keys[oi] = mk
            hit = column_memo.get(mk)
            if hit is not None and _np.array_equal(
                    hit[0], [rep_pos for rep_pos, _m in groups_by_opp[oi]]):
                memo_rows[oi] = hit
        logger.info(f"      column memo: {len(memo_rows)}/"
                    f"{len(sim_ois)} opponent columns hit")

    pair_list = [(profile_list[rep_pos], oi)
                 for oi, groups in groups_by_opp.items()
                 if oi not in memo_rows
                 for rep_pos, _members in groups]
    total_pairs = n_profiles * len(sim_ois)
    if signature_dedup and pair_list:
        logger.info(f"      signature dedup: {n_profiles} profiles x "
                    f"{len(sim_ois)} opponents -> {len(pair_list)} "
                    f"representative pairs "
                    f"({total_pairs / len(pair_list):.2f}x)")
    if dups_of_rep:
        logger.info(f"      opponent dedup: {len(missing_ois)} columns -> "
                    f"{len(sim_ois)} simmed")

    # Parallel sim: ~100 chunks across the worker pool. imap_unordered
    # hands chunks out as workers free up - finer granularity gives more
    # frequent progress reports and better load balancing.
    n_chunks_target = 100
    chunk_size = max(1, (len(pair_list) + n_chunks_target - 1) // n_chunks_target)
    chunks = [pair_list[i:i+chunk_size] for i in range(0, len(pair_list), chunk_size)]
    # Worker count is (cores - reserve), capped by the number of chunks so we
    # never spawn idle workers (each would only cost an extra opp_cache copy).
    # --reserve-cpus is the knob for leaving cores free. (The old ceiling was a
    # literal 16, a vestigial holdover from the original 16-atk_iv-chunk
    # partitioning; the sweep is now ~100 chunks, so 16 needlessly capped
    # >16-core hosts.) Only used when `chunks` is non-empty (guarded below).
    n_workers = min(max(1, multiprocessing.cpu_count() - reserve_cpus), len(chunks))
    initargs = (species, focal_types, fm_template, cms_template,
                opp_cache, shield_scenarios, focal_bait,
                log_path, verbose,
                focal_mon, LEAGUE_CAPS[league], shadow,
                focal_energy, mechanics, capture_metrics,
                policy_tier)
    p = _SweepPrep(
        species=species, shield_scenarios=shield_scenarios,
        capture_energy=capture_energy, capture_metrics=capture_metrics,
        policy_tier=policy_tier, opp_cache=opp_cache, iv_meta=iv_meta,
        focal_per_iv=focal_per_iv, profile_to_indices=profile_to_indices,
        profile_list=profile_list, n_ivs_total=n_ivs_total,
        sweep_cache=sweep_cache, cached_cols=cached_cols,
        missing_ois=missing_ois, groups_by_opp=groups_by_opp,
        dups_of_rep=dups_of_rep,
        chunks=chunks, n_workers=n_workers, initargs=initargs,
        profile_per_opp={}, profile_energy_per_opp={},
        profile_metrics_per_opp={}, n_sims=0, rep_members=None,
        column_memo=column_memo, memo_keys=memo_keys, memo_rows=memo_rows,
        rep_scores={}, rep_energy={}, head=head, planes=None,
        base_cols=head['base_cols'], moved_pks=head['moved_pks'],
        want_results=head['want_results'])
    if memo_rows:
        # The stored rows as a chunk of the pool's results would return them
        # (Python ints, one row per representative), merged the same way.
        hit_res = {}
        hit_en = {}
        for oi, (_reps, score_rows, energy_rows) in memo_rows.items():
            for (rep_pos, _m), sc, en in zip(groups_by_opp[oi],
                                              score_rows.tolist(),
                                              energy_rows.tolist()):
                rep_key = (profile_list[rep_pos][0], oi)
                hit_res[rep_key] = sc
                hit_en[rep_key] = en
        _sweep_merge(p, (hit_res, hit_en, {}, 0))
    return p


def _sweep_merge_rows(ps, ids, results):
    """Merge one pool task's results, ``results[k]`` into prep ``ps[k]``,
    in order, yielding ``ids[k]`` after each. A patch result
    (``_sweep_worker_quad_patch``) is applied over the earlier result it
    names (``_sweep_merge_patch``)."""
    done = []
    for p, i, res in zip(ps, ids, results):
        if isinstance(res[0], str):
            _kind, b, cells, n = res
            done.append(_sweep_merge_patch(p, results[b], done[b], cells, n))
        else:
            done.append(_sweep_merge(p, res))
        yield i


def _sweep_merge_patch(p, base_res, base_ctx, cells, chunk_sims):
    """Merge a patch result into ``p``: the result ``base_res`` with
    ``cells`` (``(result key, scenario index, score, energy, metric)``)
    in place of its cells. With dense planes and no memo rows, the PvPoke
    result's row arrays (``base_ctx``, from its ``_sweep_merge_dense``) are
    copied and patched; otherwise the result's dicts are rebuilt and merged
    as usual."""
    if base_ctx is not None and not p.capture_metrics and not p.memo_keys:
        import numpy as _np
        keys, sc, en, fan, pb = base_ctx
        if keys:
            sc = sc.copy()
            en = en.copy()
        if cells:
            if not all(type(c[2]) is int and type(c[3]) is int
                       for c in cells):
                raise TypeError("sweep: a pool result row is not all ints")
            row_of = {k: n for n, k in enumerate(keys)}
            at = (_np.array([row_of[c[0]] for c in cells], dtype=_np.intp),
                  _np.array([c[1] for c in cells], dtype=_np.intp))
            sc[at] = [c[2] for c in cells]
            en[at] = [c[3] for c in cells]
        ok = p.__dict__.get('fan_ok')
        if ok is None:
            # The PvPoke result's fan-out serves when both preps fan the
            # same representatives to the same rows and duplicate columns.
            ok = p.fan_ok = (p.groups_by_opp == pb.groups_by_opp
                             and p.dups_of_rep == pb.dups_of_rep
                             and len(p.profile_list) == len(pb.profile_list)
                             and p.opp_cache is pb.opp_cache
                             and len(p.shield_scenarios)
                             == len(pb.shield_scenarios))
        _dense_scatter(p, keys, sc, en, fan if ok else None)
        p.n_sims += chunk_sims
        return None
    pair_res, pair_en, pair_met = (
        {k: list(v) for k, v in d.items()} for d in base_res[:3])
    for k, si, sc, en, mt in cells:
        pair_res[k][si] = sc
        pair_en[k][si] = en
        if pair_met:
            pair_met[k][si] = mt
    return _sweep_merge(p, (pair_res, pair_en, pair_met, chunk_sims))


def _sweep_merge(p, chunk_result):
    """Merge one chunk of the pool's pair results into ``p``, fanning each
    representative's scores out to every profile in its signature group, as
    the chunk arrives: the parent does this while the workers are still
    simming instead of after the pool. Energy is always present (the worker
    always returns it); ``_sweep_finish`` passes it to the caller only
    when capture_energy is true.

    Without capture_metrics the cells go into dense per-profile planes
    instead (``_sweep_merge_dense``); ``_sweep_finish_dense`` builds the
    return value from them."""
    if not p.capture_metrics:
        return _sweep_merge_dense(p, chunk_result)
    pair_res, pair_en, pair_met, chunk_sims = chunk_result
    profile_per_opp = p.profile_per_opp
    profile_energy_per_opp = p.profile_energy_per_opp
    # profile_metrics_per_opp[pk][(si, oi)] = (won, hp, max_hp, shields),
    # in _METRIC_NAMES order. Only populated when capture_metrics.
    profile_metrics_per_opp = p.profile_metrics_per_opp
    rep_members = p.rep_members
    if rep_members is None:
        # Built once the first chunk is back, so the workers are busy
        # meanwhile. Each profile's dicts are pre-created with every simmed
        # (si, oi) key in the order a post-pool fan-out would insert them
        # (profiles in first-occurrence order over groups_by_opp; keys
        # oi-major in missing_ois order, then si), so filling in
        # chunk-arrival order leaves every dict's key order unchanged.
        profile_list = p.profile_list
        groups_by_opp = p.groups_by_opp
        rep_members = p.rep_members = {}
        pk_order = {}
        for oi, groups in groups_by_opp.items():
            for rep_pos, members in groups:
                pks = [profile_list[pos][0] for pos in members]
                rep_members[(profile_list[rep_pos][0], oi)] = pks
                for pk in pks:
                    pk_order[pk] = None
        skel_keys = [(si, oi) for oi in p.missing_ois
                     for si in range(len(p.shield_scenarios))]
        for pk in pk_order:
            profile_per_opp[pk] = dict.fromkeys(skel_keys)
            profile_energy_per_opp[pk] = dict.fromkeys(skel_keys)
            if p.capture_metrics:
                profile_metrics_per_opp[pk] = dict.fromkeys(skel_keys)
    dups_of_rep = p.dups_of_rep
    for rep_key, scores in pair_res.items():
        rep_oi = rep_key[1]
        energies = pair_en[rep_key]
        metrics = pair_met.get(rep_key)
        # The representative's column, then its opponent-dedup duplicates.
        col_ois = [rep_oi] + dups_of_rep.get(rep_oi, [])
        for pk in rep_members[rep_key]:
            per_opp = profile_per_opp[pk]
            e_per_opp = profile_energy_per_opp[pk]
            m_per_opp = (profile_metrics_per_opp[pk]
                         if metrics is not None else None)
            for oi in col_ois:
                for si, sc in enumerate(scores):
                    per_opp[(si, oi)] = sc
                for si, en in enumerate(energies):
                    e_per_opp[(si, oi)] = en
                if m_per_opp is not None:
                    for si, mt in enumerate(metrics):
                        m_per_opp[(si, oi)] = mt
    if p.memo_keys:
        p.rep_scores.update(pair_res)
        p.rep_energy.update(pair_en)
    p.n_sims += chunk_sims


def _dense_planes(p):
    """``p``'s dense cell planes, made on first use: score (float64) and
    energy (int64) per (profile row, opponent, scenario), and which
    (profile row, opponent) cells a pool result filled. A profile's row is
    its position in ``p.profile_list`` (``profile_to_indices`` order)."""
    if p.planes is None:
        import numpy as _np
        shape = (len(p.profile_list), len(p.opp_cache),
                 len(p.shield_scenarios))
        p.planes = (_np.zeros(shape, dtype=_np.float64),
                    _np.zeros(shape, dtype=_np.int64),
                    _np.zeros(shape[:2], dtype=bool))
    return p.planes


def _sweep_merge_dense(p, chunk_result):
    """``_sweep_merge`` without capture_metrics: each representative's row
    goes to every member of its signature group, in its own column and its
    opponent-dedup duplicates, in the planes of ``_dense_planes``, with one
    numpy assignment per chunk."""
    import numpy as _np
    pair_res, pair_en, _pair_met, chunk_sims = chunk_result
    keys = list(pair_res)
    sc = en = None
    if keys:
        sc = _np.array([pair_res[k] for k in keys])
        en = _np.array([pair_en[k] for k in keys])
        # The per-IV results give simmed cells their Python int type
        # (_sweep_finish_dense); a pool result is always ints.
        if sc.dtype.kind != 'i' or en.dtype.kind != 'i':
            raise TypeError("sweep: a pool result row is not all ints")
    fan = _dense_scatter(p, keys, sc, en)
    if p.memo_keys:
        p.rep_scores.update(pair_res)
        p.rep_energy.update(pair_en)
    p.n_sims += chunk_sims
    return keys, sc, en, fan, p


def _dense_scatter(p, keys, sc, en, fan=None):
    """Write the rows ``sc`` / ``en`` (one per representative key in
    ``keys``) to every member of its signature group, in its own column
    and its opponent-dedup duplicates, in ``p``'s dense planes. ``fan`` is
    the ``(rows, src, ois)`` index arrays of an earlier call with the same
    keys on a prep with the same fan-out, or None to build them; returns
    the ones used."""
    import numpy as _np
    score, energy, simmed = _dense_planes(p)
    rep_members = p.rep_members
    if rep_members is None:
        profile_list = p.profile_list
        rep_members = p.rep_members = {
            (profile_list[rep_pos][0], oi): members
            for oi, groups in p.groups_by_opp.items()
            for rep_pos, members in groups}
    if keys:
        if fan is None:
            counts = [len(rep_members[k]) for k in keys]
            rows = _np.fromiter(
                (pos for k in keys for pos in rep_members[k]),
                dtype=_np.intp, count=sum(counts))
            src = _np.repeat(_np.arange(len(keys)), counts)
            ois = _np.repeat(_np.fromiter((k[1] for k in keys),
                                          dtype=_np.intp, count=len(keys)),
                             counts)
            fan = rows, src, ois
        rows, src, ois = fan
        sc = sc[src]
        en = en[src]
        score[rows, ois] = sc
        energy[rows, ois] = en
        simmed[rows, ois] = True
        dups_of_rep = p.dups_of_rep
        if dups_of_rep:
            for rep_oi in {k[1] for k in keys}:
                dups = dups_of_rep.get(rep_oi)
                if not dups:
                    continue
                sel = ois == rep_oi
                r_sel, sc_sel, en_sel = rows[sel], sc[sel], en[sel]
                for oi in dups:
                    score[r_sel, oi] = sc_sel
                    energy[r_sel, oi] = en_sel
                    simmed[r_sel, oi] = True
    return fan


def _sweep_finish_dense(p):
    """``_sweep_finish`` from the planes ``_sweep_merge_dense`` filled
    (without capture_metrics, unless every column is a cache hit): the same
    return value, the same cache columns and memo rows.

    Each per-IV ``per_opp`` dict keeps the old key order (the missing
    columns' (si, oi) keys oi-major in ``missing_ois`` order, then the hit
    columns' in ``cached_cols`` order) and value types (a simmed cell's
    score is a Python int, a hit or base-seeded one a float; energies are
    ints). ``avg_score`` is the exact sum of the cells over their count:
    integer-valued cells sum exactly in any order; otherwise the builtin
    sum runs over the cells in canonical (si, oi) order, as before. With
    ``want_results`` False, ``results`` is None."""
    import numpy as _np
    shield_scenarios = p.shield_scenarios
    capture_energy = p.capture_energy
    opp_cache = p.opp_cache
    iv_meta = p.iv_meta
    profile_to_indices = p.profile_to_indices
    sweep_cache = p.sweep_cache
    cached_cols = p.cached_cols or {}
    missing_ois = list(p.missing_ois)
    n_sc = len(shield_scenarios)
    n_opp = len(opp_cache)
    score, energy, simmed = _dense_planes(p)
    n_rows = score.shape[0]
    first = _np.fromiter((idxs[0] for idxs in profile_to_indices.values()),
                         dtype=_np.intp, count=n_rows)

    # Missing cells no simmed group covered: base-seeded (iv_sweep's
    # base_max_level) from the column cached at that cap, at the profile's
    # first IV.
    holes = ~simmed[:, missing_ois]
    if holes.any():
        if p.base_cols is None:
            bad = holes
        else:
            moved = _np.fromiter((pk in p.moved_pks
                                  for pk in profile_to_indices),
                                 dtype=bool, count=n_rows)
            bad = holes & moved[:, None]
        if bad.any():
            r, j = _np.argwhere(bad)[0]
            raise RuntimeError(
                f"base-seeded sweep: profile {p.profile_list[r][0]} moves "
                f"but its cell (0, {missing_ois[j]}) was not simmed")
        for j, oi in enumerate(missing_ois):
            rr = _np.flatnonzero(holes[:, j])
            if rr.size:
                planes = p.base_cols[oi]
                score[rr, oi] = planes['score'][first[rr]]
                energy[rr, oi] = planes['energy'][first[rr]]

    # Cache-hit columns: every IV of a profile fights the same battles, so
    # the profile's first IV reads the stored per-IV column exactly.
    for oi, planes in cached_cols.items():
        score[:, oi] = planes['score'][first]
        energy[:, oi] = planes['energy'][first]

    # Each IV's profile row, in iv_meta order.
    iv_rows = _np.empty(len(iv_meta), dtype=_np.intp)
    for r, idxs in enumerate(profile_to_indices.values()):
        iv_rows[idxs] = r

    # Persist freshly simmed columns (expanded to per-IV order).
    if sweep_cache is not None and missing_ois:
        import sweep_cache as swc
        all_idx = _np.fromiter(
            (i for idxs in profile_to_indices.values() for i in idxs),
            dtype=_np.intp)
        all_rows = iv_rows[all_idx]
        for oi in missing_ois:
            opp = opp_cache[oi]
            score_col = _np.empty((p.n_ivs_total, n_sc), dtype=_np.float64)
            energy_col = _np.empty((p.n_ivs_total, n_sc), dtype=_np.float64)
            score_col[all_idx] = score[all_rows, oi]
            energy_col[all_idx] = energy[all_rows, oi]
            sweep_cache.put_column(
                swc.column_key_fields(
                    opp['species'], opp['shadow'],
                    opp['ivs'], opp['level'],
                    opp['fast_id'], opp['charged_ids'],
                    policy=swc.normalize_policy_for_pair(
                        p.policy_tier, p.species, opp['species'])),
                {'score': score_col, 'energy': energy_col})

    # Column memo: as _sweep_finish.
    if p.memo_keys:
        profile_list = p.profile_list
        for oi, mk in p.memo_keys.items():
            if oi in p.memo_rows:
                continue
            reps = [rep_pos for rep_pos, _m in p.groups_by_opp[oi]]
            keys = [(profile_list[rep_pos][0], oi) for rep_pos in reps]
            sc = _np.asarray([p.rep_scores[k] for k in keys])
            en = _np.asarray([p.rep_energy[k] for k in keys])
            if sc.dtype == _np.int64 and en.dtype == _np.int64:
                p.column_memo[mk] = (_np.asarray(reps, dtype=_np.int32),
                                    sc.astype(_np.int32),
                                    en.astype(_np.int32))
        p.rep_scores = p.rep_energy = None

    canonical_meta = [(m['atk_iv'], m['def_iv'], m['sta_iv'],
                       m['level'], m['cp'], m['atk'], m['def_'], m['hp'])
                      for m in iv_meta]
    # Canonical order: per IV, si-major then oi. round() is half-to-even,
    # as np.rint; energies are ints.
    canon_sc = score.transpose(0, 2, 1)
    canonical_scores = _np.rint(canon_sc[iv_rows]).astype(
        _np.int64).ravel().tolist()
    canonical_energy = (energy.transpose(0, 2, 1)[iv_rows].ravel().tolist()
                        if capture_energy else None)
    if not p.want_results:
        return None, p.n_sims, canonical_scores, canonical_meta, \
            canonical_energy

    # Per-profile dicts, built from the planes: old key order and types.
    cols = missing_ois + list(cached_cols)
    keys = [(si, oi) for oi in cols for si in range(n_sc)]
    sub = score[:, cols]
    obj = sub.astype(object)
    sim_cells = simmed[:, cols]
    obj[sim_cells] = sub[sim_cells].astype(_np.int64).astype(object)
    sc_rows = obj.reshape(n_rows, -1).tolist()
    per_opp_by_row = [dict(zip(keys, row)) for row in sc_rows]
    if capture_energy:
        en_rows = energy[:, cols].reshape(n_rows, -1).tolist()
        en_by_row = [dict(zip(keys, row)) for row in en_rows]
    count = len(keys)
    if count != n_sc * n_opp:
        raise RuntimeError("sweep: a column is neither simmed nor a hit")
    if _np.array_equal(score, _np.rint(score)):
        totals = score.sum(axis=(1, 2)).tolist()
    else:
        canon_obj = _np.empty((n_rows, n_opp, n_sc), dtype=object)
        canon_obj[:, cols] = obj
        totals = [sum(row) for row in
                  canon_obj.transpose(0, 2, 1).reshape(n_rows, -1).tolist()]
    avg_by_row = [t / count if count else 0 for t in totals]

    results = []
    for idx, meta in enumerate(iv_meta):
        row = iv_rows[idx]
        result = dict(meta)
        result['avg_score'] = avg_by_row[row]
        result['per_opp'] = per_opp_by_row[row]
        if capture_energy:
            result['per_opp_energy'] = en_by_row[row]
        results.append(result)

    results.sort(key=lambda r: r['avg_score'], reverse=True)
    for i, r in enumerate(results):
        r['battle_rank'] = i + 1
    # As _sweep_finish (iv_rank's convention).
    by_sp = sorted(results,
                   key=lambda r: (r['stat_product'],
                                  r['atk_iv'] + r['def_iv'] + r['sta_iv'],
                                  -r['atk_iv'], -r['def_iv'], -r['sta_iv']),
                   reverse=True)
    for i, r in enumerate(by_sp):
        r['sp_rank'] = i + 1
    return results, p.n_sims, canonical_scores, canonical_meta, \
        canonical_energy


def _sweep_finish(p):
    """``iv_sweep``'s parent-side tail, after every chunk of the pool's
    results went through ``_sweep_merge``: its return value."""
    if not p.capture_metrics and not (
            p.cached_cols and not p.missing_ois and p.base_cols is None
            and len(p.cached_cols) == len(p.opp_cache)):
        return _sweep_finish_dense(p)
    species = p.species
    shield_scenarios = p.shield_scenarios
    capture_energy = p.capture_energy
    capture_metrics = p.capture_metrics
    policy_tier = p.policy_tier
    opp_cache = p.opp_cache
    iv_meta = p.iv_meta
    focal_per_iv = p.focal_per_iv
    profile_to_indices = p.profile_to_indices
    n_ivs_total = p.n_ivs_total
    sweep_cache = p.sweep_cache
    cached_cols = p.cached_cols
    missing_ois = p.missing_ois

    profile_per_opp = p.profile_per_opp
    profile_energy_per_opp = p.profile_energy_per_opp
    profile_metrics_per_opp = p.profile_metrics_per_opp
    n_sims = p.n_sims

    # Base-seeded columns (iv_sweep's base_max_level): every cell of a
    # missing column that no simmed group covered belongs to a profile whose
    # IVs do not move, and is read from the base cap's column at the
    # profile's first IV (_seed_from_base checked it fights the same
    # battle). Keys go in the order _sweep_merge's skeleton uses, so the
    # column written below is the whole IV grid, as a full sweep's.
    if p.base_cols is not None:
        n_sc = len(shield_scenarios)
        skel_keys = [(si, oi) for oi in missing_ois for si in range(n_sc)]
        for pk, idxs in profile_to_indices.items():
            per_opp = profile_per_opp.get(pk)
            if per_opp is None:
                per_opp = profile_per_opp[pk] = dict.fromkeys(skel_keys)
                profile_energy_per_opp[pk] = dict.fromkeys(skel_keys)
            e_per_opp = profile_energy_per_opp[pk]
            for si, oi in skel_keys:
                if per_opp[(si, oi)] is None:
                    if pk in p.moved_pks:
                        raise RuntimeError(
                            f"base-seeded sweep: profile {pk} moves but its "
                            f"cell ({si}, {oi}) was not simmed")
                    planes = p.base_cols[oi]
                    per_opp[(si, oi)] = float(planes['score'][idxs[0], si])
                    e_per_opp[(si, oi)] = int(planes['energy'][idxs[0], si])

    # Fill cache-hit columns: all IVs in a profile share effective
    # stats, hence identical battles, so the profile's first IV index
    # reads the stored per-IV column exactly.
    iv_idx_by_profile = None
    # All-hit fast path: when every column is a cache hit (nothing simmed
    # or base-seeded), read the planes at the representative
    # rows with numpy once. The dicts get the same keys in the same order
    # and the same Python float / int values as the per-cell loop below;
    # ``hit_canon`` keeps each profile's cells in canonical (si, oi) order
    # for avg_score and the canonical lists further down.
    hit_canon = None
    if (cached_cols and not missing_ois and p.base_cols is None
            and not profile_per_opp
            and len(cached_cols) == len(opp_cache)):
        import numpy as _np
        n_sc = len(shield_scenarios)
        pks = list(profile_to_indices)
        rep_rows = _np.array([idxs[0] for idxs in profile_to_indices.values()],
                             dtype=_np.intp)
        hit_ois = list(cached_cols)
        sc = {oi: _np.asarray(cached_cols[oi]['score'][rep_rows],
                              dtype=_np.float64) for oi in hit_ois}
        en = {oi: _np.asarray(cached_cols[oi]['energy'][rep_rows]
                              ).astype(_np.int64) for oi in hit_ois}
        # A caller that discards ``results`` (want_results=False) needs
        # none of the per-profile dicts: only the canonical planes below.
        if p.want_results:
            hit_keys = [(si, oi) for oi in hit_ois for si in range(n_sc)]
            sc_rows = _np.concatenate([sc[oi] for oi in hit_ois],
                                      axis=1).tolist()
            en_rows = _np.concatenate([en[oi] for oi in hit_ois],
                                      axis=1).tolist()
            m_rows = None
            if capture_metrics:
                m_rows = _np.concatenate(
                    [_np.stack([_np.asarray(cached_cols[oi][m][rep_rows]
                                            ).astype(_np.int64)
                                for m in _METRIC_NAMES], axis=-1)
                     for oi in hit_ois], axis=1).tolist()
            for r, pk in enumerate(pks):
                profile_per_opp[pk] = dict(zip(hit_keys, sc_rows[r]))
                profile_energy_per_opp[pk] = dict(zip(hit_keys, en_rows[r]))
                if capture_metrics:
                    profile_metrics_per_opp[pk] = dict(
                        zip(hit_keys, map(tuple, m_rows[r])))
        n_opp = len(opp_cache)
        sc_canon = _np.stack([sc[oi] for oi in range(n_opp)],
                             axis=2).reshape(len(pks), n_sc * n_opp)
        en_canon = _np.stack([en[oi] for oi in range(n_opp)],
                             axis=2).reshape(len(pks), n_sc * n_opp)
        hit_canon = ({pk: r for r, pk in enumerate(pks)},
                     sc_canon.tolist() if p.want_results else None,
                     sc_canon, en_canon)
    elif cached_cols:
        iv_idx_by_profile = {pk: idxs[0]
                             for pk, idxs in profile_to_indices.items()}
        for oi, planes in cached_cols.items():
            score_col = planes['score']
            energy_col = planes['energy']
            metric_cols = ([planes[m] for m in _METRIC_NAMES]
                           if capture_metrics else None)
            for pk, rep_idx in iv_idx_by_profile.items():
                per_opp = profile_per_opp.setdefault(pk, {})
                e_per_opp = profile_energy_per_opp.setdefault(pk, {})
                m_per_opp = (profile_metrics_per_opp.setdefault(pk, {})
                             if capture_metrics else None)
                for si in range(len(shield_scenarios)):
                    per_opp[(si, oi)] = float(score_col[rep_idx, si])
                    e_per_opp[(si, oi)] = int(energy_col[rep_idx, si])
                    if m_per_opp is not None:
                        m_per_opp[(si, oi)] = tuple(
                            int(mc[rep_idx, si]) for mc in metric_cols)

    # Persist freshly simmed columns (expanded to per-IV order): score +
    # energy planes always, plus the metric planes when captured.
    if sweep_cache is not None and missing_ois:
        import numpy as _np
        import sweep_cache as swc
        n_sc = len(shield_scenarios)
        for oi in missing_ois:
            opp = opp_cache[oi]
            score_col = _np.empty((n_ivs_total, n_sc), dtype=_np.float64)
            energy_col = _np.empty((n_ivs_total, n_sc), dtype=_np.float64)
            metric_planes = ({m: _np.empty((n_ivs_total, n_sc),
                                           dtype=_np.float64)
                              for m in _METRIC_NAMES} if capture_metrics
                             else {})
            for pk, idxs in profile_to_indices.items():
                score_col[idxs, :] = [profile_per_opp[pk][(si, oi)]
                                      for si in range(n_sc)]
                energy_col[idxs, :] = [profile_energy_per_opp[pk][(si, oi)]
                                       for si in range(n_sc)]
                for mi, m in enumerate(_METRIC_NAMES):
                    if capture_metrics:
                        metric_planes[m][idxs, :] = [
                            profile_metrics_per_opp[pk][(si, oi)][mi]
                            for si in range(n_sc)]
            sweep_cache.put_column(
                swc.column_key_fields(
                    opp['species'], opp['shadow'],
                    opp['ivs'], opp['level'],
                    opp['fast_id'], opp['charged_ids'],
                    policy=swc.normalize_policy_for_pair(
                        policy_tier, species, opp['species'])),
                {'score': score_col, 'energy': energy_col, **metric_planes})

    # Column memo: keep each freshly simmed column's representative rows,
    # in groups_by_opp order, when every value is a Python int (so a later
    # hit returns the very same values and types).
    if p.memo_keys:
        import numpy as _np
        profile_list = p.profile_list
        for oi, mk in p.memo_keys.items():
            if oi in p.memo_rows:
                continue
            reps = [rep_pos for rep_pos, _m in p.groups_by_opp[oi]]
            keys = [(profile_list[rep_pos][0], oi) for rep_pos in reps]
            sc = _np.asarray([p.rep_scores[k] for k in keys])
            en = _np.asarray([p.rep_energy[k] for k in keys])
            # An integer dtype means every value was an int (a float, a
            # numpy scalar of another kind or a bool-only row would not be).
            if sc.dtype == _np.int64 and en.dtype == _np.int64:
                p.column_memo[mk] = (_np.asarray(reps, dtype=_np.int32),
                                    sc.astype(_np.int32),
                                    en.astype(_np.int32))
        p.rep_scores = p.rep_energy = None

    if hit_canon is not None and not p.want_results and iv_meta:
        # All hits and the caller discards ``results``: the canonical lists
        # the loops below would build, straight from the planes. Each IV
        # reads its profile's row (the profile keys are the ones the loop
        # below looks up; profile_to_indices was grouped from iv_meta).
        rows = _np.empty(len(iv_meta), dtype=_np.intp)
        for r, idxs in enumerate(profile_to_indices.values()):
            rows[idxs] = r
        canonical_meta = [(m['atk_iv'], m['def_iv'], m['sta_iv'],
                           m['level'], m['cp'], m['atk'], m['def_'], m['hp'])
                          for m in iv_meta]
        canonical_scores = _np.rint(hit_canon[2][rows]).astype(
            _np.int64).ravel().tolist()
        canonical_energy = (hit_canon[3][rows].ravel().tolist()
                            if capture_energy else None)
        return None, n_sims, canonical_scores, canonical_meta, canonical_energy

    # Build per-IV results by expanding profile sims to all matching IVs.
    # The list is built in canonical iteration order (matches iv_meta order).
    n_scenarios = len(shield_scenarios)
    n_opponents = len(opp_cache)
    results = []
    iv_rows = [] if hit_canon is not None else None
    avg_by_row = {}
    for idx, meta in enumerate(iv_meta):
        pk = _stat_profile_key(meta, per_iv=focal_per_iv)
        per_opp = profile_per_opp[pk]
        # Compute avg_score for this IV (same for all IVs sharing the
        # profile). Sum in canonical (si, oi) order, not dict insertion
        # order: with the sweep cache, insertion order depends on which
        # columns were hits, and float accumulation order must not.
        if hit_canon is not None:
            # The same builtin sum over the same values in the same order,
            # once per profile.
            row = hit_canon[0][pk]
            iv_rows.append(row)
            avg_score = avg_by_row.get(row)
            if avg_score is None:
                count = len(per_opp)
                avg_score = avg_by_row[row] = (
                    sum(hit_canon[1][row]) / count if count else 0)
        else:
            total_score = sum(per_opp[(si, oi)]
                              for si in range(n_scenarios)
                              for oi in range(n_opponents))
            count = len(per_opp)
            avg_score = total_score / count if count else 0
        result = dict(meta)  # copy a, d, s, level, cp, atk, def_, hp, stat_product
        result['avg_score'] = avg_score
        result['per_opp'] = per_opp
        if capture_energy:
            result['per_opp_energy'] = profile_energy_per_opp[pk]
        if capture_metrics:
            # Split the (won, hp, max_hp, shields) tuples into one per_opp_<m>
            # dict per metric, so the ML grid-views index each field directly.
            m_per_opp = profile_metrics_per_opp[pk]
            for mi, m in enumerate(_METRIC_NAMES):
                result['per_opp_' + m] = {k: v[mi] for k, v in m_per_opp.items()}
        results.append(result)

    # Build canonical-order score array (in iv_meta order, same as results list)
    canonical_scores = []
    canonical_energy = [] if capture_energy else None
    canonical_meta = []  # [(a,d,s, lv, cp, atk, def_, hp), ...]
    for r in results:
        canonical_meta.append((
            r['atk_iv'], r['def_iv'], r['sta_iv'],
            r['level'], r['cp'],
            r['atk'], r['def_'], r['hp'],
        ))
        if hit_canon is not None:
            continue
        for si in range(n_scenarios):
            for oi in range(n_opponents):
                canonical_scores.append(round(r['per_opp'][(si, oi)]))
                if capture_energy:
                    canonical_energy.append(round(r['per_opp_energy'][(si, oi)]))
    if hit_canon is not None and results:
        # round() is half-to-even, as np.rint; energies are already ints.
        rows = _np.asarray(iv_rows, dtype=_np.intp)
        canonical_scores = _np.rint(hit_canon[2][rows]).astype(
            _np.int64).ravel().tolist()
        if capture_energy:
            canonical_energy = hit_canon[3][rows].ravel().tolist()

    # Now sort and rank
    results.sort(key=lambda r: r['avg_score'], reverse=True)
    for i, r in enumerate(results):
        r['battle_rank'] = i + 1

    # Same rank convention as gopvpsim.pokemon.iv_rank / deep_dive's
    # sp_rank_array: unrounded stat product descending, IV sum descending
    # as the tiebreak (PvPoke's convention). Feeds the CLI summary table.
    # The trailing -a/-d/-s components settle FULL ties (identical stat
    # product AND IV sum, which are common) in ascending a/d/s order, i.e.
    # iv_rank's enumeration order -- without them the ranks of tied rows
    # would inherit the avg_score sort applied just above.
    by_sp = sorted(results,
                   key=lambda r: (r['stat_product'],
                                  r['atk_iv'] + r['def_iv'] + r['sta_iv'],
                                  -r['atk_iv'], -r['def_iv'], -r['sta_iv']),
                   reverse=True)
    for i, r in enumerate(by_sp):
        r['sp_rank'] = i + 1

    return results, n_sims, canonical_scores, canonical_meta, canonical_energy
