#!/usr/bin/env python
"""Bake the owned-mon breakdown artifact for gobattlekit by EXTRACTING per-IV
dropped-vs-rank-1 matchups from already-rendered deep-dive HTML -- no re-sim.

Each dive embeds the full 4096-IV x scenario x opponent score grid (SCORES_GZ).
For every IV we emit the matchups the rank-1 spread wins but this IV loses (even
shields), against the dive's default opponents (moveset 0, baiting on, on the
dive's analysis tier: `grid_key`). The on-device screen looks up an owned mon's
IV in this artifact.

Convention note: this is a THIRD "Gives up vs #1" surface, not a copy of either
other one. It matches the Python CLI's (owned_breakdown.py) reference spread
(stat-product rank-1, DATA.rank1RefIvIdx) and even-shield convention, but uses
the DIVE's opponents at their PvPoke-default IVs where the CLI sims fresh
against 15/15/15 -- so CLI numbers will differ slightly. It does NOT match the
dive page's collection-table column, whose "#1" is the top IV on the current
y-axis metric over the shields the user has selected, not the stat-product
rank-1 over even shields.

Staleness caveat: DATA.rank1RefIvIdx is only the CLI's stat-product rank-1 for
dives rendered at or after 881d415 ("Rank the dive's SP column with PvPoke's
convention everywhere"). Older pages carry the pre-fix marker -- e.g. the
currently-shipped Umbreon GL dive marks 0/15/14 where iv_rank says 0/15/15 --
so a bundle built from them differs from the CLI in its REFERENCE SPREAD too,
not just in opponent IVs. Re-render before trusting bundle/CLI parity.

Compact: only IVs that actually drop something are stored; an IV absent from
`drops` gives up nothing vs rank-1.

Output JSON: {"<League> League": {"<species>": {
  "rank1": [a, d, h],
  "drops": {"a/d/h": ["Opp shf-sho", ...], ...}   # non-empty only
}}}

Usage:
  python scripts/export_owned_breakdown_bundle.py --out userdata/breakdown_bundle.json \\
      userdata/website/tinkaton-great-league/index.html ...
  # default: every userdata/website/*/index.html landing dive
"""
import argparse
import base64
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deep_dive_lib import score_pack  # noqa: E402

EVEN = {(0, 0), (1, 1), (2, 2)}


def parse_dive(path):
    h = open(path).read()
    i = h.index('var DATA = ') + len('var DATA = ')
    j = h.index(';\nvar SCORES_GZ = ')
    data = json.loads(h[i:j])
    k = j + len(';\nvar SCORES_GZ = ')
    m = h.index(';\n', k)
    sgz = json.loads(h[k:m])
    return data, sgz


def decode(sgz, key):
    """The flat score grid of ``sgz[key]`` through the shared page decoder
    (a two-tier page may ship PvPoke-tier grids sparse, PLAN2 P4)."""
    return tuple(score_pack.unpack_key(sgz, key).tolist())


def grid_key(data, sgz):
    """The SCORES_GZ key the bundle reads: moveset 0 on the page's analysis
    mode (DATA.analysisMode, which a page that bakes both policy tiers
    carries), else the first baked mode of that tier, so a page whose cards
    are computed on the PoGoDives strat exports the strat grid (PLAN2 A5).
    A page without the field (single-tier) reads the key ending `_pvpoke`,
    as before."""
    am = data.get('analysisMode')
    if am:
        strat = am.endswith(':pogodives')
        for m in [am] + list(data.get('oppIvModes') or []):
            if m.endswith(':pogodives') == strat and f'0_{m}' in sgz:
                return f'0_{m}'
    return (next((k for k in sgz if k.endswith('_pvpoke')), None)
            or next(iter(sgz)))


