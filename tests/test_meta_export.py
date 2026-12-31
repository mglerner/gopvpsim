"""scripts/meta_export.py: the .pgdx CORE / SCORES files (docs/meta_export_format.md).

Synthetic states are tiny and hand-checkable: a handful of Azumarill spreads
(IV-floored shape: n is not 4096 and not a multiple of 8, rows not in IV
order), two real opponents, two shield scenarios, the four opponent-IV modes.
Spread rows are built from gopvpsim's own iv_rank so the exporter's
consistency checks pass. The local_artifacts test exports one real blob and
compares every decoded value with it.
"""
import ast
import copy
import gzip
import json
import pickle
import re

import numpy as np
import pytest

from tests.conftest import REPO_ROOT, load_deep_dive, load_script

ME = load_script('meta_export')

from gopvpsim import pokemon as P  # noqa: E402  (after meta_export put src/ on sys.path)

SPECIES, LEAGUE = 'Azumarill', 'great'
OPPS = ['Azumarill', 'Registeel']
SCEN = [(1, 1), (0, 2)]
MODES = ['pvpoke', 'pvpoke:nobait', 'rank1', 'rank1:nobait']
# 7 rows, deliberately not in IV order and without the SP-rank-1 spread
IVS = [(15, 15, 15), (0, 14, 15), (5, 10, 12), (10, 5, 3), (15, 0, 0), (8, 8, 8), (3, 14, 1)]


def _meta(ivs, max_level=None):
    ix = {(e['atk_iv'], e['def_iv'], e['sta_iv']): e
          for e in P.iv_rank(SPECIES, league=LEAGUE, max_level=max_level)}
    return [[a, d, s, ix[(a, d, s)]['level'], ix[(a, d, s)]['cp'], ix[(a, d, s)]['atk'],
             ix[(a, d, s)]['def_'], ix[(a, d, s)]['hp']] for a, d, s in ivs]


def _scores(n, seed):
    """Per mode a flat [spread][scenario][opponent] list; row 0 ties everywhere,
    row 1 has the extremes; nobait modes mostly copy their bait mode."""
    rng = np.random.default_rng(seed)
    C = len(SCEN) * len(OPPS)
    out = {}
    for m in ('pvpoke', 'rank1'):
        S = rng.integers(0, 1001, size=(n, C))
        S[0] = 500
        S[1, 0], S[1, 1], S[2, 0], S[2, 1] = 0, 1000, 499, 501
        nb = S.copy()
        nb[3:5] = rng.integers(0, 1001, size=(2, C))
        out[m], out[m + ':nobait'] = S.reshape(-1).tolist(), nb.reshape(-1).tolist()
    return out


def make_state(ivs=IVS, seed=1, l51=False, noop=True, scores=None):
    sweep_cache = load_script('sweep_cache')
    md = {'label': 'BUBBLE / ICE_BEAM, PLAY_ROUGH', 'meta': _meta(ivs),
          'scores': scores if scores is not None else _scores(len(ivs), seed)}
    if l51:
        md['meta_l51'] = _meta(ivs, 51.0)
        md['scores_l51'] = _scores(len(ivs), seed + 100)
    return {'species': SPECIES, 'shadow': False, 'league': LEAGUE, 'cup': None,
            'opp_iv_modes': list(MODES), 'shield_scenarios': list(SCEN),
            'opponent_names': list(OPPS), 'opponent_label': 'synthetic',
            'opp_movesets': [('BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH']),
                             ('LOCK_ON', ['FLASH_CANNON', 'ZAP_CANNON'])],
            'opponent_variant_registry': {}, 'threshold_registry': None,
            'best_buddy': {'active': l51, 'noop': noop, 'alt_cap': 51.0},
            'moveset_data': [md],
            'bake_stamp': {'engine_hash': sweep_cache.engine_hash(),
                           'gamemaster_hash': sweep_cache.gamemaster_hash()}}


def _blob_scores(state, mode, variant='default'):
    """Blob scores as [opp][scen][spread]."""
    md = state['moveset_data'][0]
    meta = md['meta' if variant == 'default' else 'meta_l51']
    sc = md['scores' if variant == 'default' else 'scores_l51'][mode]
    return np.asarray(sc).reshape(len(meta), len(SCEN), len(OPPS)).transpose(2, 1, 0)


@pytest.fixture(scope='module')
def built():
    st = make_state()
    core_b = ME.build_core(st, 0)
    sc_b = ME.build_scores(st, 0, core_bytes=core_b)
    return st, core_b, sc_b


