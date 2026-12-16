#!/usr/bin/env python
"""Re-simulate one Cramorant dive-tensor slice through the production
battle path, optionally under modified strategy knobs or sheet rows.

The retuning instrument (rebuilt 2026-09-12; the 2026-08-26 campaign's
mini_sweep.py lived in a scratchpad and was lost). A "slice" is one
(league, moveset page, start scenario, opponent-IV mode, bait mode) --
every opponent in the dive's pool x a sample of Cramorant's 4096 IV
spreads. Every cell is simmed in the certifier's three configs
(cramorant_certify.config_policies, D6): PP (pvpoke_dp on both seats),
SS (pogodives_dp on both seats, the page's strat tier) and US (U1 alone:
strat_u1_dp vs a pogodives_dp opponent). The output is directly the
strict-bar metrics for that slice, SS vs US (net win flips and mean
rating delta, plus per-opponent breakdown), and SS vs PP (the page's
toggle view, reported only).

Verification discipline (from the strict-bar campaign): at SHIPPED knobs
and with --check-tensor, every simmed PP cell must equal the rendered
page's tensor, every SS cell the page's strat tensor (a both-seat page
only, DATA.stratSeats == 'both'; a focal-only strat tensor is not SS),
and every US cell the certifier's US artifact where one exists and
samples the IV, integer-exactly, or the run aborts -- that proves the
instrument is on the production path before any variant is trusted. Stride screens
ALIAS the stamina IV axis (iv index = atk*256 + def*16 + sta, so stride 8
covers only sta {0, 8}); use a coprime stride (--stride 7, 13, 17 ...)
for screening and --stride 1 for certification.

    python scripts/cramorant_mini_sweep.py --league great \\
        --page index_m4_peck_hydro_pump_surf.html --scenario 2v2 \\
        --opp-ivs pvpoke --bait nobait --stride 13 --check-tensor
    ... --knob _POGODIVES_TANK_AGGRESSIVE=1.9 \\
        --sheet '{"(2, 2)": {"gate": "always", "tank_aggr": null, "tank_rule": "lead"}}'
    ... --opponents Corviknight,"Corviknight (Shadow)"    (subset)

Knobs are battle.py module globals; sheet rows are keys of
_POGODIVES_SHEET given as "(a, b)" strings (value null = exempt). All are
restored on exit. US cannot move under sheet or _POGODIVES_* overrides
(its focal's sheet is off, and the opponent's sheet is off against a
Cramorant); _CRAM_* knobs move PP and US alike. Runs go through
gopvpsim.battle.simulate directly and never touch the sweep cache.
Output: a JSON with per-cell scores for the three configs and a printed
summary.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

import gopvpsim.battle as B  # noqa: E402
from gopvpsim.battle import BattlePokemon, simulate  # noqa: E402
from gopvpsim.moves import get_moves  # noqa: E402
from gopvpsim.pokemon import Pokemon  # noqa: E402
from cramorant_certify import (ARTIFACT_DIR, SCENARIOS, SLICES,  # noqa: E402
                               ArtifactError, config_policies, load_artifact,
                               load_page, page_opponent)

CONFIGS = ('PP', 'SS', 'US')   # run_slice's tuple order


def parse_knob(s):
    name, _, val = s.partition('=')
    if not hasattr(B, name):
        raise SystemExit(f'unknown knob {name}')
    return name, ast.literal_eval(val)


def apply_overrides(knobs, sheet):
    saved = {n: getattr(B, n) for n, _ in knobs}
    saved_sheet = dict(B._POGODIVES_SHEET)
    for n, v in knobs:
        setattr(B, n, v)
    for k, row in sheet.items():
        B._POGODIVES_SHEET[ast.literal_eval(k)] = row
    return saved, saved_sheet


def restore(saved, saved_sheet):
    for n, v in saved.items():
        setattr(B, n, v)
    B._POGODIVES_SHEET.clear()
    B._POGODIVES_SHEET.update(saved_sheet)


def make_focal(league, fast_id, charged_ids, ivs, cap):
    """Cramorant at the given level cap (50 = league default; 51 = the
    best-buddy '@51' twin tensors, focal-only -- opponents stay at their
    page level), built the way deep_dive_lib.sweep builds the focal."""
    fm, cm = get_moves()
    p = Pokemon.at_best_level('Cramorant', *ivs, league=league,
                              max_level=float(cap))
    cp_cap = {'great': 1500, 'ultra': 2500}[league]
    return BattlePokemon.from_pokemon(
        p, dict(fm[fast_id]), [dict(cm[c]) for c in charged_ids],
        league_cp=cp_cap)


def run_slice(data, league, scenario, opp_ivs, bait, ivs, opponents=None,
              log_cells=(), cap=50, tensors=None):
    """Return {(iv, oi): (pp, ss, us)} (CONFIGS order) plus timelines for
    log_cells. ``tensors`` (the page's) let a link-less opponent be rebuilt
    and checked (cramorant_certify.page_opponent)."""
    ms = data['movesets'][0]
    si = SCENARIOS.index(scenario)
    shields = (si // 3, si % 3)
    names = data['opponents']
    opp_idx = [i for i, n in enumerate(names) if opponents is None or n in opponents]
    if opponents is not None and len(opp_idx) != len(opponents):
        raise SystemExit(f'unknown opponent(s): {set(opponents) - set(names)}')
    pols = [config_policies(c, bait) for c in CONFIGS]
    out, logs = {}, {}
    for oi in opp_idx:
        opp = page_opponent(data, league, opp_ivs, oi, tensors)
        for iv in ivs:
            cram = make_focal(league, ms['fast'], ms['charged'],
                              (data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]),
                              cap)
            want_log = (iv, oi) in log_cells
            scores = []
            for pol in pols:
                cram.reset_for_battle(shields[0], opp)
                opp.reset_for_battle(shields[1], cram)
                r = simulate(cram, opp, charged_policy_0=pol[0],
                             charged_policy_1=pol[1], log=want_log)
                scores.append(r.pvpoke_score(0))
                if want_log:
                    logs.setdefault((iv, oi), []).append(r.timeline)
            out[(iv, oi)] = tuple(scores)
    return out, logs


def pairs(cells, base, cand):
    """{cell: (base score, candidate score)} for two CONFIGS names, e.g.
    pairs(cells, 'US', 'SS') = the bar, ('PP', 'SS') = the toggle view."""
    i, j = CONFIGS.index(base), CONFIGS.index(cand)
    return {k: (v[i], v[j]) for k, v in cells.items()}


def load_us(data, league, tensors, artifact_dir=ARTIFACT_DIR):
    """(stamps, arrays) of the certifier's US artifact for the page, or
    (None, reason) when there is no usable one (missing, unfinished or
    mis-stamped: then US is simmed but not checked)."""
    try:
        return load_artifact(data, league, tensors, artifact_dir), None
    except ArtifactError as e:
        return None, str(e)


def artifact_us(loaded, opp_ivs, bait, cap, si):
    """{(iv, oi): US} from a load_us() artifact for one slice-scenario, on
    the artifact's IV sample ({} without an artifact)."""
    if loaded is None:
        return {}
    meta, art = loaded
    s = next(n for n, (m, b, _bs, c, _cs) in enumerate(SLICES)
             if (m, b, c) == (opp_ivs, bait, str(cap)))
    us = art['US'][s]
    return {(iv, oi): int(us[j, si, oi])
            for j, iv in enumerate(range(0, 4096, meta['stride']))
            for oi in range(us.shape[-1])}


def summarize(cells, names):
    a = np.array([v[0] for v in cells.values()], dtype=np.int32)
    b = np.array([v[1] for v in cells.values()], dtype=np.int32)
    gained = int(((a < 500) & (b >= 500)).sum())
    lost = int(((a >= 500) & (b < 500)).sum())
    per_opp = {}
    for (iv, oi), (x, y) in cells.items():
        d = per_opp.setdefault(names[oi], [0, 0, 0.0, 0])
        d[0] += (x < 500 <= y); d[1] += (x >= 500 > y); d[2] += y - x; d[3] += 1
    return {
        'n': int(a.size), 'net': gained - lost, 'gained': gained, 'lost': lost,
        'mean': float((b - a).mean()), 'changed': int((a != b).sum()),
        'per_opp': {k: {'net': v[0] - v[1], 'mean': v[2] / v[3], 'n': v[3]}
                    for k, v in per_opp.items()},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--website', default=str(REPO / 'userdata' / 'website'))
    ap.add_argument('--league', required=True, choices=['great', 'ultra'])
    ap.add_argument('--page', default='index.html',
                    help='moveset page file name inside cramorant-<league>-league/')
    ap.add_argument('--scenario', required=True, choices=SCENARIOS)
    ap.add_argument('--opp-ivs', default='pvpoke', choices=['pvpoke', 'rank1'])
    ap.add_argument('--bait', default='bait', choices=['bait', 'nobait'])
    ap.add_argument('--cap', default='50', choices=['50', '51'],
                    help="focal level cap: 50 (league) or 51 (the '@51' twin)")
    ap.add_argument('--stride', type=int, default=13,
                    help='IV index stride (use a coprime of 16; 1 = all 4096)')
    ap.add_argument('--iv-offset', type=int, default=0)
    ap.add_argument('--ivs', default=None,
                    help='explicit comma-separated IV indices (overrides stride)')
    ap.add_argument('--opponents', default=None,
                    help='comma-separated opponent display names (default: whole pool)')
    ap.add_argument('--knob', action='append', default=[], metavar='NAME=VALUE')
    ap.add_argument('--sheet', default=None,
                    help='JSON {"(a, b)": row-or-null} overriding _POGODIVES_SHEET rows')
    ap.add_argument('--check-tensor', action='store_true',
                    help='abort unless every cell equals the page tensor (shipped knobs only)')
    ap.add_argument('--log', default=None,
                    help='comma-separated "iv:oppname" cells to capture the PP/SS/US timelines for')
    ap.add_argument('--artifact-dir', default=str(ARTIFACT_DIR),
                    help="the certifier's US artifacts (checked when present)")
    ap.add_argument('--out', default=None)
    args = ap.parse_args()

    page = Path(args.website) / f'cramorant-{args.league}-league' / args.page
    data, tensors = load_page(page)
    names = data['opponents']
    n_opp = len(names)
    if args.ivs:
        ivs = [int(x) for x in args.ivs.split(',')]
    else:
        ivs = list(range(args.iv_offset, 4096, args.stride))
    opponents = None
    if args.opponents:
        opponents = [o.strip() for o in args.opponents.split(',')]
    log_cells = set()
    for spec in (args.log.split(',') if args.log else []):
        iv_s, _, oname = spec.partition(':')
        log_cells.add((int(iv_s), names.index(oname)))

    knobs = [parse_knob(k) for k in args.knob]
    sheet = json.loads(args.sheet) if args.sheet else {}
    if args.check_tensor and (knobs or sheet):
        raise SystemExit('--check-tensor is only meaningful at shipped knobs')
    saved, saved_sheet = apply_overrides(knobs, sheet)
    t0 = time.time()
    try:
        cells, logs = run_slice(data, args.league, args.scenario, args.opp_ivs,
                                args.bait, ivs, opponents, log_cells,
                                cap=int(args.cap), tensors=tensors)
    finally:
        restore(saved, saved_sheet)
    elapsed = time.time() - t0

    si = SCENARIOS.index(args.scenario)
    bsuf = '' if args.bait == 'bait' else ':nobait'
    csuf = '' if args.cap == '50' else '@51'
    pp_t = tensors[f'0_{args.opp_ivs}{bsuf}{csuf}'].reshape(4096, 9, n_opp)
    # The page's strat tensor is SS only on a both-seat page.
    ss_t = (tensors[f'0_{args.opp_ivs}{bsuf}:pogodives{csuf}'].reshape(4096, 9, n_opp)
            if data.get('stratSeats') == 'both' else None)
    loaded, us_why = load_us(data, args.league, tensors, Path(args.artifact_dir))
    us_art = artifact_us(loaded, args.opp_ivs, args.bait, args.cap, si)
    ref = {k: (int(pp_t[k[0], si, k[1]]),
               None if ss_t is None else int(ss_t[k[0], si, k[1]]),
               us_art.get(k)) for k in cells}
    mism = {c: [k for k in cells if ref[k][i] is not None and cells[k][i] != ref[k][i]]
            for i, c in enumerate(CONFIGS)}
    checked = {c: sum(ref[k][i] is not None for k in cells) for i, c in enumerate(CONFIGS)}

    live = summarize(pairs(cells, 'US', 'SS'), names)
    toggle = summarize(pairs(cells, 'PP', 'SS'), names)
    shipped = None
    if ss_t is not None:
        # The shipped sheet's bar: the page's SS vs this run's US (US cannot
        # move under sheet / _POGODIVES_* overrides).
        shipped = summarize({k: (cells[k][2], ref[k][1]) for k in cells}, names)
    print(f'{args.league} {data["movesets"][0]["label"]} {args.scenario} '
          f'{args.opp_ivs}/{args.bait}/@{args.cap}: {live["n"]} cells in {elapsed:.1f}s '
          f'(stride {args.stride if not args.ivs else "explicit"})')
    if knobs or sheet:
        print(f'  overrides: knobs={dict(knobs)} sheet={sheet}')
    if shipped is not None:
        print(f'  SHIPPED (page SS vs US): net {shipped["net"]:+d} mean {shipped["mean"]:+.3f}')
    else:
        print('  SHIPPED: n/a (the page has no both-seat strat tensor)')
    print(f'  THIS RUN (SS vs US): net {live["net"]:+d} mean {live["mean"]:+.3f} '
          f'changed {live["changed"]}')
    print(f'  toggle   (SS vs PP): net {toggle["net"]:+d} mean {toggle["mean"]:+.3f} '
          f'changed {toggle["changed"]} (reported, not the bar)')
    if mism['PP']:
        print(f'  WARNING: PP differs from the tensor in {len(mism["PP"])} '
              f'cells -- page is not today\'s engine/gamemaster; do not trust deltas')
    if mism['US']:
        print(f'  WARNING: US differs from the certifier artifact in {len(mism["US"])} '
              f'cells -- an override touched U1 or PvPoke play, or the artifact is stale')
    if us_why:
        print(f'  US artifact: not checked ({us_why.split(";")[0]})')
    if args.check_tensor:
        print('  tensor check: ' + ', '.join(
            f'{c} {checked[c] - len(mism[c])}/{checked[c]}' for c in CONFIGS)
            + ' integer-exact')
        if ss_t is None:
            print('  (SS not checkable: the page\'s strat tensor is focal-only)')
        bad = [(c, k) for c in CONFIGS for k in mism[c]]
        if bad:
            for c, k in bad[:10]:
                print(f'    {c} iv={k[0]} {names[k[1]]}: live {cells[k]} reference {ref[k]}')
            raise SystemExit('instrument is NOT on the production path; aborting')
    worst = sorted(live['per_opp'].items(), key=lambda kv: (kv[1]['net'], kv[1]['mean']))[:8]
    print('  worst opponents (this run, SS vs US): ' + ', '.join(
        f"{k} ({v['net']:+d}, {v['mean']:+.1f})" for k, v in worst))
    if (knobs or sheet) and shipped is not None:
        delta = {k: (live['per_opp'][k]['net'] - shipped['per_opp'][k]['net'],
                     live['per_opp'][k]['mean'] - shipped['per_opp'][k]['mean'])
                 for k in live['per_opp']}
        moved = sorted((k for k in delta if delta[k] != (0, 0.0)),
                       key=lambda k: delta[k][0])
        print('  vs shipped, opponents that moved: ' + ', '.join(
            f"{k} ({delta[k][0]:+d}, {delta[k][1]:+.1f})" for k in moved[:12]))
    for (iv, oi), tls in logs.items():
        for ci, (tier, tl) in enumerate(zip(CONFIGS, tls)):
            print(f'\n--- timeline iv={iv} ({data["ivA"][iv]}/{data["ivD"][iv]}/'
                  f'{data["ivS"][iv]}) vs {names[oi]} [{tier}] score '
                  f'{cells[(iv, oi)][ci]}')
            print('\n'.join(tl))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps({
            'args': vars(args), 'elapsed_s': elapsed, 'live': live,
            'toggle': toggle, 'shipped': shipped,
            'mismatches': {c: len(v) for c, v in mism.items()},
            'cells': [{'iv': k[0], 'opp': names[k[1]],
                       **{c.lower(): v[i] for i, c in enumerate(CONFIGS)},
                       'tensor_pp': ref[k][0], 'tensor_ss': ref[k][1],
                       'artifact_us': ref[k][2]}
                      for k, v in cells.items()]}, indent=1))
        print(f'\nwrote {args.out}')


if __name__ == '__main__':
    main()