def _lost_cells(path):
    """Shared core: per-IV set of even-shield (opp, scenario) cells the rank-1
    spread wins but this IV loses. Returns (data, opps, scen, even_idx, ref,
    {iv_idx: {(oi, si), ...}})."""
    data, sgz = parse_dive(path)
    key = grid_key(data, sgz)
    scores = decode(sgz, key)
    nO, nS = data['nOpponents'], data['nScenarios']
    opps = data.get('opponentsDisplay') or data['opponents']
    scen = data['scenarios']
    ref = data['rank1RefIvIdx']
    even_idx = [si for si, sc in enumerate(scen) if tuple(sc) in EVEN]

    def winset(iv):
        base = iv * nS * nO
        return {(oi, si) for si in even_idx for oi in range(nO)
                if scores[base + si * nO + oi] > 500}  # 500 = tie, not a win

    refw = winset(ref)
    lost_per_iv = {}
    for iv in range(data['nIvs']):
        lost = refw - winset(iv)
        if lost:
            lost_per_iv[iv] = lost
    return data, opps, scen, even_idx, ref, lost_per_iv


def breakdown_from_dive(path):
    data, opps, scen, even_idx, ref, lost_per_iv = _lost_cells(path)
    drops = {}
    for iv, lost in lost_per_iv.items():
        a, d, s = data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]
        drops[f"{a}/{d}/{s}"] = sorted(
            f"{opps[oi]} {scen[si][0]}-{scen[si][1]}" for (oi, si) in lost)
    rank1 = [data['ivA'][ref], data['ivD'][ref], data['ivS'][ref]]
    return data['species'], data['league'], {'rank1': rank1, 'drops': drops}


def bitmask_from_dive(path):
    """Compact variant of breakdown_from_dive: instead of a per-IV list of
    opponent strings, emit a per-IV bitmask over the dive's even-shield
    (opponent x scenario) cells plus a one-time `names` header to decode it.

    Bit order: cell index c = local_si * nOpponents + oi, where local_si is the
    position of the scenario within even_idx and oi is the opponent index. Each
    IV's mask is little-endian bit-packed bytes, base64-encoded. Only IVs that
    drop something are stored. Width is per-dive (nCells = len(even_idx) *
    nOpponents), so `names` must be used to decode."""
    data, opps, scen, even_idx, ref, lost_per_iv = _lost_cells(path)
    nO = data['nOpponents']
    local = {si: i for i, si in enumerate(even_idx)}
    names = [f"{opps[oi]} {scen[si][0]}-{scen[si][1]}"
             for si in even_idx for oi in range(nO)]
    nCells = len(names)
    masks = {}
    for iv, lost in lost_per_iv.items():
        bits = bytearray((nCells + 7) // 8)
        for (oi, si) in lost:
            c = local[si] * nO + oi
            bits[c // 8] |= 1 << (c % 8)
        a, d, s = data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]
        masks[f"{a}/{d}/{s}"] = base64.b64encode(bytes(bits)).decode('ascii')
    rank1 = [data['ivA'][ref], data['ivD'][ref], data['ivS'][ref]]
    return data['species'], data['league'], {
        'rank1': rank1, 'names': names, 'masks': masks}


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dives', nargs='*',
                    help='dive landing HTML files (default: all website landings)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--bitmask', action='store_true',
                    help='emit the compact per-IV bitmask variant (with a names '
                         'header) instead of the full opponent-string list')
    a = ap.parse_args()

    extract = bitmask_from_dive if a.bitmask else breakdown_from_dive
    count_key = 'masks' if a.bitmask else 'drops'
    dives = a.dives or glob.glob(os.path.join('userdata', 'website', '*', 'index.html'))
    bundle = {}
    for path in sorted(dives):
        try:
            species, league, entry = extract(path)
        except (ValueError, KeyError) as e:
            print(f"skip {path}: {type(e).__name__} {e}")
            continue
        section = bundle.setdefault(f"{league.capitalize()} League", {})
        section[species] = entry
        print(f"{species} ({league}): {len(entry[count_key])} IVs give up something")

    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)
    with open(a.out, 'w') as f:
        json.dump(bundle, f, separators=(',', ':'))
    size = os.path.getsize(a.out)
    print(f"\nwrote {a.out} ({size / 1024:.0f} KB, "
          f"{sum(len(v) for v in bundle.values())} species)")


if __name__ == '__main__':
    main()
