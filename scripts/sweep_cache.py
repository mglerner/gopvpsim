"""
Per-opponent-column disk cache for IV sweep sims.

A sweep's result decomposes into independent per-opponent score columns
(``per_opp[(si, oi)]``), so the cache is keyed PER OPPONENT COLUMN
rather than per whole sweep (Michael's 2026-06-10 design decision, arc
S4). Pool edits become incremental: adding a mon to a 60-opponent pool
sims 1 column, removing/reordering opponents is all-hits, and an
unchanged dive command re-run is all-columns-hit.

Key structure:
  focal side  - species, league, shadow, moveset, iv_floor, shield
                scenarios, bait mode, CACHE_VERSION
  column side - opponent species, shadow, resolved IVs, level, moveset
  per-column stamp (.json sidecar) - engine source hash (v6) AND
                sim-relevant gamemaster hash (v7)

The gamemaster hash makes data drift safe WITHOUT orphaning the cache:
opponent IVs and movesets are resolved BEFORE the key is built, so a
rankings refresh that changes resolution produces a different column key
(miss), while move-stat/base-stat changes change the per-column gamemaster
stamp (v7) — a stale-stamp column misses, and migrate_cache can bless the
columns a balance patch provably doesn't touch.

Each column is a multi-plane .npz (v5+; uncompressed np.savez via
cache_base.write_planes) holding one (n_ivs, n_scenarios) array per
plane in canonical iv_meta order: always score (float64) + energy
(uint8), plus won/hp/max_hp/shields when the sweep captured metrics
(the ML path). Dtypes are in _PLANE_DTYPES; every plane is exact, so
replayed analysis is bit-identical to a fresh sim. A score+energy
column at 4096 IVs x 9 scenarios is ~332KB. S3's signature dedup is
upstream and invisible here (columns hold post-fan-out values).

Layout on disk (v7 schema, unchanged at v8; CACHE_VERSION is in the focal key):
  ~/.cache/gopvpsim/sweep/<species>_<league>_<focalhash12>/
      meta.json            human-readable focal-key fields
      <colhash16>.npz      one column: {plane_name: ndarray}
      <colhash16>.json     sidecar: {'engine': <hash>, 'gamemaster':
                           <hash>, 'col': <column-key fields>} -- the
                           per-column stamps; a mismatch is a miss
"""
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from cache_base import write_planes, read_planes

