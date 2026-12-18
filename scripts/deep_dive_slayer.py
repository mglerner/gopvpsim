"""Mirror-slayer iteration and slayer archetype classification.

Iterative slayer discovery: repeatedly simulate the focal species against
its own top meta picks, converging on a mirror opponent population. The
population's role is to supply per-IV mirror performance and the CMP%
denominator — the first-class outputs are the two slayer archetypes built
by ``build_slayer_archetypes`` (Anchors-First and CMP-First), which are
closed-form over the anchor resolver and need no extra sims.
"""
import multiprocessing
import os
import sys

from gopvpsim.pokemon import (
    Pokemon, best_level, CPM,
    LEAGUE_CAPS, LEAGUE_MAX_LEVEL, get_pokemon_entry,
)
from gopvpsim.moves import get_moves, type_effectiveness
from gopvpsim.data import load_rankings, get_default_moveset
from gopvpsim.moves import parse_types
from gopvpsim.battle import simulate, pvpoke_simulate_shield
from gopvpsim.anchors import resolve_anchors, tag_iv, ResolvedAnchor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_dive_logging import get_logger, worker_log_setup
# The (focal, opponent) pair construction is shared with the sweep worker
# (D10) -- see build_battle_pair. The two workers stay separate: they
# iterate different grids.
from gopvpsim.formchange import build_form_change_state
from deep_dive_lib.sweep import (BattleSide, build_battle_pair,
                                 pool_imap_unordered, tier_policies)

logger = get_logger()


# Injected by deep_dive.py after import (defined there, used here).
compute_iv_metadata = None

# Shared worker state for multiprocessing pool
_worker_state = {}


