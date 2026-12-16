#!/usr/bin/env python
"""Re-certify CHANGED sheet rows against the strict bar by re-simulating
every slice of the affected start scenarios through the production path
(cramorant_mini_sweep.run_slice) under a candidate set of knob / sheet
overrides, and printing a cramorant_certify-style table.

The certifier can only read baked tensors (the shipped sheet). When a row
changes, its scenarios must be re-simmed: per scenario, 5 moveset pages x
2 opp-IV modes x 2 bait modes x 2 caps = 40 slices per league, 4096 IVs x
pool each at --stride 1 (the bar) -- about 620k sims per slice, so budget
minutes per slice on a loaded machine; screen at a coprime stride first.

    python scripts/cramorant_recertify.py --website ... --league both \
        --scenarios 2v2 --stride 13 \
        --sheet '{"(2, 2)": {"gate": "always", "tank_aggr": 2.2, "tank_rule": "lead_ready"}}' \
        [--knob NAME=VALUE ...] [--pages index.html,...] [--out JSON]

The bar is the certifier's (D6): live SS (sheet + U1, pogodives_dp on
both seats, overrides applied) vs live US (U1 alone: strat_u1_dp vs a
pogodives_dp opponent), per slice-scenario, net win flips >= 0 AND mean
rating delta >= 0. "was" is the page's SS vs the same US, on a both-seat
page only (DATA.stratSeats == 'both'; a focal-only strat tensor is not
SS). SS vs PP (the page's toggle view) is reported, not gated.

Unchanged scenarios are NOT re-simmed here; the certifier already covers
them from the tensors. The plain-PvPoke tier (PP) of every cell is checked
against the tensor (it cannot move under pogodives-only overrides); an
opponent whose PP differs is stale on the page and is dropped from the
slice, with a warning. US cannot move under sheet or _POGODIVES_*
overrides either (its focal's sheet is off, and the opponent's sheet is
off against a Cramorant; U1 reads none of them), so where the
certifier's US artifact exists and samples the IV, live US must equal it
or the run aborts: an override that touches U1 or PvPoke play (a _CRAM_*
knob) breaks that invariant, and so does an instrument off the
production path.
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

from cramorant_certify import (ARTIFACT_DIR, BAITS, CAPS, OPP_IV_MODES,  # noqa: E402
                               SCENARIOS, TOP_SP, load_page)
from cramorant_mini_sweep import (apply_overrides, artifact_us, load_us,  # noqa: E402
                                  pairs, parse_knob, restore, run_slice,
                                  summarize)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--website', default=str(REPO / 'userdata' / 'website'))
    ap.add_argument('--league', default='both', choices=['great', 'ultra', 'both'])
    ap.add_argument('--scenarios', required=True,
                    help='comma-separated start scenarios whose rows changed, e.g. 2v2,1v1')
    ap.add_argument('--pages', default=None,
                    help='comma-separated page file names (default: every index*.html)')
    ap.add_argument('--stride', type=int, default=13)
    ap.add_argument('--knob', action='append', default=[], metavar='NAME=VALUE')
    ap.add_argument('--sheet', default=None)
    ap.add_argument('--artifact-dir', default=str(ARTIFACT_DIR),
                    help="the certifier's US artifacts (live US is checked "
                         "against them where present)")
    ap.add_argument('--out', default=None)
    args = ap.parse_args()

    leagues = ['great', 'ultra'] if args.league == 'both' else [args.league]
    scenarios = [s for s in args.scenarios.split(',') if s]
    for s in scenarios:
        if s not in SCENARIOS:
            raise SystemExit(f'bad scenario {s}')
    knobs = [parse_knob(k) for k in args.knob]
    sheet = json.loads(args.sheet) if args.sheet else {}
    ivs = list(range(0, 4096, args.stride))
    rows, t0 = [], time.time()
    saved, saved_sheet = apply_overrides(knobs, sheet)
    try:
        for league in leagues:
            pages = sorted(glob.glob(f'{args.website}/cramorant-{league}-league/index*.html'))
            if args.pages:
                keep = set(args.pages.split(','))
                pages = [p for p in pages if Path(p).name in keep]
            for page in pages:
                data, tensors = load_page(page)
                names = data['opponents']; n_opp = len(names)
                sp = np.asarray(data['spRanks'])
                loaded, why = load_us(data, league, tensors, Path(args.artifact_dir))
                if why:
                    print(f'  {Path(page).name}: live US not checked against an artifact '
                          f'({why.split(";")[0]})', flush=True)
                for scen in scenarios:
                    si = SCENARIOS.index(scen)
                    for mode in OPP_IV_MODES:
                        for bait, bsuf in BAITS:
                            for cap, csuf in CAPS:
                                cells, _ = run_slice(data, league, scen, mode, bait,
                                                     ivs, cap=int(cap), tensors=tensors)
                                pv_t = tensors[f'0_{mode}{bsuf}{csuf}'].reshape(4096, 9, n_opp)
                                ss_t = (tensors[f'0_{mode}{bsuf}:pogodives{csuf}'].reshape(4096, 9, n_opp)
                                        if data.get('stratSeats') == 'both' else None)
                                bad = [k for k, v in cells.items() if v[0] != int(pv_t[k[0], si, k[1]])]
                                if bad:
                                    # The plain tier cannot move under pogodives-only
                                    # overrides, so a mismatch means the PAGE is stale for
                                    # that opponent (e.g. the Aegislash (Blade) cross-battle
                                    # contamination fixed 2026-09-12). Exclude those
                                    # opponents from BOTH sides of the comparison and say so.
                                    stale = sorted({names[k[1]] for k in bad})
                                    print(f'  WARNING {Path(page).name} {scen} {mode}/{bait}/@{cap}: '
                                          f'plain tier differs from the tensor for {stale} '
                                          f'({len(bad)} cells) -- page is stale there; excluded',
                                          flush=True)
                                    drop = {k[1] for k in bad}
                                    cells = {k: v for k, v in cells.items() if k[1] not in drop}
                                us_art = artifact_us(loaded, mode, bait, cap, si)
                                us_bad = [k for k, v in cells.items()
                                          if k in us_art and v[2] != us_art[k]]
                                if us_bad:
                                    k = us_bad[0]
                                    raise SystemExit(
                                        f'{Path(page).name} {scen} {mode}/{bait}/@{cap}: live US '
                                        f'differs from the certifier artifact in {len(us_bad)} cells '
                                        f'(e.g. iv={k[0]} {names[k[1]]}: {cells[k][2]} vs '
                                        f'{us_art[k]}); US cannot move under sheet overrides, so '
                                        f'an override touched U1 / PvPoke play or the run is off '
                                        f'the production path')
                                bar = pairs(cells, 'US', 'SS')
                                live = summarize(bar, names)
                                toggle = summarize(pairs(cells, 'PP', 'SS'), names)
                                shipped = (summarize({k: (v[2], int(ss_t[k[0], si, k[1]]))
                                                      for k, v in cells.items()}, names)
                                           if ss_t is not None else None)
                                top = {k: v for k, v in bar.items() if sp[k[0]] <= TOP_SP}
                                live_top = summarize(top, names) if top else {'net': 0, 'mean': 0.0}
                                offenders = sorted(((k, v) for k, v in live['per_opp'].items()
                                                    if v['net'] < 0 or v['mean'] < 0),
                                                   key=lambda kv: (kv[1]['net'], kv[1]['mean']))
                                row = {'league': league, 'page': Path(page).name,
                                       'moveset': data['movesets'][0]['label'], 'scenario': scen,
                                       'opp_ivs': mode, 'bait': bait, 'cap': cap, 'n': live['n'],
                                       'net': live['net'], 'mean': live['mean'],
                                       'shipped_net': shipped and shipped['net'],
                                       'shipped_mean': shipped and shipped['mean'],
                                       'toggle_net': toggle['net'], 'toggle_mean': toggle['mean'],
                                       'us_artifact_cells': sum(k in us_art for k in cells),
                                       'top_sp_net': live_top['net'], 'top_sp_mean': live_top['mean'],
                                       'offenders': [{'opp': k, **v} for k, v in offenders[:8]],
                                       'bar_ok': live['net'] >= 0 and live['mean'] >= 0}
                                rows.append(row)
                                flag = '' if row['bar_ok'] else '  <-- FAIL'
                                was = (f"(was {shipped['net']:+6d})" if shipped else '(was    n/a)')
                                was_m = (f"(was {shipped['mean']:+7.3f})" if shipped else '(was     n/a)')
                                print(f"{league:5s} {row['moveset']:24s} {scen} {mode:6s}/{bait:6s}/@{cap} "
                                      f"net {live['net']:+6d} {was} "
                                      f"mean {live['mean']:+7.3f} {was_m} "
                                      f"top100 {live_top['net']:+4d}/{live_top['mean']:+6.2f} "
                                      f"toggle {toggle['net']:+6d}/{toggle['mean']:+7.3f} "
                                      f"[{time.time() - t0:.0f}s]{flag}", flush=True)
    finally:
        restore(saved, saved_sheet)
    fails = [r for r in rows if not r['bar_ok']]
    print(f'\n{len(rows)} slices, {len(fails)} fail the bar (SS vs US); stride {args.stride}; '
          f'overrides knobs={dict(knobs)} sheet={sheet}')
    for r in fails:
        offs = ', '.join(f"{o['opp']} ({o['net']:+d}, {o['mean']:+.1f})" for o in r['offenders'][:5])
        print(f"  FAIL {r['league']} {r['moveset']} {r['scenario']} {r['opp_ivs']}/{r['bait']}/@{r['cap']}: "
              f"net {r['net']:+d} mean {r['mean']:+.3f} | {offs}")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps({'args': vars(args), 'rows': rows}, indent=1))
        print(f'wrote {args.out}')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