# Manual escape hatch: bump on any battle-behavior change that the engine
# source hash misses. It mostly can't -- _ENGINE_FILES covers battle.py's
# import closure, and the one known exception (data.parse_types,
# damage-affecting but unhashed; 2026-08-09 test-suite review F5) was closed
# 2026-08-10 by relocating parse_types into moves.py (hashed).
# tests/test_engine_files_closure.py enforces the closure and will fail if a
# NEW unhashed engine dependency appears.
# v2 (2026-06-12): S7 cleanup touched dive worker/orchestration code in
# scripts/ (outside the engine hash); bump per the standing rule.
# v3 (2026-06-12): energy-lead axis added to _sweep_worker plumbing
# (focal starting energy threaded through worker init); bump per the
# same rule.
# v5 (2026-06-27): columns moved from a single-array .npy (score only) to
# a multi-plane .npz ({score: float64, energy: uint8}). Energy is now
# always captured + stored so --compare-energy re-dives serve warm instead
# of force-disabling the cache. Old .npy columns are orphaned (GC cleans).
# v6 (2026-06-27): the engine-source hash moved OUT of the focal key into a
# PER-COLUMN engine stamp (stored in the .json sidecar). An engine change no
# longer orphans the whole focal dir; columns self-heal in place (cold), and
# scripts/migrate_cache.py can selectively BLESS the columns a localized fix
# provably doesn't touch (e.g. bug #1's shadow-XOR predicate) so the re-dive
# is warm. gamemaster stays in the focal key, so a blessed column is
# guaranteed same-gamemaster (the predicate models only the engine delta).
# v7 (2026-06-29): the gamemaster hash ALSO moved out of the focal key into a
# PER-COLUMN stamp (mirroring v6's engine move), AND was NARROWED to the only
# sim-relevant subset gm['pokemon'] + gm['moves'] (CPM/type-chart/STAB/shadow
# mults are all hardcoded in the engine, not read from the gamemaster — see
# gamemaster_hash). Two wins: (a) non-sim churn (timestamp/cups/formats/
# rankingScenarios/pokemonTags/...) no longer invalidates the cache at all;
# (b) a real balance patch that touches only a few species/moves no longer
# orphans the whole cache — migrate_cache.py's --from-gamemaster predicate
# blesses the columns whose focal+opponent species and moves are unchanged
# (e.g. "add a new species" touches nothing existing). A v7 focal dir can hold
# columns of mixed engine AND gamemaster vintages, each self-identifying by
# its sidecar stamp; gc_cache.py keeps v7 dirs (no per-dir vintage).
# v8 (2026-08-06): DRY review 2026-08-05 entry 12, D10 -- the (focal, opponent)
# BattlePokemon pair construction inside ``_sweep_worker`` moved to the shared
# ``deep_dive_lib.sweep.build_battle_pair`` core (also used by the slayer
# worker and profile_slayer). Worker code lives in scripts/, OUTSIDE the engine
# source hash, so the standing rule applies: bump on any worker-code change
# even when the outputs are expected identical (same rule as v2/v3). Schema is
# UNCHANGED from v7 -- only the version integer moves; migrate_cache keeps
# working as-is, and the bump re-keys every focal dir, which is the intended
# cold bake this batch rides. Do NOT add a migrate predicate for it.
# gc_cache CAVEAT (adversarial verify, 2026-08-06): plan_sweep classifies
# dirs by meta 'v' >= CACHE_VERSION, so the 982 v7 dirs (42G) drop out of
# the always-keep bucket into a single gamemaster-keyless legacy vintage.
# They survive the default --keep-vintages 2 but a --keep-vintages 1 run
# deletes all of them at once. Do NOT run gc_cache until the v8 bake has
# been verified (N-1 retention convention); after that, reclaiming the v7
# set is the point.
CACHE_VERSION = 8
CACHE_DIR = Path.home() / '.cache' / 'gopvpsim' / 'sweep'

# Compact on-disk dtype per column plane. score is the float64 PvPoke score;
# energy/shields are tiny bounded ints; won is a flag; hp/max_hp fit u16.
# Hits reconstruct exact values (all are integer-valued except score, which
# stays float64), so warm == cold bit-for-bit.
_PLANE_DTYPES = {
    'score': np.float64,
    'energy': np.uint8,
    'won': np.bool_,
    'hp': np.uint16,
    'max_hp': np.uint16,
    'shields': np.uint8,
}

# Engine sources whose content participates in the focal key. Any edit
# (even a comment) invalidates the cache — spurious invalidation is the
# safe direction, and it removes the "forgot to bump the version"
# failure mode for behavior changes.
_ENGINE_FILES = ('battle.py', '_dp_jit.py', 'moves.py', 'formchange.py',
                 'pokemon.py')

_ENGINE_HASH = None
_GAMEMASTER_HASH = None


def engine_hash():
    """Hash of the battle-engine source files (memoized per process)."""
    global _ENGINE_HASH
    if _ENGINE_HASH is None:
        import gopvpsim
        pkg = Path(gopvpsim.__file__).parent
        h = hashlib.md5()
        for name in _ENGINE_FILES:
            h.update((pkg / name).read_bytes())
        # scripts/deep_dive_signature.py is not in the gopvpsim package but
        # DOES affect sweep scores: it picks which IVs share a representative
        # sim, so a dedup-logic change can change a column. Hash it too.
        _sig = Path(__file__).parent / 'deep_dive_signature.py'
        if _sig.exists():
            h.update(_sig.read_bytes())
        _ENGINE_HASH = h.hexdigest()[:12]
    return _ENGINE_HASH


