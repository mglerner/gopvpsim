#!/usr/bin/env python
"""Certify the PoGoDives Cramorant strategy sheet against the strict bar,
at FULL resolution, from the rendered dive pages' score tensors.

The bar (Michael, 2026-08-25; docs/validations/cramorant_strict_bar_
2026_08_26.md): for EVERY start scenario, in EVERY slice = (league x
moveset page x opponent-IV mode x bait mode x level cap), the PoGoDives
tier must be >= 0 on BOTH mean rating delta and net win flips versus the
plain-PvPoke tier. A slice-scenario is a "cell"; no negative cell ships.

Why tensors: every rendered Cramorant dive page embeds the full
4096-IV x 9-scenario x pool score tensor for both tiers, both opp-IV
modes, both bait modes and both caps (16 tensors), so the whole grid --
5 movesets x 2 leagues x 2 x 2 x 2 x 9 = 720 cells -- is a few seconds
of numpy, and it is the SAME data the pages show readers. The 2026-09-10
re-verify ran the lab instead (1 moveset, 1 IV spread, its own metric)
and could not be compared to the bar; this replaces that.

Also reported, per cell: the per-opponent offenders (any opponent whose
own net flips or mean delta is negative), a top-100-stat-product lens
(the 2026-08-26 skeptic lens), and an exemption check: scenarios the
sheet maps to None (plain PvPoke) must be byte-identical between tiers.

    python scripts/cramorant_certify.py [--website DIR] [--league both]
        [--out JSON] [--selftest N]

--selftest N re-simulates N random (IV, opponent, scenario) cells per
league through the production battle path and asserts integer equality
with the tensor -- the instrument check (stride screens alias the sta
axis, so full tensors are the only complete data; but a tensor is only
as good as its provenance, and this proves it is today's engine).
Exit code 1 if any cell fails the bar or the exemption check.

PUBLISH GUARD (2026-09-27; a new moveset page must not ship uncertified):
--out also records every certified page as "<league>/<file>" -> the page's
sha256 and moveset label. --check-record JSON then certifies NOTHING; it
re-globs the rendered pages and exits 1 unless every current page
(cramorant-<league>-league/index*.html) has a record entry with the SAME
sha256, and the record itself is clean (0 bar failures, 0 exemption
violations, 0 selftest mismatches). Contract: a passing check means "the
exact bytes a reader would be served were certified against the strict
bar". It says nothing about whether the tensors are today's engine --
that is --selftest's job, run when the record is written (the record
carries 'selftest_n' so a publisher can see whether it was).

    python scripts/cramorant_certify.py --out REC.json [--selftest N]
    python scripts/cramorant_certify.py --check-record REC.json
"""
from __future__ import annotations

import argparse
import base64
import glob
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
sys.path.insert(0, str(REPO / 'scripts'))

SCENARIOS = ['0v0', '0v1', '0v2', '1v0', '1v1', '1v2', '2v0', '2v1', '2v2']
OPP_IV_MODES = ('pvpoke', 'rank1')
BAITS = (('bait', ''), ('nobait', ':nobait'))
CAPS = (('50', ''), ('51', '@51'))
TOP_SP = 100


def load_page(path):
    """(data, {key: np.ndarray[4096*9*n_opp] uint16}) from a dive page."""
    html = Path(path).read_text()
    m = re.search(r'<script>var DATA = (\{.*?\});\nvar SCORES_GZ = (\{.*?\});\n',
                  html, re.S)
    if not m:
        raise SystemExit(f'{path}: no DATA/SCORES_GZ block')
    data = json.loads(m.group(1))
    tensors = {}
    for k, b64 in json.loads(m.group(2)).items():
        raw = gzip.decompress(base64.b64decode(b64))
        tensors[k] = np.frombuffer(raw, dtype='<u2')
    return data, tensors