def test_core_round_trip_is_exact(built):
    st, core_b, _ = built
    core = ME.read_core(core_b)
    h, sp = core['header'], core['spreads']
    meta = np.asarray(st['moveset_data'][0]['meta'])
    n = len(IVS)
    assert h['n_spreads'] == n == 7 and h['opponent_names'] == OPPS
    assert [s['label'] for s in h['scenarios']] == ['1v1', '0v2']
    assert h['mode_opp_iv_setting'] == {'pvpoke': 'pvpoke', 'pvpoke:nobait': 'pvpoke',
                                        'rank1': 'rank1', 'rank1:nobait': 'rank1'}
    # spread table: stored IVs (row order kept), stats bit-identical to the blob meta
    assert list(zip(sp['atk_iv'], sp['def_iv'], sp['hp_iv'])) == IVS
    assert np.array_equal(sp['level_x2'] / 2, meta[:, 3]) and np.array_equal(sp['cp'], meta[:, 4])
    assert np.array_equal(sp['atk'], meta[:, 5]) and np.array_equal(sp['def'], meta[:, 6])
    assert np.array_equal(sp['hp'], meta[:, 7])
    base = P.get_species(SPECIES)
    assert sp['raw_atk'].tolist() == [(base['atk'] + a) * P.CPM[lv] for (a, _, _), lv in
                                      zip(IVS, meta[:, 3].tolist())]
    ranks = {(e['atk_iv'], e['def_iv'], e['sta_iv']): e['rank'] for e in P.iv_rank(SPECIES)}
    assert sp['sp_rank'].tolist() == [ranks[iv] for iv in IVS]
    # classes: exact, ties at exactly 500 (row 0) are ties, 499 loss, 501 win
    for m in h['modes']:
        B = _blob_scores(st, m['name'])
        assert np.array_equal(core['outcome'][m['index']], np.sign(B - 500) + 1)
    assert (core['outcome'][:, :, :, 0] == 1).all()
    assert not core['win'][:, :, :, 0].any() and core['notloss'][:, :, :, 0].all()
    o0 = core['outcome'][0]                    # pvpoke, [opp][scen][spread]
    assert (o0[0, 0, 1], o0[1, 0, 1], o0[0, 0, 2], o0[1, 0, 2]) == (0, 2, 0, 2)
    assert {0, 1, 2} <= set(np.unique(core['outcome']).tolist())


def test_scores_round_trip_is_exact(built):
    st, core_b, sc_b = built
    core = ME.read_core(core_b)
    dec = ME.read_scores(sc_b, core)
    for m in core['header']['modes']:
        assert np.array_equal(dec['scores'][m['index']], _blob_scores(st, m['name']))
    # non-trivial: both real outcome codes and escapes occur, and nobait reuses bait codes
    codes = dec['header']['codes']
    n_scores = len(IVS) * len(SCEN) * len(OPPS)
    assert 0 < codes[0]['escapes'] < n_scores
    assert [c['ref'] for c in codes] == [None, 'pvpoke', None, 'rank1']


def test_reference_rows_and_iv_floor_shape():
    # add the PvPoke default spread so one reference is present and one absent
    _, a, d, s = P.pvpoke_default_ivs(SPECIES, LEAGUE)
    r1 = P.iv_rank(SPECIES)[0]
    ivs = [iv for iv in IVS if iv != (a, d, s)] + [(a, d, s)]
    assert (r1['atk_iv'], r1['def_iv'], r1['sta_iv']) not in ivs
    st = make_state(ivs=ivs)
    core = ME.read_core(ME.build_core(st, 0))
    ref = {r['name']: r for r in core['header']['references']}
    assert ref['sp_rank_1']['row'] is None and (core['ref_scores'][0] == -1).all()
    row = ref['pvpoke_default']['row']
    assert row == len(ivs) - 1
    for m in core['header']['modes']:
        assert np.array_equal(core['ref_scores'][1, m['index']], _blob_scores(st, m['name'])[..., row])
    # bit rows are padded per row: 2 planes x 4 modes x 1 byte per (opp, scen)
    out = next(x for x in core['header']['sections'] if x['name'] == 'outcomes')
    assert out['shape'] == [2, 2, 2, 4, len(ivs)] and out['raw_bytes'] == 2 * 2 * 2 * 4 * 1


@pytest.mark.parametrize('how', ['truncated', 'extended', 'magic', 'header_byte', 'section_byte',
                                 'length_field'])