# Per-entry gamemaster fields that never reach a score (see
# gamemaster_subset). Adding a name here changes every gamemaster stamp, so
# it rides a bake that is cold for its own reasons, never forces one.
NON_SIM_POKEMON_FIELDS = frozenset({
    'dex', 'buddyDistance', 'thirdMoveCost', 'released', 'searchPriority',
    'nicknames'})
NON_SIM_MOVE_FIELDS = frozenset({'archetype', 'abbreviation'})


def gamemaster_subset(gm):
    """The ONLY gamemaster fields the battle engine reads: pokemon + moves.

    Everything else that affects a score — CPM table, shadow atk/def
    multipliers, the type-effectiveness chart, STAB/BONUS/SUPER_EFFECTIVE —
    is HARDCODED in gopvpsim (pokemon.py, moves.py), not read from the
    gamemaster. A repo-wide grep (2026-06-29) confirms zero reads of
    settings/cups/formats/rankingScenarios/pokemonTags/shadowPokemon. So a
    score depends on the gamemaster ONLY through these two keys; hashing them
    (and nothing else) is the tightest sim-relevant identity. Callers that
    diff two gamemaster vintages (migrate_cache) use the SAME subset.

    Inside each entry, the fields in NON_SIM_POKEMON_FIELDS /
    NON_SIM_MOVE_FIELDS are dropped: site-UI metadata that no code in this
    repo reads, so PvPoke churn in them (searchPriority and released were
    the two most-changed pokemon fields upstream) no longer moves the stamp
    or marks a column affected in a gamemaster migration. The list is an
    EXCLUSION list on purpose: a field PvPoke adds later is hashed until
    someone proves it unread. tests/test_gamemaster_field_narrowing.py fails
    if any listed field is ever read from src/ or scripts/.
    """
    return {
        'pokemon': [{k: v for k, v in e.items()
                     if k not in NON_SIM_POKEMON_FIELDS}
                    for e in gm['pokemon']],
        'moves': [{k: v for k, v in e.items()
                   if k not in NON_SIM_MOVE_FIELDS}
                  for e in gm['moves']],
    }


def gamemaster_hash():
    """Hash of the SIM-RELEVANT gamemaster subset (memoized per process).

    v7: narrowed from the whole-file md5 to md5(pokemon + moves) — see
    ``gamemaster_subset``. load_gamemaster() always round-trips through the
    cached gamemaster.json (fresh fetches are written before use), so the
    file content matches the data every sweep actually ran on. Parsing the
    file (vs the old raw-bytes md5) is what drops non-sim churn from the key.
    """
    global _GAMEMASTER_HASH
    if _GAMEMASTER_HASH is None:
        from gopvpsim.data import CACHE_DIR as DATA_CACHE_DIR
        p = DATA_CACHE_DIR / 'gamemaster.json'
        if p.exists():
            gm = json.loads(p.read_text())
            blob = json.dumps(gamemaster_subset(gm), sort_keys=True,
                              separators=(',', ':'))
            _GAMEMASTER_HASH = hashlib.md5(blob.encode()).hexdigest()[:12]
        else:
            _GAMEMASTER_HASH = 'no-gamemaster'
    return _GAMEMASTER_HASH


def _key_hash(fields, n=16):
    """Stable hash of a JSON-serializable key dict."""
    blob = json.dumps(fields, sort_keys=True, separators=(',', ':'))
    return hashlib.md5(blob.encode()).hexdigest()[:n]


# ---------------------------------------------------------------------------
# Sidecar primitives (single-sourced; slayer_cache / migrate_cache / gc_cache
# route through these -- DRY review 2026-08-05 entry 3e)
# ---------------------------------------------------------------------------

def read_sidecar(json_path):
    """Full sidecar dict, or None on any failure (an unreadable sidecar is
    always a SAFE MISS -- never guess at its stamps)."""
    try:
        return json.loads(Path(json_path).read_text())
    except Exception:
        return None