def species_from_link(link):
    """(speciesName, is_shadow) for a dive-page oppLink, via its PvPoke
    speciesId -- robust to moveset-variant display names such as
    'Thievul (Sucker Punch / Night Slash+Icy Wind)'."""
    from gopvpsim.data import load_gamemaster
    sid = link['id']
    shadow = sid.endswith('_shadow')
    if shadow:
        sid = sid[:-len('_shadow')]
    by_id = species_from_link._by_id
    if by_id is None:
        by_id = species_from_link._by_id = {
            p['speciesId']: p['speciesName'] for p in load_gamemaster()['pokemon']}
    return by_id[sid], shadow


species_from_link._by_id = None


# Focal IV indices at which a reconstructed (link-less, spec-less) opponent
# is re-simmed against the page's plain-PvPoke tensor, every scenario.
GUARD_IVS = (0, 2047, 4095)
_GUARDED = set()


class PageOpponentError(RuntimeError):
    """A page opponent cannot be rebuilt soundly. An Exception, not
    SystemExit: statfx_lab builds opponents inside Pool workers, and
    multiprocessing.pool.worker only forwards Exception (a SystemExit
    kills the worker and the run hangs)."""


def page_opponent_spec(data, league, mode, oi, tensors=None):
    """(species, shadow, fast, charged, ivs) of page opponent ``oi`` at
    opponent-IV ``mode``, as the bake simmed it (PLAN2 C1, the lab's
    make_opp port). Sources, first hit wins:

    1. ``DATA.oppSpecs`` (two-tier pages from PLAN2 P1 on);
    2. ``DATA.oppLinks`` (None for a one-charged-move opponent);
    3. rebuilt from the display name the way the bake builds it:
       ``parse_opponent_spec`` + ``get_default_moveset`` +
       ``resolve_opp_ivs``. Only this path is guarded: on first use per
       (page, opponent, mode) it re-sims the opponent's plain-PvPoke column
       at GUARD_IVS x every scenario against ``tensors`` and raises
       PageOpponentError, naming the opponent, on any difference (or when
       ``tensors`` is None).
    """
    from deep_dive_rendering import parse_mode
    base = parse_mode(mode)[0]
    specs = data.get('oppSpecs')
    spec = specs[oi] if specs else None
    if spec and spec.get('fast'):
        return (spec['species'], spec['shadow'], spec['fast'],
                list(spec['charged']), tuple(spec['byOppIv'][base]['ivs']))
    link = data['oppLinks'][oi]
    if link is not None:
        mv = link['moves'].split('-')
        clean, shadow = species_from_link(link)
        return clean, shadow, mv[0], mv[1:], tuple(link['byMode'][mode]['ivs'])
    from deep_dive_lib.opponents import parse_opponent_spec, resolve_opp_ivs
    from gopvpsim.data import get_default_moveset
    name = data['opponents'][oi]
    clean, variant, shadow = parse_opponent_spec(name)
    if variant is not None:
        raise PageOpponentError(f'{name}: opponent variant {variant!r} '
                                f'cannot be rebuilt without the page oppSpecs')
    fast, charged = get_default_moveset(clean, league=league, shadow=shadow)
    spec = (clean, shadow, fast, list(charged),
            tuple(resolve_opp_ivs(clean, league, shadow, base)))
    key = (league, data['species'], data['movesets'][0]['label'], name, base)
    if key not in _GUARDED:
        _guard_opponent(data, league, base, oi, spec, tensors)
        _GUARDED.add(key)
    return spec


