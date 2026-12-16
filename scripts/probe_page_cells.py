#!/usr/bin/env python
"""Stratified live-sim probe of a rendered dive page against today's engine.

For every opponent on a dive page, re-sim three focal IV spreads (the
PvPoke-reference spread, the rank-1 spread, one random one) x 2 bait
modes x 9 shield scenarios at the page's PvPoke opponent IVs, and compare
each PvPoke score with the baked tensor. A page that bakes the PoGoDives
strat tier (``0_pvpoke:pogodives`` / ``0_pvpoke:nobait:pogodives``) gets
the same cells re-simmed on that tier too, the strat on both seats
(``sweep.tier_policies``), when the page says its strat grids are
both-seat (``DATA.stratSeats == 'both'``; older pages hold focal-only strat
grids and are probed on the PvPoke tier only). The PvPoke half is
unchanged. Cheaper than a re-dive, broader
than a hand-picked cell check: it tells you whether a shipped page is
still integer-exact under the current engine + gamemaster, and if not,
which opponents moved and whether any winner flipped.

Used 2026-11-05 to clear Thievul GL (4,320/4,320) and to catch the stale
Superpower / Psycho Boost cells on the shipped Tinkaton GL/UL pages
(CHANGELOG 2026-11-05 "PvPoke sync 38f70320d..e02bde78d"; open residue in
TODO "PvPoke sync 2026-11-17 -- open items").

Usage (from the repo root, with the data cache pinned so nothing refetches):

    GOPVPSIM_PIN_DATA_CACHE=1 PROBE_OUT=probe.json \\
        .venv/bin/python scripts/probe_page_cells.py userdata/website/<dir>/index.html ...

PROBE_OUT gets a JSON map {page: {opponent: [(iv_idx, scenario, bait,
baked, live), ...]}}; an empty inner map means the page is exact. ``bait``
is 'bait' / 'nobait' on the PvPoke tier and 'bait:pogodives' /
'nobait:pogodives' on the strat tier.
"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault('GOPVPSIM_PIN_DATA_CACHE', '1')
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / 'src'))
sys.path.insert(0, str(_HERE))

import numpy as np

from cramorant_certify import load_page, page_opponent_spec
from cramorant_policy_lab import make_bp
from deep_dive_lib.sweep import tier_policies
from gopvpsim.battle import is_win, simulate


def probe(path, seed=0):
    d, t = load_page(path)
    n_opp = len(d['opponents'])
    n_ivs, scen = d['nIvs'], d['scenarios']
    shape = (n_ivs, len(scen), n_opp)
    league = d['league']
    ms = d['movesets'][0]
    print(f'== {path}: {d["species"]} {league} {ms["label"]} n_opp={n_opp}')
    rng = np.random.default_rng(seed)
    bad = tot = n_strat = 0
    tiers = ('pvpoke', 'pogodives') if d.get('stratSeats') == 'both' else ('pvpoke',)
    bad_by_opp = {}
    for oi in range(n_opp):
        # oppSpecs, else oppLinks, else rebuilt from the name and guarded
        # against the page (a one-charged-move opponent has no link)
        clean, shadow, fast, charged, opp_ivs = page_opponent_spec(
            d, league, 'pvpoke', oi, t)
        iv_idxs = [d['pvpokeRefIvIdx'], d['rank1RefIvIdx'], int(rng.integers(n_ivs))]
        for iv in iv_idxs:
            for bait, suf in (('bait', ''), ('nobait', ':nobait')):
                for tier in tiers:
                    key, label = f'0_pvpoke{suf}', bait
                    if tier == 'pogodives':
                        key, label = key + ':pogodives', bait + ':pogodives'
                        if key not in t:
                            continue
                    pv = t[key].reshape(shape)
                    pol0, pol1 = tier_policies(tier, bait == 'bait')
                    for si, (shf, sho) in enumerate(scen):
                        foc = make_bp(d['species'], league, False, ms['fast'], ms['charged'],
                                      ivs=(d['ivA'][iv], d['ivD'][iv], d['ivS'][iv]))
                        opp = make_bp(clean, league, shadow, fast, charged,
                                      ivs=opp_ivs)
                        foc.reset_for_battle(shf, opp)
                        opp.reset_for_battle(sho, foc)
                        r = simulate(foc, opp, charged_policy_0=pol0, charged_policy_1=pol1)
                        got = r.pvpoke_score(0)
                        want = int(pv[iv, si, oi])
                        tot += 1
                        n_strat += tier == 'pogodives'
                        if got != want:
                            bad += 1
                            bad_by_opp.setdefault(d['opponents'][oi], []).append(
                                (iv, f'{shf}v{sho}', label, want, got))
    print(f'   {tot - bad}/{tot} cells integer-exact ({n_strat} on the strat '
          f'tier); opponents with moved cells: {len(bad_by_opp)}')
    for o, cells in bad_by_opp.items():
        flips = sum(1 for c in cells if is_win(c[3]) != is_win(c[4]))
        print(f'   {o}: {len(cells)} moved, {flips} winner flips; e.g. {cells[:3]}')
    return bad_by_opp


def main():
    out = {p: probe(p) for p in sys.argv[1:]}
    if os.environ.get('PROBE_OUT'):
        with open(os.environ['PROBE_OUT'], 'w') as fh:
            json.dump(out, fh, indent=1, default=str)


if __name__ == '__main__':
    main()