def write_sidecar(json_path, fields):
    """Atomically write a sidecar containing EXACTLY ``fields`` (tmp +
    os.replace). NOTE this is only the atomic final write: producers
    (put_column / SlayerCache.save) own the REMOVE-old-stamp -> write-data
    -> write-new-stamp ordering around it (2026-06-29 red-team invariant;
    see put_column's comment)."""
    json_path = Path(json_path)
    tmp = json_path.with_name(json_path.name + '.tmp')
    tmp.write_text(json.dumps(fields, indent=1, sort_keys=True))
    os.replace(tmp, json_path)


def bless_sidecar(json_path, *, engine=None, gamemaster=None):
    """Update ONLY the given stamp fields in an existing sidecar,
    preserving every other field (read-modify-write, atomic). Returns
    False when the sidecar is unreadable (caller must NOT bless blind).

    The warm-migration path (migrate_cache) must go through THIS: its old
    rewrite re-serialized a hardcoded field list, so any field a future
    put_column adds would have been silently dropped by the next
    migration -- on the artifact whose only recovery is a multi-hour
    cold re-dive."""
    d = read_sidecar(json_path)
    if d is None:
        return False
    if engine is not None:
        d['engine'] = engine
    if gamemaster is not None:
        d['gamemaster'] = gamemaster
    write_sidecar(json_path, d)
    return True


def focal_key_fields(species, league, shadow, fast_id, charged_ids,
                     iv_floor, shield_scenarios, bait_mode,
                     energy_lead=0, focal_max_level=None,
                     *, mechanics):
    """Focal-side key dict shared by every column of one sweep.

    ``energy_lead`` is the focal's starting energy in RAW energy points
    (already converted from the mode string's fast-move multiples and
    capped by the sweep), so two movesets whose 'e1' resolves to the
    same raw energy correctly share nothing here — the moveset is
    keyed separately anyway via ``fast``/``charged``.

    ``focal_max_level`` is the focal's max power-up level when the
    best-buddy/L51 toggle raised it (``None`` = league default). It changes
    the focal's per-IV levels and therefore every column's per-IV scores, so
    an L50 and an L51 sweep of the same species/moveset MUST NOT share columns.
    (Opponent column keys carry ``opp_level`` separately, so an over-leveled
    opponent already keys distinctly with no change here.)

    ``mechanics`` is the turn-resolution model ('legacy' | 'new'). It changes
    scores, so a 'new' column MUST NOT be served to a 'legacy' sweep or vice
    versa. Keyed the same way as ``policy`` on the column side: the base value
    adds NO field, so the dict stays byte-identical for every legacy sweep and
    no existing cached column is invalidated by this being introduced.

    Before 2026-09-02 the turn model was absent from the key entirely, and
    ``deep_dive.py`` compensated by FORCE-DISABLING the disk cache under
    ``--mechanics new``. That was safe but meant a new-mechanics dive could
    never be warm -- every re-dive cold, forever, with no migration path.
    Keying it properly is what makes a new-mechanics season bake affordable.
    """
    fields = {
        'v': CACHE_VERSION,
        'species': species,
        'league': league,
        'shadow': bool(shadow),
        'fast': fast_id,
        'charged': list(charged_ids),
        'iv_floor': list(iv_floor) if iv_floor else None,
        'scenarios': [[s0, s1] for s0, s1 in shield_scenarios],
        'bait': bait_mode,
        'energy_lead': energy_lead,
        'focal_max_level': focal_max_level,
        # NB: NEITHER the engine hash (v6) NOR the gamemaster hash (v7) is
        # here — both are per-column stamps in the .json sidecar, so an engine
        # change or a gamemaster change doesn't orphan the focal dir. A v7
        # focal dir can therefore hold columns of mixed engine/gamemaster
        # vintages, each self-identifying by its sidecar stamp.
    }
    if mechanics not in (None, 'legacy'):
        fields['mechanics'] = mechanics
    return fields