def discover_slayer_thresholds(results, opponent_idx, n_scenarios):
    """
    Discover IV thresholds optimized to beat a specific opponent.

    Ranks each IV by the number of shield scenarios it WINS (score > 500;
    500 = tie, not a win)
    against the target opponent, breaking ties by average score. This
    surfaces "slayer" tiers — IVs that flip the most matchups in their
    favor against a specific opponent.

    Returns (thresholds_dict, slayer_results) where slayer_results is the
    list of (wins, avg_score, result) tuples sorted by win count desc.
    Threshold = minimum stat values among IVs that achieve the top win count.
    Only stats meaningfully separate the winners from losers are reported.
    """
    if not results or len(results) < 50:
        import logging
        logging.getLogger('deep_dive').debug(
            f'discover_slayer_thresholds: only '
            f'{len(results) if results else 0} results (<50); '
            f'skipping threshold discovery')
        return {}, []

    # Score each IV by win count + avg score vs the target opponent
    scored = []
    for r in results:
        po = r.get('per_opp', {})
        scen_scores = [po.get((si, opponent_idx), 0) for si in range(n_scenarios)]
        wins = sum(1 for s in scen_scores if s > 500)  # 500 = tie
        avg = sum(scen_scores) / n_scenarios if n_scenarios else 0
        scored.append((wins, avg, r))
    scored.sort(key=lambda x: (-x[0], -x[1]))

    if not scored:
        return {}, []

    max_wins = scored[0][0]
    if max_wins == 0:
        # Can't beat this opponent at all
        return {}, scored

    # All IVs that achieve the maximum win count
    winners = [r for w, _, r in scored if w == max_wins]
    losers = [r for w, _, r in scored if w < max_wins]

    if not winners or not losers:
        # Either everyone or no one wins — no meaningful threshold
        return {}, scored

    # For each stat, find the range that separates winners from losers
    win_atk = sorted(r['atk'] for r in winners)
    win_def = sorted(r['def_'] for r in winners)
    win_hp = sorted(r['hp'] for r in winners)
    lose_atk_max = max(r['atk'] for r in losers)
    lose_def_max = max(r['def_'] for r in losers)
    lose_hp_max = max(r['hp'] for r in losers)

    # The most useful threshold is the MINIMUM stat among winners — that's the
    # "you need at least this much" requirement. But we only want to report
    # a stat if losers also exist with HIGHER values (meaning the stat alone
    # doesn't determine the win — but it's still a necessary floor).
    # A stat is "discriminating" if winners have a higher minimum than the
    # population median.
    n_results = len(results)
    pop_atk_med = sorted(r['atk'] for r in results)[n_results // 2]
    pop_def_med = sorted(r['def_'] for r in results)[n_results // 2]
    pop_hp_med = sorted(r['hp'] for r in results)[n_results // 2]

    win_atk_min = win_atk[0]
    win_def_min = win_def[0]
    win_hp_min = win_hp[0]

    thresh = {'attack': 0, 'defense': 0, 'stamina': 0}
    # Report stat thresholds where the winner minimum is meaningfully above
    # the population median (so it's actually a constraint).
    if win_atk_min > pop_atk_med * 1.005:
        thresh['attack'] = round(win_atk_min, 2)
    if win_def_min > pop_def_med * 1.005:
        thresh['defense'] = round(win_def_min, 2)
    if win_hp_min > pop_hp_med:
        thresh['stamina'] = int(win_hp_min)

    return thresh, scored


# ---------------------------------------------------------------------------
# Iterative slayer discovery (mirror match Nash-style iteration)
# ---------------------------------------------------------------------------

# The turn-resolution model a caller that names none gets. It must track
# ``gopvpsim.battle.simulate``'s own default, which went 'legacy' -> 'new'
# on 2026-09-09 (7e6a82b) while these three defaults stayed behind. Every
# product caller (deep_dive.py's two --mirror-slayer sites) passes
# ``args.mechanics`` explicitly and always has, so nothing shipped ran on
# the wrong clock -- but a caller that omitted it got a legacy mirror while
# every sim beside it ran on the new one, which is how
# ``test_slayer_worker_matches_from_pokemon_mirror`` came to compare a
# legacy worker against a new-clock reference and pass on coincidence.
# Pinned to battle.simulate's own default by
# tests/test_dive_worker_form_change.py::
# test_the_slayer_default_mechanics_tracks_the_engine.
SLAYER_DEFAULT_MECHANICS = 'new'

# Worker state for slayer iteration multiprocessing
_slayer_state = {}


def slayer_worker_init(species, focal_types,
                         max_cp, shadow, fm_template, cms_template,
                         shield_scenarios, log_path=None, verbose=False,
                         focal_mon=None, mechanics=SLAYER_DEFAULT_MECHANICS,
                         policy_tier='pvpoke'):
    worker_log_setup(log_path, verbose=verbose)
    _slayer_state['species'] = species
    _slayer_state['focal_types'] = focal_types
    _slayer_state['max_cp'] = max_cp
    _slayer_state['shadow'] = shadow
    _slayer_state['fm_template'] = fm_template
    _slayer_state['cms_template'] = cms_template
    _slayer_state['shield_scenarios'] = shield_scenarios
    _slayer_state['focal_mon'] = focal_mon
    _slayer_state['mechanics'] = mechanics
    # The mirror's policy tier ('pvpoke' or 'pogodives'): the tier's policy
    # on BOTH seats (sweep.tier_policies), like the dive's analysis sweep.
    _slayer_state['policy_tier'] = policy_tier


def slayer_iter_worker(args):
    """
    Process a chunk of focal stat profiles against a list of opponent IVs.
    Returns dict of (profile_key, opp_iv_idx) -> tuple of scores.
    profile_key is a (atk, def_, hp) tuple. The parent expands these to
    all matching focal_idx values.
    """
    focal_profile_chunk, opponents = args
    # focal_profile_chunk: list of (profile_key, atk, def_, hp, a, d, s, lv)
    # opponents: list of (opp_iv_idx, (opp_atk, opp_def, opp_hp, a, d, s, lv))
    ws = _slayer_state
    species = ws['species']
    focal_types = ws['focal_types']
    fm_template = ws['fm_template']
    cms_template = ws['cms_template']
    shield_scenarios = ws['shield_scenarios']
    focal_mon = ws['focal_mon']
    league_cp = ws['max_cp']
    shadow = ws['shadow']
    mechanics = ws.get('mechanics', SLAYER_DEFAULT_MECHANICS)
    pol0, pol1 = tier_policies(ws.get('policy_tier', 'pvpoke'), True)

    results = {}
    for profile_key, atk_stat, def_stat, hp_stat, a_iv, d_iv, s_iv, lv in focal_profile_chunk:
        for opp_iv_idx, opp_data in opponents:
            opp_atk, opp_def, opp_hp, opp_a, opp_d, opp_s, opp_lv = opp_data
            scores = []
            # One BattlePokemon pair per (profile, opponent), reset between
            # scenarios — keeps the damage/DP caches warm across the
            # shield-scenario axis instead of rebuilding them per sim.
            # It is a MIRROR: both sides are the focal species/moveset, so
            # the two BattleSides differ only in stats/IVs/level.
            bp0, bp1 = build_battle_pair(
                BattleSide(species, focal_types, atk_stat, def_stat, hp_stat,
                           shadow, fm_template, cms_template,
                           focal_mon, (a_iv, d_iv, s_iv), lv),
                BattleSide(species, focal_types, opp_atk, opp_def, opp_hp,
                           shadow, fm_template, cms_template,
                           focal_mon, (opp_a, opp_d, opp_s), opp_lv),
                league_cp)
            # The first scenario records the shield-independent opening;
            # the others start from it (simulate's `opening`).
            opening = {}
            for s_focal, s_opp in shield_scenarios:
                bp0.reset_for_battle(s_focal, opponent=bp1)
                bp1.reset_for_battle(s_opp, opponent=bp0)
                res = simulate(bp0, bp1,
                               charged_policy_0=pol0,
                               charged_policy_1=pol1,
                               mechanics=mechanics,
                               opening=opening)
                scores.append(round(res.pvpoke_score(0)))
            results[(profile_key, opp_iv_idx)] = tuple(scores)
    return results


def build_focal_meta(species, league, shadow, iv_floor=None,
                     focal_max_level=None):
    """Compute (atk, def, hp, iv_idx) for all valid focal IVs.

    Returns (iv_to_idx, iv_meta_tuples) where iv_meta_tuples is a list of
    (a, d, s, atk, def, hp, level). Thin wrapper around compute_iv_metadata
    for backwards compatibility with the slayer iteration code. ``iv_floor``
    is passed through to prune the focal IV space. ``focal_max_level`` raises
    the level cap (best-buddy/L51); since BOTH mirror sides are built from this
    meta, it lifts the whole cohort to the best-buddy level for a like-for-like
    best-buddy mirror.
    """
    iv_meta_dicts = compute_iv_metadata(species, league, shadow=shadow,
                                        iv_floor=iv_floor,
                                        focal_max_level=focal_max_level)
    iv_to_idx = {}
    iv_meta = []
    for idx, m in enumerate(iv_meta_dicts):
        iv_to_idx[(m['atk_iv'], m['def_iv'], m['sta_iv'])] = idx
        iv_meta.append((m['atk_iv'], m['def_iv'], m['sta_iv'],
                        m['atk'], m['def_'], m['hp'], m['level']))
    return iv_to_idx, iv_meta


def _cut_pool(focal_scores, top_per_round):
    """Cut a sorted focal_scores list to the round pool.

    Takes the top ``top_per_round`` rows and extends only through rows that
    EXACTLY tie the cutoff row's (frac_wins, avg_score) key. With the graded
    metric, exact ties are rare, so the pool cap holds — unlike the old
    keep-all-at-cutoff-win-count rule, which kept thousands of integer-tied
    rows and made Round 1 cost ~80% of a dive's sim budget.
    """
    if len(focal_scores) <= top_per_round:
        return list(focal_scores)
    cut = focal_scores[top_per_round - 1]
    cut_key = (cut['frac_wins'], cut['avg_score'])
    top = focal_scores[:top_per_round]
    for r in focal_scores[top_per_round:]:
        if (r['frac_wins'], r['avg_score']) != cut_key:
            break  # sorted input — ties with the cutoff row are contiguous
        top.append(r)
    return top


def iterative_slayer_discovery(species, league, shadow, fast_id, charged_ids,
                                shield_scenarios, initial_opp_iv,
                                max_rounds=4, top_per_round=10, cache=None,
                                metric='all', iv_floor=None,
                                log_path=None, verbose=False,
                                reserve_cpus=0, focal_max_level=None,
                                mechanics=SLAYER_DEFAULT_MECHANICS,
                                seed=None, policy_tier='pvpoke',
                                signature_dedup=True):
    """
    Iterative slayer discovery: find IVs that beat the mirror match through
    Nash-style iteration.

    Round 0: test all 4096 focal IVs vs the initial opponent (e.g. PvPoke
             default). Find the top N by win count.
    Round k: test all 4096 focal IVs vs the previous round's top N opponents.
             Find the new top N by total wins across all current opponents.
    Stop when: top set converges, or max_rounds reached.

    Returns dict with:
        'history': list of per-round top sets (each is list of (focal_idx, total_wins, avg_score, atk, def, hp))
        'final': the final top set (list of dicts)
        'all_scores': dict keyed by (a, d, s) IV triple -> (total_wins,
                      frac_wins, avg_score, n_pairs) for EVERY focal IV,
                      scored against the last round's opponent population.
                      This is
                      the per-IV mirror-performance surface the archetype
                      builder and the winsMirror y-axis consume — the Nash
                      cohort's role is supplying this population, not being
                      the optimization target.
        'rounds_run': how many rounds executed
        'converged': bool
        'cache_stats': string from cache

    ``seed`` is None or ``(seed_data, seed_focal_max_level)``: the ``data``
    dict of a SlayerCache filled by an earlier call with the same species,
    moveset, shields, floor and mechanics but another ``focal_max_level``
    (the L50 pass, when this is the best-buddy L51 one). A (focal, opp) pair
    is served from it only when both sides' battle inputs (IVs, stats and
    level) are identical at the two caps, so it is the same deterministic
    battle; every other pair is simmed. The seed must come from a run on the
    same ``policy_tier``.

    ``policy_tier`` ('pvpoke' or 'pogodives') is the policy on both seats of
    every mirror battle (``sweep.tier_policies``); the dive passes its
    analysis tier. A disk ``cache`` must be keyed with the same tier
    (``slayer_cache.compute_cache_key(policy_tier=...)``).

    ``signature_dedup`` (default) sims one profile per battle-signature
    group against each opponent (deep_dive_signature, the sweep's dedup);
    False sims every profile, the reference the differential test compares
    against. Both store the same scores.
    """
    import multiprocessing
    import deep_dive_signature as sig
    # slayer_cache is in the same scripts/ directory
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from slayer_cache import SlayerCache

    iv_to_idx, iv_meta = build_focal_meta(species, league, shadow,
                                            iv_floor=iv_floor,
                                            focal_max_level=focal_max_level)
    n_focal = len(iv_meta)

    fast_moves_db, charged_moves_db = get_moves()
    fm_template = dict(fast_moves_db[fast_id])
    cms_template = [dict(charged_moves_db[cid]) for cid in charged_ids]

    # Index lookup, not a raw gm['pokemon'] scan: the synthetic variants
    # (data.SPECIES_VARIANTS, e.g. 'Minior (Core only)') live only in the
    # index (pokemon._all_entries), never in the gamemaster list.
    focal_mon = get_pokemon_entry(species)
    focal_types = parse_types(focal_mon)

    max_cp = LEAGUE_CAPS[league]

    if cache is None:
        cache = SlayerCache(disk=False)

    # Pre-compute focal profile groups: profile_key -> list of focal_idx values
    # IVs with identical (atk, def, hp) produce identical battles, so we only
    # need to sim one representative per profile and copy the result to the rest.
    # EXCEPT for form-change species: the alt form's stats depend on the raw
    # IVs + level (Blade-side whole-level rounding), so every IV spread sims
    # separately (measured cost 1.1-1.35x more profiles).
    form_per_iv = focal_mon.get('formChange') is not None

    def _profile_key(focal_idx):
        a_, d_, s_, at, df, hp, lv = iv_meta[focal_idx]
        pk = (round(at, 4), round(df, 4), int(hp))
        if form_per_iv:
            pk += (a_, d_, s_, lv)
        return pk

    # The sims, though, are keyed on the full form state: every input the
    # worker's battle reads from the IVs and level (each form's atk, def
    # and raw_atk, plus HP, which no form change recomputes). IVs sharing
    # it fight identical battles on both sides of the mirror, so one sim
    # serves them all. The per-IV _profile_key still names the next
    # round's opponents, so every score is the same as with per-IV sims.
    def _sim_key(meta):
        a_, d_, s_, at, df, hp, lv = meta
        raw = (focal_mon['baseStats']['atk'] + a_) * CPM[lv]
        fc = build_form_change_state(focal_mon, a_, d_, s_, lv, max_cp,
                                     shadow, fm_template, cms_template)
        forms = (tuple((f.atk, f.def_, f.raw_atk) for f in fc.forms)
                 if fc is not None else None)
        return (at, df, int(hp), raw, forms)

    if form_per_iv:
        sim_keys = [_sim_key(m) for m in iv_meta]

    focal_profile_to_ivs = {}  # profile_key -> [focal_idx, ...]
    focal_profile_data = {}    # profile_key -> (atk, def, hp, a, d, s, lv)
    for focal_idx in range(n_focal):
        a_, d_, s_, at, df, hp, lv = iv_meta[focal_idx]
        pk = sim_keys[focal_idx] if form_per_iv else _profile_key(focal_idx)
        focal_profile_to_ivs.setdefault(pk, []).append(focal_idx)
        if pk not in focal_profile_data:
            focal_profile_data[pk] = (at, df, hp, a_, d_, s_, lv)
    n_unique_profiles = len(focal_profile_data)
    profile_keys = list(focal_profile_data)  # signature position -> key
    focal_side = None  # built on the first opponent that needs a grouping

    # Seed lookup (see ``seed`` above). seed_opp_ok[i]: IV i's meta is the
    # same at both caps (an opponent's battle inputs ARE its meta).
    # seed_profiles_ok: profiles whose representative's battle inputs equal
    # those of the seed run's representative for that IV, i.e. the value
    # the seed stored for (rep, opp) is this run's battle.
    seed_data = None
    if seed is not None:
        seed_data, seed_cap = seed
        _, seed_meta = build_focal_meta(species, league, shadow,
                                        iv_floor=iv_floor,
                                        focal_max_level=seed_cap)
        assert ([m[:3] for m in seed_meta] == [m[:3] for m in iv_meta]), \
            'seed and run enumerate different IV lists'
        seed_opp_ok = [seed_meta[i] == iv_meta[i] for i in range(n_focal)]
        if form_per_iv:
            # The full form-state key is exact, so the seed's value for
            # (rep, opp) is the battle of rep's form state at the seed cap.
            seed_profiles_ok = {
                pk for pk, ivs in focal_profile_to_ivs.items()
                if _sim_key(seed_meta[ivs[0]]) == pk}
        else:
            seed_rep = {}  # seed-cap profile key -> its representative
            seed_rep_of = []
            for i, (a_, d_, s_, at, df, hp, lv) in enumerate(seed_meta):
                k = (round(at, 4), round(df, 4), int(hp))
                seed_rep_of.append(seed_rep.setdefault(k, i))
            seed_profiles_ok = {
                pk for pk, ivs in focal_profile_to_ivs.items()
                if seed_meta[seed_rep_of[ivs[0]]] == iv_meta[ivs[0]]}

    # Round 0: initial opponent IV
    initial_iv = initial_opp_iv  # (a, d, s)
    if initial_iv not in iv_to_idx:
        # Initial opponent not in our IV list (shouldn't happen)
        return {'error': f'Initial opponent IV {initial_iv} not in valid IVs'}

    current_opponent_indices = [iv_to_idx[initial_iv]]
    history = []
    converged = False
    last_focal_scores = []

    import time as _time
    # (cores - reserve); the per-round Pool below further caps this by the
    # actual chunk count (~100, capped by len(profile_list)) so we never spawn
    # idle workers. --reserve-cpus leaves cores free. Was a literal 16 (a
    # vestigial cap that needlessly limited >16-core hosts).
    n_workers = max(1, multiprocessing.cpu_count() - reserve_cpus)
    total_round_sims = 0  # accumulated across rounds for an estimate

    for round_idx in range(max_rounds):
        round_start = _time.time()
        # Build opponent meta (atk, def, hp, a, d, s, lv) for current
        # round's opponents (IVs + level feed attach_form_change in the
        # worker; no-op for species without form changes)
        opp_data_list = []
        for opp_idx in current_opponent_indices:
            a, d, s, atk_, def_, hp_, lv = iv_meta[opp_idx]
            opp_data_list.append((opp_idx, (atk_, def_, hp_, a, d, s, lv)))

        # Determine which (focal, opp) pairs need sim (cache miss).
        # We dedup BOTH sides:
        # - Focals are deduped via focal_profile_to_ivs (same stats = same battle)
        # - Opponents are already deduped because the caller does dedup before
        #   passing current_opponent_indices.
        # For each (profile, opp) whose representative pair is missing, serve
        # it from the seed when that is the same battle, else sim it.
        # Form-change opponents: an opponent whose full form state matches an
        # earlier one this round is simmed through that one (its alias), and
        # the result is stored under both.
        # Signature dedup (deep_dive_signature, as in the Phase-2 sweep):
        # the profiles still missing against an opponent are grouped by
        # battle signature, only each group's first missing profile is
        # simmed, and its scores are stored for the group's other missing
        # profiles too. Only missing profiles join a group's fan-out, so a
        # stored pair is always either served by the paths above or simmed.
        opps_needing_sim = []
        profile_needs = {}  # profile_key -> [(opp_idx, opp_data), ...]
        # (simmed profile_key, simmed opp_idx) -> [(profile_key, opp_idx)]
        # whose IVs take that sim's scores; src_of inverts it per pair.
        targets = {}
        src_of = {}
        alias_of = {}  # form-state key -> first opponent this round
        n_seeded = 0
        for opp_idx, opp_data in opp_data_list:
            opp_seedable = seed_data is not None and seed_opp_ok[opp_idx]
            alias = (alias_of.setdefault(sim_keys[opp_idx], opp_idx)
                     if form_per_iv else opp_idx)
            missing = []
            for pk, ivs in focal_profile_to_ivs.items():
                rep = ivs[0]
                if (rep, opp_idx) in cache.data:
                    continue
                if opp_seedable and pk in seed_profiles_ok:
                    sv = seed_data.get((rep, opp_idx))
                    if sv is not None:
                        for focal_idx in ivs:
                            cache.put(focal_idx, opp_idx, sv)
                        n_seeded += 1
                        continue
                if alias != opp_idx:
                    # The alias came first: it is cached by now, or the
                    # sim serving its pair for this profile is queued.
                    av = cache.data.get((rep, alias))
                    if av is not None:
                        for focal_idx in ivs:
                            cache.put(focal_idx, opp_idx, av)
                    else:
                        targets[src_of[(pk, alias)]].append((pk, opp_idx))
                    continue
                missing.append(pk)
            if not missing:
                continue
            if signature_dedup and len(missing) > 1:
                if focal_side is None:
                    focal_side = sig.build_focal_side(
                        focal_mon, focal_types, fm_template, cms_template,
                        [(pk, *dat) for pk, dat in focal_profile_data.items()],
                        max_cp, shadow)
                a, d, s, atk_, def_, hp_, lv = iv_meta[opp_idx]
                groups = sig.signature_groups(focal_side, sig.build_opp_side(
                    {'mon': focal_mon, 'ivs': (a, d, s), 'level': lv,
                     'types': focal_types, 'fm': fm_template,
                     'cms': cms_template, 'atk': atk_, 'def_': def_,
                     'shadow': shadow}, max_cp))
                missing_set = set(missing)
                sim_groups = []
                for _rep_pos, members in groups:
                    ms = [profile_keys[p] for p in members
                          if profile_keys[p] in missing_set]
                    if ms:
                        sim_groups.append(ms)
            else:
                sim_groups = [[pk] for pk in missing]
            for ms in sim_groups:
                key = (ms[0], opp_idx)
                profile_needs.setdefault(ms[0], []).append((opp_idx, opp_data))
                targets[key] = [(pk, opp_idx) for pk in ms]
                for pk in ms:
                    src_of[(pk, opp_idx)] = key
            opps_needing_sim.append((opp_idx, opp_data))

        n_profiles = len(focal_profile_data)
        n_scen = len(shield_scenarios)
        n_round_sims = sum(len(v) for v in profile_needs.values()) * n_scen
        if n_seeded:
            logger.info(f"    Round {round_idx}: {n_seeded:,} (profile, "
                        f"opponent) pairs served from the seed cache")

        if opps_needing_sim:
            logger.info(f"    Round {round_idx}: {len(opp_data_list)} opponents "
                        f"({len(opps_needing_sim)} need sim), "
                        f"{n_profiles} unique focal profiles, "
                        f"~{n_round_sims:,} sims to run")

            # Build the chunks per opponent: each opponent's simmed profiles
            # (signature dedup leaves every opponent its own subset). Split
            # by sims: about 8 chunks per worker over the round's (profile,
            # opponent) pairs, each opponent's list cut so every chunk
            # carries about the same number of pairs. Even chunks keep the
            # round's last wave short (the round is a barrier); results are
            # keyed by (profile, opponent) so the cut never changes them.
            by_opp = {}  # opp_idx -> (profile rows, [(opp_idx, opp_data)])
            for pk, dat in focal_profile_data.items():
                for o, od in profile_needs.get(pk, ()):
                    by_opp.setdefault(o, ([], [(o, od)]))[0].append((pk, *dat))
            n_round_pairs = sum(len(pl) for pl, _ in by_opp.values())
            n_chunks_target = 8 * n_workers
            pairs_per_chunk = max(1, -(-n_round_pairs // n_chunks_target))
            worker_args = []
            for profile_list, g_opps in by_opp.values():
                worker_args += [(profile_list[i:i+pairs_per_chunk], g_opps)
                                for i in range(0, len(profile_list),
                                               pairs_per_chunk)]
            chunks = worker_args

            init_args = (species, focal_types,
                         max_cp, shadow, fm_template, cms_template,
                         shield_scenarios, log_path, verbose, focal_mon,
                         mechanics, policy_tier)
            sim_start = _time.time()
            # Use imap_unordered so we can report progress as workers finish
            # (on the dive's long-lived pool: sweep.pool_imap_unordered).
            chunk_results = []
            completed = 0
            last_print = sim_start
            for result in pool_imap_unordered(
                    min(n_workers, len(chunks)), slayer_worker_init,
                    init_args, slayer_iter_worker, worker_args):
                chunk_results.append(result)
                completed += 1
                now = _time.time()
                # Print every 10s or every chunk, whichever is less frequent
                if now - last_print >= 10 or completed == len(chunks):
                    elapsed = now - sim_start
                    frac = completed / len(chunks)
                    eta = (elapsed / frac) * (1 - frac) if frac > 0 else 0
                    logger.info(f"      sim progress: {completed}/{len(chunks)} chunks "
                                f"({frac*100:.0f}%), elapsed {elapsed:.0f}s, "
                                f"eta {eta:.0f}s")
                    last_print = now

            sim_elapsed = _time.time() - sim_start
            logger.info(f"      sim done in {sim_elapsed:.1f}s "
                        f"({n_round_sims / max(sim_elapsed, 0.01):,.0f} sims/s)")

            # Merge into cache, expanding profile results to all matching focal IVs
            merge_start = _time.time()
            for chunk in chunk_results:
                for key, scores in chunk.items():
                    for pk, o in targets[key]:
                        for focal_idx in focal_profile_to_ivs[pk]:
                            cache.put(focal_idx, o, scores)
            merge_elapsed = _time.time() - merge_start
            if merge_elapsed > 1.0:
                logger.info(f"      cache merge: {merge_elapsed:.1f}s")
        else:
            logger.info(f"    Round {round_idx}: {len(opp_data_list)} opponents, all cache hits")

        # Flush the cache to disk at the end of each round. save() is an
        # atomic, best-effort no-op for in-memory caches (disk=False), and
        # the Pool has already closed here (main process only), so there's
        # no worker hazard. A crash now loses at most this one round of sims
        # instead of the whole discovery run.
        cache.save()

        # Identify even-scenario indices for the metric
        even_indices = [i for i, (s0, s1) in enumerate(shield_scenarios) if s0 == s1]
        n_even = len(even_indices)

        # Score each focal IV vs current opponents. Two metrics per IV:
        #   total_wins — integer scenario-win count (display continuity).
        #   frac_wins  — graded per-opponent credit (scenarios won / counted
        #                scenarios), summed across opponents. Same fractional
        #                formulation as the Matchups Kept column (bb6f63e).
        #                Integer win counts vs few opponents produce massive
        #                exact ties (the Round-1 8.2M-sim explosion, 2026-06-10);
        #                the fractional metric plus avg-score tiebreak makes
        #                ties rare so --mirror-slayer-pool is actually honored.
        focal_scores = []
        for focal_idx in range(n_focal):
            total_wins = 0
            total_frac = 0.0
            total_score = 0
            n_pairs = 0
            for opp_idx, _ in opp_data_list:
                cached = cache.get(focal_idx, opp_idx)
                if cached is None:
                    continue

                if metric == 'even':
                    wins = sum(1 for i in even_indices if cached[i] > 500)
                    frac = wins / n_even if n_even else 0.0
                elif metric == 'even-strict':
                    # Counts only IVs that win ALL even scenarios vs this opponent
                    won_all_even = all(cached[i] > 500 for i in even_indices)
                    wins = n_even if won_all_even else 0
                    frac = 1.0 if won_all_even else 0.0
                else:  # 'all' and any unknown metric
                    wins = sum(1 for s in cached if s > 500)  # 500 = tie
                    frac = wins / len(cached) if cached else 0.0

                avg = sum(cached) / len(cached)
                total_wins += wins
                total_frac += frac
                total_score += avg
                n_pairs += 1
            if n_pairs == 0:
                continue
            avg_score = total_score / n_pairs
            a, d, s, atk_, def_, hp_, _lv = iv_meta[focal_idx]
            focal_scores.append({
                'focal_idx': focal_idx,
                'iv': (a, d, s),
                'atk': atk_, 'def_': def_, 'hp': hp_,
                'total_wins': total_wins,
                'frac_wins': total_frac,
                'avg_score': avg_score,
                'n_pairs': n_pairs,
            })

        # Sort by fractional wins desc, then avg score desc
        focal_scores.sort(key=lambda x: (-x['frac_wins'], -x['avg_score']))

        top = _cut_pool(focal_scores, top_per_round)

        last_focal_scores = focal_scores
        history.append(top)

        # Convergence check: same focal_idx set as previous round
        new_set = frozenset(r['focal_idx'] for r in top)
        if round_idx > 0:
            prev_set = frozenset(r['focal_idx'] for r in history[round_idx - 1])
            if new_set == prev_set:
                converged = True
                break

        # Set up next round's opponents from the survivor pool.
        # Dedup by effective stats: IVs with identical (atk, def, hp) produce
        # literally identical battles, so we only need ONE per unique profile
        # as an opponent. The full survivor list is preserved in history[]
        # so users still see all the equivalent IVs in the final categories.
        # (Form-change species use the per-IV _profile_key, so no two
        # distinct IV spreads collapse there.)
        seen_profiles = {}
        for r in top:
            profile = _profile_key(r['focal_idx'])
            if profile not in seen_profiles:
                seen_profiles[profile] = r['focal_idx']
        current_opponent_indices = list(seen_profiles.values())

    return {
        'history': history,
        'final': history[-1] if history else [],
        'all_scores': {
            r['iv']: (r['total_wins'], r['frac_wins'], r['avg_score'],
                      r['n_pairs'])
            for r in last_focal_scores
        },
        'rounds_run': len(history),
        'converged': converged,
        'cache_stats': cache.stats(),
    }


def build_slayer_archetypes(results, resolved_anchors=None, iter_result=None,
                            top_mirror_n=50, cmp_first_n=20):
    """Classify the full IV space into the two first-class slayer archetypes.

    Both archetypes are sim-free given the anchor resolver and the sweep
    results — anchor membership is closed-form from (atk, def), and CMP% is
    an atk comparison against an opponent population. The Nash iteration's
    role is reduced to supplying per-IV mirror performance (via
    ``iter_result['all_scores']``) and the niche Nash-cohort CMP column;
    it is no longer the optimization target.

    Archetype 1 — **Anchors-First Slayer**: hit the important break/bulk
        points first, then win CMP as much as possible. Members = IVs that
        clear the maximum achievable number of *counted* anchor parents;
        ranked by Top-Mirror CMP%, then atk.
    Archetype 2 — **CMP-First Slayer** (the "lab mon"): win CMP as the first
        priority, pick up anchors as a secondary goal. Members = top
        ``cmp_first_n`` rows by (atk, avg_score). No anchor filter — the
        per-row checklist reports what each spread clears vs sacrifices.

    Counted parents: explicit (non-``auto_``) parents always count;
    auto-generated parents count only when selective (cleared by < 50% of
    the IV space). This is the slayer-card signal-loss fix — an auto anchor
    that everyone clears can't define the archetype.

    Args:
        results: full per-IV sweep result dicts (must carry atk_iv/def_iv/
            sta_iv, atk, def_, hp, avg_score; level/cp optional).
        resolved_anchors: list of ResolvedAnchor from resolve_anchors().
        iter_result: dict from iterative_slayer_discovery (may be None);
            supplies 'all_scores' (mirror wins) and 'final' (Nash cohort).
        top_mirror_n: cohort size for Top-Mirror CMP% (matches the JS
            TOP_MIRROR_N so the table column agrees with the Top IVs table).
        cmp_first_n: CMP-First membership cap.

    Returns dict of archetype name -> list of row dicts sorted by the
    archetype's lexicographic key. Rows carry the survivor-dict shape
    (iv, atk, def_, hp, total_wins, avg_score, _anchor_tags) plus
    frac_wins, n_parents_cleared, n_counted_parents, top_mirror_cmp,
    nash_cmp. Anchors-First is empty when no counted parent is cleared
    by any IV (renderer hides it).
    """
    if not results:
        return {}
    resolved_anchors = resolved_anchors or []
    n = len(results)

    # Tag every IV; tally per-parent pass rates over the full IV space.
    tags_by_i = []
    parent_pass_counts: dict = {}
    for r in results:
        tags = tag_iv(r['atk'], r['def_'], resolved_anchors)
        tags_by_i.append(tags)
        for parent in tags:
            parent_pass_counts[parent] = parent_pass_counts.get(parent, 0) + 1

    counted_parents = set()
    for a in resolved_anchors:
        p = a.parent
        if p in counted_parents:
            continue
        if p.startswith('auto_'):
            rate = parent_pass_counts.get(p, 0) / n
            if rate >= 0.5:
                continue  # non-selective auto anchor — everyone clears it
        counted_parents.add(p)

    # CMP% helpers — semantics match the JS (_computeTopMirrorCmpPct /
    # _computeMirrorCmpPct): both sides rounded to 2dp, ties count as
    # beats, focal included in its own cohort.
    from bisect import bisect_right

    def _cmp_pct(atk, cohort_sorted):
        if not cohort_sorted:
            return None
        return 100.0 * bisect_right(cohort_sorted, round(atk, 2)) / len(cohort_sorted)

    by_score = sorted(results, key=lambda r: -r['avg_score'])
    top_mirror_atks = sorted(round(r['atk'], 2) for r in by_score[:top_mirror_n])
    nash_atks = []
    if iter_result and iter_result.get('final'):
        nash_atks = sorted(round(s['atk'], 2) for s in iter_result['final']
                           if s.get('atk') is not None)
    all_scores = (iter_result or {}).get('all_scores') or {}

    rows = []
    for i, r in enumerate(results):
        triple = (r['atk_iv'], r['def_iv'], r['sta_iv'])
        tags = tags_by_i[i]
        n_cleared = sum(1 for p in tags if p in counted_parents)
        mw = all_scores.get(triple)
        rows.append({
            'iv': triple,
            'atk': r['atk'], 'def_': r['def_'], 'hp': r['hp'],
            'level': r.get('level'), 'cp': r.get('cp'),
            'avg_score': r['avg_score'],
            'total_wins': mw[0] if mw else 0,
            'frac_wins': mw[1] if mw else 0.0,
            'n_pairs': mw[3] if mw else 0,
            '_anchor_tags': tags,
            'n_parents_cleared': n_cleared,
            'n_counted_parents': len(counted_parents),
            'top_mirror_cmp': _cmp_pct(r['atk'], top_mirror_atks),
            'nash_cmp': _cmp_pct(r['atk'], nash_atks),
        })

    anchors_first: list = []
    if counted_parents:
        max_cleared = max(r['n_parents_cleared'] for r in rows)
        if max_cleared > 0:
            anchors_first = [r for r in rows
                             if r['n_parents_cleared'] == max_cleared]
            anchors_first.sort(
                key=lambda r: (-(r['top_mirror_cmp'] or 0), -r['atk'],
                               -r['avg_score']))

    cmp_first = sorted(rows, key=lambda r: (-round(r['atk'], 2),
                                            -r['avg_score']))[:cmp_first_n]

    return {
        'Anchors-First Slayer': anchors_first,
        'CMP-First Slayer': cmp_first,
    }


# ---------------------------------------------------------------------------
# Structured IV categories — unified registry over slayer categories,
# threshold tiers, and their intersections (composites). Future kinds:
# 'matchup' for "beats opp X in scenario Y" categories once the
# baiting-axis sweep TODO lands.
# ---------------------------------------------------------------------------