def test_corrupt_files_are_rejected(built, how):
    _, core_b, _ = built
    b = bytearray(core_b)
    hs = int.from_bytes(b[8:12], 'little')
    h, _, _ = ME.unpack(core_b)
    data0 = (ME.PREAMBLE + hs + 7) // 8 * 8
    out = next(x for x in h['sections'] if x['name'] == 'outcomes')
    if how == 'truncated':
        b = b[:-1]
    elif how == 'extended':
        b += b'\0'
    elif how == 'magic':
        b[0:4] = b'GPX1'
    elif how == 'header_byte':
        b[ME.PREAMBLE + hs // 2] ^= 0x10
    elif how == 'section_byte':
        b[data0 + out['offset'] + out['stored_bytes'] // 2] ^= 0x01
    elif how == 'length_field':
        b[12] ^= 0x01                      # header raw length
    with pytest.raises(ME.PgdxError):
        ME.read_core(bytes(b))


def _with_header(buf, edit):
    """Re-pack ``buf`` with its header dict edited by ``edit`` (payload bytes
    untouched, header CRC32 / lengths recomputed): every deflate stream stays
    valid, so only the code's own checks can catch the edit."""
    h, _, _ = ME.unpack(buf)
    hs = int.from_bytes(buf[8:12], 'little')
    payload = buf[(ME.PREAMBLE + hs + 7) // 8 * 8:-ME.TRAILER]
    edit(h)
    hjson = json.dumps(h, separators=(',', ':')).encode('ascii')
    hz = ME.zlib.compress(hjson, 9)
    pre = ME.MAGIC + ME.struct.pack('<IIII', ME.CONTAINER_VERSION, len(hz), len(hjson),
                                    ME.zlib.crc32(hjson)) + hz
    pre += b'\0' * (-len(pre) % 8)
    return pre + payload + ME.struct.pack('<I', len(pre) + len(payload) + ME.TRAILER) + ME.TRAILER_TAG


def _with_outcomes(core_b, edit):
    """Re-pack a CORE file with its outcome bit planes edited by ``edit``
    (bool array [opp][scen][plane][mode][spread]); all CRCs recomputed."""
    h, raw, _ = ME.unpack(core_b)
    secs = []
    for s in h['sections']:
        r = raw[s['name']]
        if s['name'] == 'outcomes':
            a = ME._array(s, r).copy()
            edit(a)
            r = np.packbits(a, axis=-1, bitorder='big').tobytes()
        secs.append((s['name'], s['dtype'], s['shape'], r))
    return ME.pack({k: v for k, v in h.items() if k not in ('sections', 'data_bytes')}, secs)


def test_repack_helper_is_faithful(built):
    # positive control for the integrity tests below: a no-op edit decodes
    _, core_b, sc_b = built
    core = ME.read_core(_with_header(core_b, lambda h: None))
    ME.read_scores(_with_header(sc_b, lambda h: None), core)
    assert ME.read_core(_with_outcomes(core_b, lambda a: None))['header_crc32'] == core['header_crc32']


def test_integrity_checks_each_fire_on_valid_deflate(built):
    """Each check rejects a file whose deflate streams are all valid."""
    _, core_b, sc_b = built
    core = ME.read_core(core_b)

    def bump_crc(h):
        h['sections'][0]['crc32'] = (h['sections'][0]['crc32'] + 1) & 0xFFFFFFFF
    with pytest.raises(ME.PgdxError, match='CRC32'):
        ME.read_core(_with_header(core_b, bump_crc))
    with pytest.raises(ME.PgdxError, match='data length'):
        ME.read_core(_with_header(core_b, lambda h: h.update(data_bytes=h['data_bytes'] + 8)))
    # a v1 file (before the strat tier, PLAN2 P5) is refused by the v2 reader
    with pytest.raises(ME.PgdxError, match='expected pgdx-core v2, got pgdx-core v1'):
        ME.read_core(_with_header(core_b, lambda h: h.update(version=1)))
    b = bytearray(core_b)
    b[16] ^= 0x01                                   # header CRC32 field
    with pytest.raises(ME.PgdxError, match='header length / CRC32'):
        ME.read_core(bytes(b))
    b = bytearray(core_b)
    b[4] = 2                                        # container version
    with pytest.raises(ME.PgdxError, match='container version'):
        ME.read_core(bytes(b))
    with pytest.raises(ME.PgdxError, match='decoded scores CRC32'):
        ME.read_scores(_with_header(sc_b, lambda h: h.update(
            decoded_scores_crc32=(h['decoded_scores_crc32'] + 1) & 0xFFFFFFFF)), core)

    def win_without_notloss(a):                     # a loss cell gets only its win bit
        o, s_, m, i = map(int, np.argwhere(~a[:, :, 1])[0])
        a[o, s_, 0, m, i] = True
    with pytest.raises(ME.PgdxError, match='win bit set'):
        ME.read_core(_with_outcomes(core_b, win_without_notloss))


def test_scores_must_agree_with_the_core_class_planes(built):
    # a loss turned into a tie in CORE; the SCORES file re-pointed at the new
    # CORE header so only the class-vs-plane check stands between them
    _, core_b, sc_b = built

    def loss_to_tie(a):
        o, s_, m, i = map(int, np.argwhere(~a[:, :, 1])[0])
        a[o, s_, 1, m, i] = True
    bad = ME.read_core(_with_outcomes(core_b, loss_to_tie))
    sc2 = _with_header(sc_b, lambda h: h.update(core_header_crc32=bad['header_crc32']))
    with pytest.raises(ME.PgdxError, match='disagree with the CORE'):
        ME.read_scores(sc2, bad)


def test_outcome_codes_pin_the_score_formula():
    # hand-computed: win at focal HP 120, 30 damage taken: floor(500 + 500*90/120) = 875;
    # loss dealing 90 of 150 opponent HP: floor(500*90/150) = 300
    S = np.array([[875, 300, 500]])
    codes, esc = ME.encode_outcomes(S, np.array([120, 120, 120]), np.array([150]))
    assert esc == 0
    assert codes.tolist() == [[(ME.WIN << 12) | 30, (ME.LOSS << 12) | 90, ME.TIE << 12]]
    assert ME.decode_outcomes(codes, np.array([120, 120, 120]), np.array([150])).tolist() == S.tolist()


def test_truncation_is_detected_before_inflating(built):
    _, core_b, _ = built
    with pytest.raises(ME.PgdxError, match='truncated'):
        ME.unpack(core_b[:len(core_b) // 2])


def test_scores_file_refuses_a_foreign_core(built):
    st, _, sc_b = built
    other = make_state(seed=2)
    with pytest.raises(ME.PgdxError, match='does not belong'):
        ME.read_scores(sc_b, ME.read_core(ME.build_core(other, 0)))


def test_compatibility_problems(built):
    _, core_b, _ = built
    h = ME.read_core(core_b)['header']
    assert ME.compatibility_problems([h, copy.deepcopy(h)]) == []
    ul = dict(copy.deepcopy(h), league='ultra')
    assert any('league' in p for p in ME.compatibility_problems([h, ul]))
    cup = dict(copy.deepcopy(h), cup='fantasy')
    assert any('mixed cup' in p for p in ME.compatibility_problems([h, cup]))
    st2 = copy.deepcopy(h)
    st2['stamps']['engine_hash'] = 'deadbeef0000'
    assert any('stamp' in p for p in ME.compatibility_problems([h, st2]))
    op = copy.deepcopy(h)
    op['opponents'][1]['by_iv_setting']['pvpoke']['raw_atk'] += 1e-9
    probs = ME.compatibility_problems([h, op])
    assert any("'Registeel'" in p for p in probs) and not any("'Azumarill'" in p for p in probs)


def _pad_offsets(buf):
    """(header-padding offset or None, [section-padding offsets]) of a file:
    the first padding byte after the header stream and after each section
    stream that is not already 8-aligned."""
    h, _, _ = ME.unpack(buf)
    hs = int.from_bytes(buf[8:12], 'little')
    data0 = (ME.PREAMBLE + hs + 7) // 8 * 8
    head = ME.PREAMBLE + hs if ME.PREAMBLE + hs < data0 else None
    secs = [data0 + s['offset'] + s['stored_bytes'] for s in h['sections'] if s['stored_bytes'] % 8]
    return head, secs


def test_nonzero_padding_is_rejected(built):
    # pre-fix: unpack never looked at the padding, so both files decoded
    _, core_b, sc_b = built
    hits = 0
    for buf, read in ((core_b, ME.read_core), (sc_b, None)):
        head, secs = _pad_offsets(buf)
        for off in ([head] if head is not None else []) + secs[:3]:
            b = bytearray(buf)
            b[off] = 0x01
            with pytest.raises(ME.PgdxError, match='non-zero padding'):
                ME.unpack(bytes(b))
            hits += 1
    assert hits >= 3
    # Header padding exists only when the compressed header is not 8-aligned,
    # which depends on the header's bytes: take the first seed that has it.
    heads = [(c, _pad_offsets(c)[0]) for c in
             (ME.build_core(make_state(seed=s), 0) for s in range(1, 17))]
    buf, head = next((c, h) for c, h in heads if h is not None)
    b = bytearray(buf)
    b[head] = 0x01
    with pytest.raises(ME.PgdxError, match='non-zero padding'):
        ME.unpack(bytes(b))


def _drop_section(buf, name, edit=None):
    """Re-pack ``buf`` without section ``name`` (or, with ``edit``, with that
    section's table entry edited instead); all CRCs and lengths recomputed."""
    h, raw, _ = ME.unpack(buf)
    secs = []
    for s in h['sections']:
        if s['name'] == name:
            if edit is None:
                continue
            s = edit(dict(s))
        secs.append((s['name'], s['dtype'], s['shape'], raw[s['name']]))
    return ME.pack({k: v for k, v in h.items() if k not in ('sections', 'data_bytes')}, secs)


def test_missing_or_misdeclared_section_is_a_pgdx_error(built):
    # pre-fix: KeyError (missing section, unknown dtype) or a silently
    # mis-shaped ref_scores array; all must be PgdxError
    _, core_b, sc_b = built
    core = ME.read_core(core_b)
    for name in ('ref_scores', 'outcomes', 'spread.raw_atk'):
        with pytest.raises(ME.PgdxError, match='missing section'):
            ME.read_core(_drop_section(core_b, name))
    with pytest.raises(ME.PgdxError, match='missing section'):
        ME.read_scores(_drop_section(sc_b, 'codes'), core)
    with pytest.raises(ME.PgdxError, match='unknown dtype'):
        ME.read_core(_drop_section(core_b, 'spread.cp', lambda s: dict(s, dtype='u64')))
    flat = lambda s: dict(s, shape=[s['shape'][0], s['shape'][1], s['shape'][2] * s['shape'][3]])
    with pytest.raises(ME.PgdxError, match='ref_scores shape'):
        ME.read_core(_drop_section(core_b, 'ref_scores', flat))
    with pytest.raises(ME.PgdxError, match='section table'):
        ME.read_core(_with_header(core_b, lambda h: h.pop('sections')))
    # positive control: the re-pack helper alone decodes
    ME.read_core(_drop_section(core_b, 'ref_scores', lambda s: s))


def test_stamp_preference_and_missing_stamp_hard_fails():
    st = make_state()
    good = dict(st['bake_stamp'])
    st['mirror_population'] = {'engine_hash': 'mmmm', 'gamemaster_hash': good['gamemaster_hash']}
    assert ME.read_core(ME.build_core(st, 0))['header']['stamps'] == dict(good, source='bake_stamp')
    del st['bake_stamp']
    assert ME.read_core(ME.build_core(st, 0))['header']['stamps']['source'] == 'mirror_population'
    del st['mirror_population']
    with pytest.raises(ME.ExportError, match='no bake stamp'):
        ME.build_core(st, 0)


def test_gamemaster_mismatch_refuses():
    st = make_state()
    st['bake_stamp']['gamemaster_hash'] = 'not-this-one'
    with pytest.raises(ME.ExportError, match='gamemaster drift'):
        ME.build_core(st, 0)


def _write_blob(dirpath, state, ts='20261206_000000'):
    p = dirpath / f'{ts}_{SPECIES}_{LEAGUE}.replay.pkl.gz'
    with gzip.open(p, 'wb') as f:
        pickle.dump(state, f)
    return p


def test_export_blob_l51_rule_manifest_and_stale_files(tmp_path):
    out = tmp_path / 'out'
    noop = _write_blob(tmp_path, make_state(l51=True, noop=True))
    recs = ME.export_blob(noop, out, verify=True)
    assert sorted((r['variant'], r['kind']) for r in recs) == [('default', 'core'), ('default', 'scores')]
    real = _write_blob(tmp_path, make_state(l51=True, noop=False), ts='20261206_000001')
    recs = ME.export_blob(real, out, verify=True)
    assert sorted((r['variant'], r['kind']) for r in recs) == [
        ('default', 'core'), ('default', 'scores'), ('l51', 'core'), ('l51', 'scores')]
    names = sorted(p.name for p in out.glob('*.pgdx'))
    assert names == sorted(r['file'] for r in recs)        # earlier export's files replaced
    assert any(n.startswith('Azumarill_great.m0.l51.core.') for n in names)
    man = ME.write_manifest(out)
    assert json.loads((out / 'manifest.json').read_text()) == man
    assert sorted(f['file'] for f in man['files']) == names
    assert {f['stamps']['source'] for f in man['files']} == {'bake_stamp'}
    # The dive's time stamp, from the blob name each header records (pre-fix
    # the manifest carried no date: KeyError 'simulated_at').
    assert {f['simulated_at'] for f in man['files']} == {'2026-12-06T00:00:01'}
    assert ME.simulated_at({'blob': None}) is None
    # --manifest-only rewrites the same manifest and exports nothing.
    (out / 'manifest.json').unlink()
    assert ME.main(['--manifest-only', '--out', str(out)]) == 0
    assert json.loads((out / 'manifest.json').read_text()) == man
    sc = next(f for f in man['files'] if f['kind'] == 'scores' and f['variant'] == 'l51')
    assert sc['core_file'] in names and sc['core_file'].startswith('Azumarill_great.m0.l51.core.')
    # the l51 file decodes to the l51 arrays, not the default ones
    st = make_state(l51=True, noop=False)
    core = ME.read_core((out / sc['core_file']).read_bytes())
    dec = ME.read_scores((out / sc['file']).read_bytes(), core)
    assert np.array_equal(dec['scores'][0], _blob_scores(st, 'pvpoke', 'l51'))
    assert not np.array_equal(dec['scores'][0], _blob_scores(st, 'pvpoke'))


def test_atk_weighted_opponent_without_registry_spread_refuses():
    # Without the threshold registry's shared spread, variant_ivs returns None
    # and the opponent would silently get default IVs (not what the sweep used).
    st = make_state()
    st['opponent_names'][1] = 'Registeel (atk-weighted)'
    with pytest.raises(ME.ExportError, match='atk-weighted'):
        ME.build_core(st, 0)


def _two_moveset_state(seed):
    st = make_state(seed=seed, l51=True, noop=False)
    st['moveset_data'].append(copy.deepcopy(st['moveset_data'][0]))
    return st


def test_failed_export_leaves_the_earlier_export_intact(tmp_path, monkeypatch):
    out = tmp_path / 'out'
    ME.export_blob(_write_blob(tmp_path, _two_moveset_state(1)), out)
    before = {p.name: p.read_bytes() for p in out.glob('*.pgdx')}
    assert len(before) == 8                    # 2 movesets x (default, l51) x (core, scores)
    real = ME._scores_bytes

    def fail_late(ctx, core_bytes, core_name):  # the LAST (moveset, variant) pair fails
        if ctx['common']['moveset']['index'] == 1 and ctx['common']['level_cap']['variant'] == 'l51':
            raise ME.ExportError('injected')
        return real(ctx, core_bytes, core_name)
    monkeypatch.setattr(ME, '_scores_bytes', fail_late)
    with pytest.raises(ME.ExportError, match='injected'):
        ME.export_blob(_write_blob(tmp_path, _two_moveset_state(2), ts='20261206_000001'), out)
    assert {p.name: p.read_bytes() for p in out.glob('*.pgdx')} == before
    assert not [p for p in out.iterdir() if p.name.startswith('.')]     # no temp files
    assert len(ME.write_manifest(out)['files']) == 8


def test_main_survives_a_failing_blob_and_writes_the_manifest(tmp_path, monkeypatch):
    rd, out = tmp_path / 'replay', tmp_path / 'out'
    rd.mkdir()
    _write_blob(rd, make_state())
    (rd / '20261206_000000_Broken_great.replay.pkl.gz').write_bytes(b'\x1f\x8b not a gzip')
    rc = ME.main(['--all', '--replay-dir', str(rd), '--out', str(out)])
    assert rc == 1
    man = json.loads((out / 'manifest.json').read_text())
    assert {f['slug'] for f in man['files']} == {'Azumarill_great'}
    # a manifest refusal is reported as a failure, not a traceback
    monkeypatch.setattr(ME, 'write_manifest', lambda d: (_ for _ in ()).throw(ME.ExportError('dup')))
    assert ME.main(['Azumarill_great', '--replay-dir', str(rd), '--out', str(out)]) == 1


def test_deep_dive_writes_bake_stamp_into_the_replay_state():
    dd = load_deep_dive()
    sweep_cache = load_script('sweep_cache')
    assert dd.bake_stamp() == {'engine_hash': sweep_cache.engine_hash(),
                               'gamemaster_hash': sweep_cache.gamemaster_hash()}
    tree = ast.parse((REPO_ROOT / 'scripts' / 'deep_dive.py').read_text())
    states = [node for node in ast.walk(tree) if isinstance(node, ast.Dict)
              and {'opp_iv_modes', 'moveset_data'} <= {k.value for k in node.keys
                                                       if isinstance(k, ast.Constant)}]
    assert len(states) >= 1                    # positive control: the replay-state literal
    for node in states:
        vals = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
        v = vals.get('bake_stamp')
        assert isinstance(v, ast.Call) and getattr(v.func, 'id', None) == 'bake_stamp'


@pytest.mark.slow
@pytest.mark.local_artifacts
def test_real_blob_export_matches_the_blob(tmp_path):
    slug = 'Aegislash_Shield_great'
    blobs = ME.newest_blobs(REPO_ROOT / 'userdata' / 'replay', {slug})
    if slug not in blobs:
        pytest.skip(f'no {slug} replay blob on this machine')
    with gzip.open(blobs[slug], 'rb') as f:
        st = pickle.load(f)
    try:
        ME.check_gamemaster(ME.bake_stamps(st))
    except ME.ExportError as e:
        pytest.skip(str(e))
    recs = ME.export_blob(blobs[slug], tmp_path, movesets='primary', verify=True)
    core_f = next(r['file'] for r in recs if r['kind'] == 'core' and r['variant'] == 'default')
    sc_f = next(r['file'] for r in recs if r['kind'] == 'scores' and r['variant'] == 'default')
    core = ME.read_core((tmp_path / core_f).read_bytes())
    dec = ME.read_scores((tmp_path / sc_f).read_bytes(), core)
    h = core['header']
    md = st['moveset_data'][0]
    n, n_s, n_o = h['n_spreads'], h['n_scenarios'], h['n_opponents']
    assert n == len(md['meta']) and n_o == len(st['opponent_names']) > 10
    for m in h['modes']:
        B = np.asarray(md['scores'][m['name']]).reshape(n, n_s, n_o).transpose(2, 1, 0)
        assert np.array_equal(dec['scores'][m['index']], B)
        assert np.array_equal(core['outcome'][m['index']], np.sign(B - 500) + 1)
    # non-trivial: real wins, ties-or-losses, and many distinct scores
    assert core['win'].mean() > 0.05 and (~core['win']).mean() > 0.05
    assert len(np.unique(dec['scores'])) > 100
    # the outcome-code formula matches the engine: no score needed an escape
    assert sum(c['escapes'] for c in dec['header']['codes']) == 0
    assert h['focal']['form_change'] is True      # Aegislash changes form in battle


def both_tier_state(seed=1, marker=True, analysis='pvpoke:pogodives'):
    """make_state() plus the strat tier, interleaved as deep_dive bakes it
    (policy innermost). The strat grid copies the PvPoke grid except a few
    cells per mode, so the tiers differ but mostly agree (as real ones do)."""
    st = make_state(seed=seed)
    base = list(st['opp_iv_modes'])
    rng = np.random.default_rng(seed + 7)
    for md in st['moveset_data']:
        for k, m in enumerate(base):
            v = np.asarray(md['scores'][m]).copy()
            flip = rng.choice(len(v), size=3 + k, replace=False)
            v[flip] = 1000 - v[flip]
            md['scores'][m + ':pogodives'] = v.tolist()
    st['opp_iv_modes'] = [x for m in base for x in (m, m + ':pogodives')]
    if marker:
        st['strat_seats'] = 'both'
    if analysis is not None:
        st['analysis_mode'] = analysis
    return st


def test_strat_modes_are_appended_and_pvpoke_indices_hold():
    """PLAN2 P5: a both-tier blob exports its strat modes, after the PvPoke
    ones. Pre-fix (FORMAT_VERSION 1) the exporter dropped them
    (header omitted_modes == the 4 strat modes, n_modes == 4)."""
    st = both_tier_state()
    base = list(MODES)
    core_b = ME.build_core(st, 0)
    core = ME.read_core(core_b)
    h = core['header']
    names = [m['name'] for m in h['modes']]
    assert names == base + [m + ':pogodives' for m in base] and h['n_modes'] == 8
    assert [m['index'] for m in h['modes']] == list(range(8))
    assert [m['policy'] for m in h['modes']] == ['pvpoke'] * 4 + ['pogodives'] * 4
    assert 'omitted_modes' not in h
    assert h['default_policy'] == 'pogodives' and h['strat_seats'] == 'both'
    # the PvPoke-tier part is exactly a single-tier file's
    plain = ME.read_core(ME.build_core(make_state(), 0))
    assert [{k: v for k, v in m.items()} for m in h['modes'][:4]] == plain['header']['modes']
    assert np.array_equal(core['outcome'][:4], plain['outcome']) and plain['outcome'].any()
    assert np.array_equal(core['ref_scores'][:, :4], plain['ref_scores'])
    for m in h['modes']:
        B = _blob_scores(st, m['name'])
        assert np.array_equal(core['outcome'][m['index']], np.sign(B - 500) + 1)
    # exact scores round-trip; strat modes are coded against their PvPoke twins
    dec = ME.read_scores(ME.build_scores(st, 0, core_bytes=core_b), core)
    for m in h['modes']:
        assert np.array_equal(dec['scores'][m['index']], _blob_scores(st, m['name']))
    assert [c['ref'] for c in dec['header']['codes']] == [None, 'pvpoke', None, 'rank1'] + base


def test_tier_diff_counts_equal_a_recount():
    """header tier_diff per PvPoke-tier mode == tier_diff.pair_diff over the
    blob's own grids (scores only); non-trivial: some n > 0."""
    from deep_dive_lib import tier_diff as TD
    st = both_tier_state()
    h = ME.read_core(ME.build_core(st, 0))['header']
    md = st['moveset_data'][0]
    assert sorted(h['tier_diff']) == sorted(MODES)
    tot = 0
    for m in MODES:
        want = TD.pair_diff(md['scores'][m], md['scores'][m + ':pogodives'], None, None,
                            len(SCEN), len(OPPS), [])
        got = h['tier_diff'][m]
        assert got['strat_mode'] == m + ':pogodives'
        assert (got['n'], got['up'], got['down']) == (want['n'], want['up'], want['down'])
        tot += sum(got['n'])
    assert tot >= 4 * 3                       # every mode has flipped cells
    # a single-tier file carries none of it
    plain = ME.read_core(ME.build_core(make_state(), 0))['header']
    assert plain['tier_diff'] == {} and plain['default_policy'] == 'pvpoke'
    assert plain['strat_seats'] is None


def test_default_policy_follows_the_analysis_tier():
    for am, want in (('pvpoke', 'pvpoke'), ('pvpoke:pogodives', 'pogodives'), (None, 'pvpoke')):
        h = ME.read_core(ME.build_core(both_tier_state(analysis=am), 0))['header']
        assert h['default_policy'] == want, am


def test_strat_grids_without_the_both_seat_marker_are_refused():
    """A blob baked before the both-seat strat (no strat_seats == 'both',
    e.g. the two pre-marker Cramorant blobs) holds focal-only strat grids.
    Pre-fix the exporter dropped them silently (omitted_modes) and exported
    the PvPoke tier; now it refuses the blob."""
    st = both_tier_state(marker=False)
    with pytest.raises(ME.ExportError, match="no strat_seats == 'both'"):
        ME.build_core(st, 0)
    st['strat_seats'] = 'focal'
    with pytest.raises(ME.ExportError, match="no strat_seats == 'both'"):
        ME.build_core(st, 0)
    # positive control: the same state with the marker exports
    st['strat_seats'] = 'both'
    assert ME.read_core(ME.build_core(st, 0))['header']['n_modes'] == 8
    st['opp_iv_modes'] = list(st['opp_iv_modes']) + ['pvpoke:mystery']
    with pytest.raises(ME.ExportError, match='unsupported opponent-IV mode'):
        ME.build_core(st, 0)


def test_format_version_agrees_with_the_js_reader():
    """meta_export.FORMAT_VERSION and meta_report_engine.js FORMAT_VERSION
    bump together (a mismatch makes the page refuse every file)."""
    from tests.conftest import strip_js
    js = strip_js((REPO_ROOT / 'scripts' / 'meta_report_engine.js').read_text())
    m = re.findall(r'\bFORMAT_VERSION\s*=\s*(\d+)\s*;', js)
    assert len(m) == 1                        # a commented-out copy is not code (strip_js)
    assert int(m[0]) == ME.FORMAT_VERSION >= 2
    # the scan ignores a comment: scanner self-test
    assert re.findall(r'\bFORMAT_VERSION\s*=\s*(\d+)\s*;', strip_js('// FORMAT_VERSION = 1;\nconst FORMAT_VERSION = 2;')) == ['2']


def test_a_mixed_version_export_is_refused_before_a_page_ships(tmp_path):
    """An export directory holding a file of another pgdx version (a v1 file
    a v2 --all left behind: a refused or not re-exported blob). Pre-fix
    write_manifest listed it under a v2 manifest and check_export_version
    passed (MEASURED: 'manifest version 2', the page then failed on that
    Pokemon); now write_manifest refuses, naming the file, and the page
    builder refuses a manifest that lists one."""
    BP = load_script('build_meta_report_page')
    out = tmp_path / 'out'
    ME.export_blob(_write_blob(tmp_path, make_state()), out)
    man = ME.write_manifest(out)                         # positive control: an all-v2 export passes
    BP.check_export_version(out)
    core_f = next(f['file'] for f in man['files'] if f['kind'] == 'core')
    old = _with_header((out / core_f).read_bytes(), lambda h: h.update(version=1, slug='Azumarill_great_spring'))
    old_name = ME.file_name('Azumarill_great_spring', 0, 'default', 'core', old)
    (out / old_name).write_bytes(old)
    before = (out / 'manifest.json').read_bytes()
    with pytest.raises(ME.ExportError, match=rf'not pgdx v{ME.FORMAT_VERSION}: {re.escape(old_name)} \(v1\)'):
        ME.write_manifest(out)
    assert (out / 'manifest.json').read_bytes() == before            # nothing written
    # a v2 manifest that lists it anyway (as the pre-fix write_manifest wrote it)
    doc = json.loads(before)
    doc['files'].append(dict(doc['files'][0], file=old_name, slug='Azumarill_great_spring', core_file=None,
                             kind='core'))
    (out / 'manifest.json').write_text(json.dumps(doc))
    with pytest.raises(ValueError, match=rf'1 listed file\(s\) not pgdx v{ME.FORMAT_VERSION}: {re.escape(old_name)}'):
        BP.check_export_version(out)
    # main reports the refusal as a failure
    rd = tmp_path / 'replay'
    rd.mkdir()
    _write_blob(rd, make_state())
    assert ME.main(['--all', '--replay-dir', str(rd), '--out', str(out)]) == 1