def column_key_fields(opp_species, opp_shadow, opp_ivs, opp_level,
                      opp_fast_id, opp_charged_ids, policy='pvpoke'):
    """Column-side key dict for one resolved opponent.

    ``policy`` is the strategy tier the column was simmed under. The
    base tier ('pvpoke') adds NO key -- the dict is byte-identical to
    the pre-tier format, so every existing column stays valid. A
    non-base tier ('pogodives') adds a 'policy' key and therefore a
    distinct column. Callers must first run the tier through
    ``normalize_policy_for_pair`` (it aliases None to the base tier and
    maps 'pogodives' to its column tag 'pogodives_both'; see its
    docstring).
    """
    fields = {
        'species': opp_species,
        'shadow': bool(opp_shadow),
        'ivs': list(opp_ivs),
        'level': opp_level,
        'fast': opp_fast_id,
        'charged': list(opp_charged_ids),
    }
    if policy not in (None, 'pvpoke'):
        fields['policy'] = policy
    return fields


def normalize_policy_for_pair(policy, focal_species, opp_species):
    """The column tag of a strategy tier for this pair: 'pvpoke' for the
    base tier (and None), 'pogodives_both' for the pogodives tier.

    The pogodives tag names what the column holds: both seats on
    pogodives_dp (sweep.tier_policies). Columns written under the old
    'pogodives' tag hold focal-only strat battles (opponent on pvpoke_dp);
    sweep.py is outside the engine hash, so the tag, not the engine
    stamp, is what keeps them from being served. No non-base tier is
    collapsed to 'pvpoke': universal rule U1
    (gopvpsim.battle._strat_threat_override) applies to every species, so
    no pair is provably unchanged by species alone
    (docs/pogodives_strat_universal_rules.md). An unknown tier string
    never aliases either (distinct columns, re-simmed). The species
    arguments are kept for the tier-sharing rework.
    """
    if policy in (None, 'pvpoke'):
        return 'pvpoke'
    if policy == 'pogodives':
        return 'pogodives_both'
    return policy


_WRITE_FAILURE_WARNED = set()


def warn_write_failure(kind, where, exc):
    """Log a failed cache write: WARNING the first time per ``kind`` in this
    process (so a bake that cannot write at all says so once, not once per
    column), DEBUG after that. Shared with slayer_cache.SlayerCache.save."""
    import logging
    log = logging.getLogger('deep_dive')
    if kind in _WRITE_FAILURE_WARNED:
        log.debug(f'{kind}: write failed at {where} ({exc!r})')
        return
    _WRITE_FAILURE_WARNED.add(kind)
    log.warning(f'{kind}: write failed at {where} ({exc!r}); results are NOT '
                f'being cached (further failures this run logged at DEBUG)')