def _guard_opponent(data, league, base, oi, spec, tensors):
    """Raise PageOpponentError unless ``spec`` reproduces the page's
    plain-PvPoke tensor ``0_<base>`` at GUARD_IVS x every scenario."""
    from gopvpsim.battle import pvpoke_dp, simulate
    from cramorant_policy_lab import make_bp
    name = data['opponents'][oi]
    key = f'0_{base}'
    if tensors is None or key not in tensors:
        raise PageOpponentError(f'{name}: no oppLinks/oppSpecs entry; '
                                f'rebuilding it needs the page tensor {key} '
                                f'to check against')
    pv = tensors[key].reshape(4096, 9, len(data['opponents']))
    ms = data['movesets'][0]
    focal_shadow = (data.get('focalLink') or {}).get('id', '').endswith('_shadow')
    opp = make_bp(spec[0], league, spec[1], spec[2], spec[3], ivs=spec[4])
    bad = []
    for iv in GUARD_IVS:
        me = make_bp(data['species'], league, focal_shadow, ms['fast'],
                     ms['charged'],
                     ivs=(data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]))
        for si in range(9):
            me.reset_for_battle(si // 3, opp)
            opp.reset_for_battle(si % 3, me)
            got = simulate(me, opp, charged_policy_0=pvpoke_dp,
                           charged_policy_1=pvpoke_dp).pvpoke_score(0)
            if got != int(pv[iv, si, oi]):
                bad.append((iv, SCENARIOS[si], int(pv[iv, si, oi]), got))
    if bad:
        raise PageOpponentError(f'{name} ({base}): rebuilt opponent does '
                                f'not match the page tensor {key} at {bad}')


def page_opponent(data, league, mode, oi, tensors=None):
    """Page opponent ``oi`` as a BattlePokemon (``page_opponent_spec``)."""
    from cramorant_policy_lab import make_bp
    s = page_opponent_spec(data, league, mode, oi, tensors)
    return make_bp(s[0], league, s[1], s[2], s[3], ivs=s[4])


def exempt_scenarios():
    """Start scenarios the shipped sheet maps to None (plain PvPoke)."""
    from gopvpsim.battle import _POGODIVES_SHEET
    return {f'{a}v{b}' for (a, b), row in _POGODIVES_SHEET.items()
            if row is None}


def cell_stats(pv, pg, n_opp, si, iv_mask=None):
    """Bar metrics for one scenario: pv/pg are [4096, 9, n_opp] views."""
    a = pv[:, si, :]
    b = pg[:, si, :]
    if iv_mask is not None:
        a, b = a[iv_mask], b[iv_mask]
    a = a.astype(np.int32)
    b = b.astype(np.int32)
    gained = int(((a < 500) & (b >= 500)).sum())
    lost = int(((a >= 500) & (b < 500)).sum())
    return {'net': gained - lost, 'gained': gained, 'lost': lost,
            'mean': float((b - a).mean()),
            'changed': int((a != b).sum()),
            'cells': int(a.size)}


def per_opponent(pv, pg, opponents, si):
    a = pv[:, si, :].astype(np.int32)
    b = pg[:, si, :].astype(np.int32)
    out = []
    for oi, name in enumerate(opponents):
        x, y = a[:, oi], b[:, oi]
        net = int(((x < 500) & (y >= 500)).sum()) - int(((x >= 500) & (y < 500)).sum())
        mean = float((y - x).mean())
        if net < 0 or mean < 0:
            out.append({'opp': name, 'net': net, 'mean': round(mean, 3)})
    return sorted(out, key=lambda d: (d['net'], d['mean']))


def certify_page(path, league, exempt):
    data, tensors = load_page(path)
    n_opp = len(data['opponents'])
    shape = (4096, 9, n_opp)
    ms = data['movesets'][0]['label']
    sp = np.asarray(data['spRanks'])
    top = sp <= TOP_SP
    cells = []
    for mode in OPP_IV_MODES:
        for bait, bsuf in BAITS:
            for cap, csuf in CAPS:
                kpv = f'0_{mode}{bsuf}{csuf}'
                kpg = f'0_{mode}{bsuf}:pogodives{csuf}'
                if kpv not in tensors or kpg not in tensors:
                    raise SystemExit(f'{path}: missing tensor {kpv} / {kpg}')
                pv = tensors[kpv].reshape(shape)
                pg = tensors[kpg].reshape(shape)
                for si, scen in enumerate(SCENARIOS):
                    st = cell_stats(pv, pg, n_opp, si)
                    st_top = cell_stats(pv, pg, n_opp, si, top)
                    cell = {
                        'league': league, 'moveset': ms, 'page': Path(path).name,
                        'opp_ivs': mode, 'bait': bait, 'cap': cap,
                        'scenario': scen, **st,
                        'top_sp_net': st_top['net'], 'top_sp_mean': st_top['mean'],
                        'exempt': scen in exempt,
                        'offenders': per_opponent(pv, pg, data['opponents'], si),
                    }
                    cell['bar_ok'] = st['net'] >= 0 and st['mean'] >= 0
                    cell['exempt_ok'] = (not cell['exempt']) or st['changed'] == 0
                    cells.append(cell)
    return cells


def selftest(path, league, n, seed=0):
    """Re-sim n random cells per tier and compare with the tensor."""
    from gopvpsim.battle import pogodives_dp, pvpoke_dp, simulate
    from cramorant_policy_lab import make_bp
    data, tensors = load_page(path)
    n_opp = len(data['opponents'])
    shape = (4096, 9, n_opp)
    rng = np.random.default_rng(seed)
    ms = data['movesets'][0]
    bad = 0
    for _ in range(n):
        iv = int(rng.integers(4096)); oi = int(rng.integers(n_opp))
        si = int(rng.integers(9)); mode = OPP_IV_MODES[int(rng.integers(2))]
        bait, bsuf = BAITS[int(rng.integers(2))]
        pv = tensors[f'0_{mode}{bsuf}'].reshape(shape)
        pg = tensors[f'0_{mode}{bsuf}:pogodives'].reshape(shape)
        cram = make_bp('Cramorant', league, False, ms['fast'], ms['charged'],
                       ivs=(data['ivA'][iv], data['ivD'][iv], data['ivS'][iv]))
        opp = page_opponent(data, league, mode, oi, tensors)
        shields = (si // 3, si % 3)
        got = []
        for pol in (pvpoke_dp, pogodives_dp):
            cram.reset_for_battle(shields[0], opp)
            opp.reset_for_battle(shields[1], cram)
            import functools
            cp = pol if bait == 'bait' else functools.partial(pol, bait_shields=False)
            r = simulate(cram, opp, charged_policy_0=cp, charged_policy_1=pvpoke_dp)
            got.append(r.pvpoke_score(0))
        want = (int(pv[iv, si, oi]), int(pg[iv, si, oi]))
        if tuple(got) != want:
            bad += 1
            print(f'  SELFTEST MISMATCH {league} {ms["label"]} iv={iv} '
                  f'{data["opponents"][oi]} {SCENARIOS[si]} {mode}/{bait}: '
                  f'tensor {want} live {tuple(got)}')
    print(f'  selftest {league} {Path(path).name}: {n - bad}/{n} cells '
          f'integer-exact')
    return bad


def page_key(path):
    """Record key for a rendered page: '<league>/<file name>'."""
    path = Path(path)
    league = path.parent.name.removeprefix('cramorant-').removesuffix('-league')
    return f'{league}/{path.name}'


def page_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_record(record, website, leagues):
    """Problems (list of strings; empty = pass) with publishing the pages
    currently rendered under ``website`` on the strength of ``record``."""
    probs = []
    for k in ('bar_failures', 'exemption_violations', 'selftest_mismatches'):
        if record.get(k, 1):
            probs.append(f'record is not clean: {k} = {record.get(k)}')
    certified = record.get('pages')
    if not isinstance(certified, dict):
        return probs + ['record has no page hashes (written before the '
                        'publish guard); re-run the certifier with --out']
    n = 0
    for league in leagues:
        for p in sorted(glob.glob(f'{website}/cramorant-{league}-league/index*.html')):
            n += 1
            key = page_key(p)
            rec = certified.get(key)
            if rec is None:
                probs.append(f'{key}: rendered page has no certification entry')
            elif rec.get('sha256') != page_sha256(p):
                probs.append(f'{key}: page changed since it was certified')
    if n == 0:
        probs.append(f'no rendered cramorant pages under {website}')
    return probs


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--website', default=str(REPO / 'userdata' / 'website'))
    ap.add_argument('--league', default='both', choices=['great', 'ultra', 'both'])
    ap.add_argument('--out', default=None, help='JSON path for the full cell list')
    ap.add_argument('--selftest', type=int, default=0, metavar='N',
                    help='re-sim N random cells per page against the tensor')
    ap.add_argument('--check-record', default=None, metavar='JSON',
                    help='publish guard: verify every rendered page is in this '
                         '--out record, unchanged, and the record is clean')
    args = ap.parse_args()
    leagues = ['great', 'ultra'] if args.league == 'both' else [args.league]
    if args.check_record:
        probs = check_record(json.loads(Path(args.check_record).read_text()),
                             args.website, leagues)
        for pr in probs:
            print(f'  UNCERTIFIED: {pr}')
        print('certification record check: '
              + ('FAIL' if probs else 'OK (every rendered page certified)'))
        sys.exit(1 if probs else 0)
    exempt = exempt_scenarios()
    cells, selftest_bad, page_hashes = [], 0, {}
    for league in leagues:
        pages = sorted(glob.glob(f'{args.website}/cramorant-{league}-league/index*.html'))
        if not pages:
            raise SystemExit(f'no rendered cramorant-{league}-league pages under {args.website}')
        for p in pages:
            page_cells = certify_page(p, league, exempt)
            cells.extend(page_cells)
            page_hashes[page_key(p)] = {'sha256': page_sha256(p),
                                  'moveset': page_cells[0]['moveset']}
            if args.selftest:
                selftest_bad += selftest(p, league, args.selftest)

    fails = [c for c in cells if not c['bar_ok']]
    exempt_fails = [c for c in cells if not c['exempt_ok']]
    live = [c for c in cells if not c['exempt']]
    print(f'\n{len(cells)} cells ({len(live)} live-row, {len(cells) - len(live)} exempt); '
          f'exempt scenarios: {sorted(exempt)}')
    print(f'bar failures: {len(fails)}   exemption violations: {len(exempt_fails)}')
    # Per-scenario roll-up across slices: worst mean / worst net / total net.
    print(f"\n{'league':6s} {'scen':4s} {'slices':>6s} {'min mean':>9s} {'min net':>8s} "
          f"{'total net':>10s} {'min top100 mean':>15s} {'min top100 net':>14s}")
    for league in leagues:
        for scen in SCENARIOS:
            cs = [c for c in cells if c['league'] == league and c['scenario'] == scen]
            print(f"{league:6s} {scen:4s} {len(cs):6d} {min(c['mean'] for c in cs):9.3f} "
                  f"{min(c['net'] for c in cs):8d} {sum(c['net'] for c in cs):10d} "
                  f"{min(c['top_sp_mean'] for c in cs):15.3f} "
                  f"{min(c['top_sp_net'] for c in cs):14d}")
    if fails:
        print('\nFAILING CELLS (bar):')
        for c in sorted(fails, key=lambda c: (c['net'], c['mean'])):
            offs = ', '.join(f"{o['opp']} ({o['net']:+d}, {o['mean']:+.2f})"
                             for o in c['offenders'][:6])
            print(f"  {c['league']} {c['moveset']:18s} {c['opp_ivs']}/{c['bait']}/@{c['cap']} "
                  f"{c['scenario']}: net {c['net']:+d} mean {c['mean']:+.3f}  offenders: {offs}")
    if exempt_fails:
        print('\nEXEMPTION VIOLATIONS (tiers differ in a None row):')
        for c in exempt_fails:
            print(f"  {c['league']} {c['moveset']} {c['opp_ivs']}/{c['bait']}/@{c['cap']} "
                  f"{c['scenario']}: {c['changed']} cells differ")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(
            {'cells': cells, 'exempt': sorted(exempt),
             'bar_failures': len(fails), 'exemption_violations': len(exempt_fails),
             'selftest_mismatches': selftest_bad,
             'selftest_n': args.selftest, 'pages': page_hashes}, indent=1))
        print(f'\nwrote {args.out}')
    sys.exit(1 if (fails or exempt_fails or selftest_bad) else 0)


if __name__ == '__main__':
    main()