class SweepCache:
    """Disk cache of per-opponent sweep score columns. Best-effort:
    any I/O failure degrades to a miss / no-store (a failed store logs a
    WARNING once per run; see warn_write_failure)."""

    def __init__(self, focal_fields):
        species_slug = focal_fields['species'].replace(' ', '_').replace('(', '').replace(')', '')
        self.dir = (Path(CACHE_DIR) /
                    f"{species_slug}_{focal_fields['league']}_{_key_hash(focal_fields, 12)}")
        self._focal_fields = focal_fields
        self.hits = 0
        self.misses = 0

    def _col_path(self, col_fields):
        return self.dir / f'{_key_hash(col_fields)}.npz'

    @staticmethod
    def read_stamp(json_path):
        """Read the per-column engine stamp from its .json sidecar, or None.

        The sidecar holds ``{'engine': <hash>, 'gamemaster': <hash>,
        'col': <col_fields>}`` (v7; v6 had no 'gamemaster'). Returns the
        stored engine hash so a stale-engine column can be rejected (or, via
        migrate_cache, blessed) without touching the .npz.
        """
        d = read_sidecar(json_path)
        return d.get('engine') if d else None

    @staticmethod
    def read_gm_stamp(json_path):
        """Read the per-column gamemaster stamp from its .json sidecar (v7),
        or None if absent (v6 columns carry no gamemaster stamp)."""
        d = read_sidecar(json_path)
        return d.get('gamemaster') if d else None

    def get_column(self, col_fields, n_ivs, n_scenarios,
                   required_planes=('score', 'energy')):
        """Return the column's planes as ``{name: ndarray}``, or None on a miss.

        A hit requires the per-column engine stamp AND gamemaster stamp to
        equal the current hashes (a stale-engine OR stale-gamemaster column is
        a miss — checked from the small sidecar before the big .npz is
        loaded), and every plane in ``required_planes`` present at shape
        ``(n_ivs, n_scenarios)``. The ML path requests the metric planes
        (won/hp/max_hp/shields) too; a column written with only score+energy
        misses for it. Corrupt/partial writes self-heal as a miss (re-simmed
        and overwritten).
        """
        try:
            p = self._col_path(col_fields)
            sidecar = p.with_suffix('.json')
            # Cheap stale-stamp rejection first: skip loading the .npz if the
            # sidecar engine OR gamemaster stamp doesn't match the current run.
            # (v6 columns carry no gamemaster stamp -> read_gm_stamp returns
            # None != current hash -> correctly a miss until re-simmed/blessed.)
            if (self.read_stamp(sidecar) != engine_hash()
                    or self.read_gm_stamp(sidecar) != gamemaster_hash()):
                self.misses += 1
                return None
            planes = read_planes(p)
            if (planes is not None
                    and all(name in planes
                            and planes[name].shape == (n_ivs, n_scenarios)
                            for name in required_planes)):
                self.hits += 1
                return planes
        except Exception as e:
            # A corrupt stored file self-heals as a miss (re-simmed and
            # overwritten), but silently it looks like "cache stopped
            # working" — leave a trace.
            import logging
            logging.getLogger('deep_dive').debug(
                f'sweep cache: failed to load column ({e}); treating as miss')
        self.misses += 1
        return None

    def put_column(self, col_fields, planes):
        """Persist a column from a ``{plane_name: ndarray}`` dict, each cast to
        its compact dtype (see ``_PLANE_DTYPES``). ``energy`` is asserted in
        [0,100] so a future out-of-range value fails loud instead of wrapping
        into uint8. The .json sidecar records the current engine AND
        sim-relevant gamemaster hashes as the column's stamps (v6 + v7)."""
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            meta_p = self.dir / 'meta.json'
            if not meta_p.exists():
                meta_p.write_text(json.dumps(self._focal_fields, indent=1,
                                             sort_keys=True))
            if 'energy' in planes:
                e = np.asarray(planes['energy'])
                assert e.min() >= 0 and e.max() <= 100, (
                    f'energy out of [0,100]: min={e.min()} max={e.max()}')
            out = {name: np.asarray(arr, dtype=_PLANE_DTYPES.get(name, np.float64))
                   for name, arr in planes.items()}
            p = self._col_path(col_fields)
            sidecar = p.with_suffix('.json')
            # Order: REMOVE old stamp -> write data -> write new stamp (atomic).
            # The column key is engine/gamemaster-INDEPENDENT, so two vintages
            # share one .npz; if we wrote the new column while a leftover
            # OLD-vintage sidecar survived a torn/failed write, a later engine
            # DOWNGRADE (revert-WIP-and-rerun) would serve the new column's
            # STALE planes under the old stamp. Removing the sidecar first means
            # any crash leaves the .npz stamp-less -> a SAFE MISS until the
            # matching sidecar lands. (Parity with slayer_cache.save, 2026-06-29
            # red-team finding; both write_planes and the sidecar are atomic.)
            sidecar.unlink(missing_ok=True)
            write_planes(p, out)
            write_sidecar(sidecar, {
                'engine': engine_hash(), 'gamemaster': gamemaster_hash(),
                'col': col_fields})
        except Exception as e:
            # Best-effort (no raise), but never SILENT: 2026-11-17 found three
            # sandboxed bakes (10-24, 11-05, 11-17) that wrote nothing because
            # ~/.cache was EPERM and this used to be a bare `pass`.
            warn_write_failure('sweep cache', self.dir, e)
