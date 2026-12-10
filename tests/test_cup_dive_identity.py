"""A limited-cup dive is its own thing end to end (EUIC 2027, 2026-12-10).

Pre-fix state, recorded before the change:

* ``species_id('Swalot')`` returned ``'swalotm'``, PvPoke's duplicate entry
  for the cup's second Swalot moveset (last name in the gamemaster won).
* A cup dive's replay blob was named like the plain league dive of the same
  species (``Guzzlord_great``), so "the newest Guzzlord_great blob" was
  whichever of the two ran last.
* ``--cup`` was a label: the dive still read default movesets from the open
  league rankings, so a cup pool had to bake each moveset into the opponent's
  NAME ("Guzzlord (Dragon Tail / Brutal Swing+Dragon Claw)").
* The Meta Explorer skipped every export file with a cup.
* ``dive_registry.all_dives()`` had no cup dives; the site index listed cup
  pages only on cups.html.
"""
import json
import subprocess
import sys

import pytest

from tests.conftest import REPO_ROOT, load_script

sys.path.insert(0, str(REPO_ROOT / 'scripts'))

import dive_registry as dr  # noqa: E402
import run_website_dives as rwd  # noqa: E402
from gopvpsim import data as gpdata  # noqa: E402

ME = load_script('meta_export')
BOP = load_script('build_opponent_pool')
BWI = load_script('build_website_index')
BP = load_script('build_meta_report_page')


# ---- data.py ---------------------------------------------------------------

def test_a_duplicate_tagged_entry_does_not_take_the_species_name(monkeypatch):
    gm = {'pokemon': [
        {'speciesId': 'swalot', 'speciesName': 'Swalot'},
        {'speciesId': 'swalotm', 'speciesName': 'Swalot', 'tags': ['duplicate', 'duplicateeuic']},
        {'speciesId': 'onlydup', 'speciesName': 'Only', 'tags': ['duplicate']}]}
    monkeypatch.setattr(gpdata, 'load_gamemaster', lambda: gm)
    monkeypatch.setattr(gpdata, '_species_id_index', None)
    assert gpdata.species_id('Swalot') == 'swalot'           # pre-fix: 'swalotm'
    assert gpdata.species_id('Only') == 'onlydup'            # a lone tagged entry still resolves


@pytest.fixture
def two_rankings(monkeypatch):
    """Guzzlord ranked with different movesets in the open league and a cup."""
    monkeypatch.setitem(gpdata._rankings_index, ('great', None),
                        {'guzzlord': {'moveset': ['DRAGON_TAIL', 'BRUTAL_SWING', 'SLUDGE_BOMB']},
                         'azumarill': {'moveset': ['BUBBLE', 'ICE_BEAM', 'PLAY_ROUGH']}})
    monkeypatch.setitem(gpdata._rankings_index, ('great', 'euic2027'),
                        {'guzzlord': {'moveset': ['DRAGON_TAIL', 'BRUTAL_SWING', 'DRAGON_CLAW']}})
    monkeypatch.setattr(gpdata, 'species_id', lambda name, shadow=False: name.lower())
    monkeypatch.delenv(gpdata.DEFAULT_CUP_ENV, raising=False)


def test_the_cup_environment_switches_every_default_moveset(two_rankings, monkeypatch):
    open_ms = ('DRAGON_TAIL', ['BRUTAL_SWING', 'SLUDGE_BOMB'])
    cup_ms = ('DRAGON_TAIL', ['BRUTAL_SWING', 'DRAGON_CLAW'])
    assert gpdata.get_default_moveset('Guzzlord', 'great') == open_ms
    monkeypatch.setenv(gpdata.DEFAULT_CUP_ENV, 'euic2027')
    assert gpdata.get_default_moveset('Guzzlord', 'great') == cup_ms      # pre-fix: open_ms
    # unranked in the cup: the open-league moveset is the fallback
    assert gpdata.get_default_moveset('Azumarill', 'great') == ('BUBBLE', ['ICE_BEAM', 'PLAY_ROUGH'])
    # an empty value is "no cup", and an explicit argument needs no environment
    monkeypatch.setenv(gpdata.DEFAULT_CUP_ENV, '')
    assert gpdata.get_default_moveset('Guzzlord', 'great') == open_ms
    assert gpdata.get_default_moveset('Guzzlord', 'great', cup='euic2027') == cup_ms


def test_euic2027_is_a_great_league_cup_with_dives():
    assert gpdata.cup_dive_league('euic2027') == 'great'
    assert gpdata.cup_pretty_name('euic2027') == 'EUIC 2027'


# ---- blob and export names -------------------------------------------------

STATES = [
    ({'species': 'Guzzlord', 'league': 'great', 'shadow': False}, 'Guzzlord_great'),
    ({'species': 'Guzzlord', 'league': 'great', 'shadow': False, 'cup': None}, 'Guzzlord_great'),
    ({'species': 'Guzzlord', 'league': 'great', 'shadow': False, 'cup': 'euic2027'}, 'Guzzlord_great_euic2027'),
    ({'species': 'Muk (Alolan)', 'league': 'great', 'shadow': True, 'cup': 'euic2027'},
     'Muk_Alolan_great_euic2027_shadow'),
]


@pytest.mark.parametrize('state,slug', STATES)
def test_export_slug_and_blob_name_agree_and_carry_the_cup(state, slug, tmp_path, monkeypatch):
    import deep_dive
    assert ME.state_slug(state) == slug
    monkeypatch.chdir(tmp_path)
    path = deep_dive.dump_replay_state(dict(state))
    assert path is not None
    assert ME.blob_slug(path) == slug        # pre-fix: the cup blobs read 'Guzzlord_great'


def test_a_cup_blob_never_reads_as_the_league_dive():
    """Name-based readers of league blobs must not pick a cup blob up."""
    from bake_dashboard_lib.pokedata import BLOB_NAME
    assert BLOB_NAME.match('20261210_144934_Guzzlord_great.replay.pkl.gz')           # positive control
    assert not BLOB_NAME.match('20261210_144934_Guzzlord_great_euic2027.replay.pkl.gz')
    assert not BLOB_NAME.match('20261210_144934_Hydreigon_great_euic2027_shadow.replay.pkl.gz')


# ---- the roster ------------------------------------------------------------

def test_cup_dives_are_in_the_roster_under_their_own_slugs():
    dives = dr.all_dives()
    cup = [d for d in dives if d.get('cup')]
    assert len(cup) >= 20 and {d['cup'] for d in cup} == set(dr.CUP_POOLS)
    slugs = [d['slug'] for d in dives]
    assert len(slugs) == len(set(slugs))                      # no cup page takes a league page's slug
    for d in cup:
        assert d['slug'].endswith('-' + gpdata.cup_slug_suffix(d['cup']))
        assert d['league'] == gpdata.cup_dive_league(d['cup'])
        assert d['opponents_file'] == dr.CUP_POOLS[d['cup']]
        assert 'extra_args' not in d                          # nothing pinned
        assert dr.pair_partner(d, dives) is None
        cmd = rwd.build_command(d, dives)
        assert cmd[cmd.index('--cup') + 1] == d['cup'] and '--no-active-variants' in cmd
    rwd.check_cup_slugs(dives)
    assert not any('--cup' in rwd.build_command(d, dives) for d in dives if not d.get('cup'))


@pytest.mark.parametrize('species,shadow,slug', [
    ('Guzzlord', False, 'guzzlord-euic2027-cup'),
    ('Hydreigon', True, 'shadow-hydreigon-euic2027-cup'),
    ('Muk (Alolan)', False, 'alolan-muk-euic2027-cup'),
    ('Beedrill (Mega)', False, 'beedrill-mega-euic2027-cup'),
])
def test_cup_dive_slug(species, shadow, slug):
    assert dr.cup_dive_slug(species, 'euic2027', shadow) == slug


# ---- the pool recipe -------------------------------------------------------

def test_cup_pool_is_plain_names_with_one_line_per_extra_moveset(monkeypatch):
    names = {'swalot': 'Swalot', 'swalotm': 'Swalot', 'greninja': 'Greninja', 'regice': 'Regice'}
    rankings = [{'speciesId': 'swalot', 'moveset': ['INFESTATION', 'SLUDGE', 'ICE_BEAM']},
                {'speciesId': 'regice', 'moveset': ['LOCK_ON', 'ICE_BEAM', 'EARTHQUAKE']},
                {'speciesId': 'greninja_shadow', 'moveset': ['WATER_SHURIKEN', 'HYDRO_CANNON', 'BRUTAL_SWING']},
                {'speciesId': 'greninja', 'moveset': ['WATER_SHURIKEN', 'HYDRO_CANNON', 'BRUTAL_SWING']}]
    group = [{'speciesId': 'greninja', 'shadowType': 'shadow', 'fastMove': 'WATER_SHURIKEN',
              'chargedMoves': ['HYDRO_CANNON', 'BRUTAL_SWING']},
             # the group's own moveset differs from the rankings': the rankings win, no inline line
             {'speciesId': 'regice', 'fastMove': 'LOCK_ON', 'chargedMoves': ['ICE_BEAM', 'THUNDER']},
             {'speciesId': 'swalot', 'fastMove': 'INFESTATION', 'chargedMoves': ['SLUDGE', 'ICE_BEAM']},
             {'speciesId': 'swalot', 'fastMove': 'MUD_SHOT', 'chargedMoves': ['SLUDGE', 'ICE_BEAM']}]
    monkeypatch.setattr(BOP, '_id_to_name_map', lambda: names)
    monkeypatch.setattr(BOP, 'load_cup_rankings', lambda cup, cp: rankings)
    monkeypatch.setattr(BOP, 'load_group', lambda cup: group)
    lines, header = BOP.recipe_cup_pool('euic2027', 'great', 'EUIC 2027')
    assert lines == ['Swalot', 'Swalot | fast=MUD_SHOT | charged=SLUDGE,ICE_BEAM', 'Regice', 'Greninja (Shadow)']
    assert '--cup euic2027' in header
    group.append(dict(group[2]))                              # the same moveset twice is a data error
    with pytest.raises(ValueError):
        BOP.recipe_cup_pool('euic2027', 'great', 'EUIC 2027')


# ---- the site index --------------------------------------------------------

def test_a_cup_page_is_a_chip_on_its_species_league_row():
    def e(slug):
        return {'slug': slug, 'href': f'{slug}/index.html', 'title': slug}
    by_league, leftovers = BWI._league_rows([
        e('shadow-hydreigon-great-league'), e('hydreigon-great-league'),
        e('hydreigon-euic2027-cup'), e('shadow-hydreigon-euic2027-cup'),
        e('swalot-euic2027-cup'), e('tinkaton-great-league')])
    assert leftovers == []
    rows = {r['name']: [lab for lab, _ in r['pages']] for r in by_league['great']}
    # pre-fix: cup pages were not on the board at all
    assert rows == {'Hydreigon': ['', 'EUIC', 'EUIC Shadow', 'Shadow'], 'Swalot': ['EUIC'], 'Tinkaton': ['']}
    html = BWI._render_board_rows(by_league['great'])
    assert 'href="swalot-euic2027-cup/index.html">Swalot</a>' in html     # a cup-only name is not dead text
    assert 'href="hydreigon-euic2027-cup/index.html">EUIC</a>' in html


# ---- the Meta Explorer -----------------------------------------------------

def test_a_named_meta_may_name_a_cup_of_its_league(tmp_path):
    def write(extra):
        (tmp_path / 'x.toml').write_text(
            f'id = "x"\ntitle = "X"\nleague = "great"\n{extra}\n[[entries]]\nspecies = "Swalot"\n')
        return BP.load_meta(tmp_path / 'x.toml')
    assert 'cup' not in write('')
    assert write('cup = "euic2027"')['cup'] == 'euic2027'
    for bad in ('cup = "megaultra"', 'cup = "nosuchcup"', 'cup = 7'):
        with pytest.raises(BP.MetaError):
            write(bad)
    metas = BP.load_metas()
    assert [m['id'] for m in metas][0] == 'vegas-2027-day2'    # a league meta is the landing
    # a cup's metas follow, smallest first: each is the head of the cup pool
    assert [m['id'] for m in metas if m.get('cup')] == ['euic-2027-top10', 'euic-2027-top20', 'euic-2027-all']
    assert BP.cup_names(metas) == {'euic2027': 'EUIC 2027'}
    pool = [(d['species'], bool(d.get('shadow'))) for d in dr.derive_cup_dives('euic2027')]
    for m, n in zip([m for m in metas if m.get('cup')], (10, 20, len(pool))):
        assert m['cup'] == 'euic2027'
        assert [(e['species'], e['shadow']) for e in m['entries']] == pool[:n]


NODE = r"""
const MR = require(process.argv[1]);
const f = (slug, league, cup, mi, kind, core) => ({ file: `${slug}.m${mi}.${kind}`, kind, league, cup, slug,
  species: 'S', shadow: false, variant: 'default', moveset_index: mi, moveset_label: 'L', core_file: core });
const man = { format: 'pgdx-manifest', version: 1, files: [
  f('Guzzlord_great', 'great', null, 0, 'core'), f('Guzzlord_great', 'great', null, 0, 'scores', 'Guzzlord_great.m0.core'),
  f('Guzzlord_great_euic2027', 'great', 'euic2027', 0, 'core'),
  f('Guzzlord_great_euic2027', 'great', 'euic2027', 0, 'scores', 'Guzzlord_great_euic2027.m0.core'),
  f('Hydreigon_great_euic2027_shadow', 'great', 'euic2027', 1, 'core')] };
const idx = MR.indexManifest(man);
const S = MR.createSession({});
S.index = idx;
const q = MR.parseQuery('?league=great&cup=euic2027&mons=guzzlord,nope');
console.log(JSON.stringify({
  scopes: Object.keys(idx).sort(),
  league: Object.keys(idx.great), cup: Object.keys(idx['great/euic2027']).sort(),
  leagueFile: idx.great.guzzlord.core.file, cupFile: idx['great/euic2027'].guzzlord.core.file,
  cupScores: idx['great/euic2027'].guzzlord.scores.file,
  ids: [MR.monIdFromSlug('Quagsire_great_shadow', 'great'), MR.monIdFromSlug('Muk_Alolan_great_euic2027_shadow', 'great', 'euic2027'),
        MR.monIdFromSlug('Guzzlord_great', 'great', 'euic2027')],
  q, back: MR.serializeQuery(q), bad: MR.parseQuery('?league=great&cup=EUIC 2027').errors,
  noCup: MR.serializeQuery(MR.parseQuery('?league=great&mons=guzzlord')),
  slugs: [MR.diveSlug('Hydreigon', 'great', true, {}, 'euic2027'), MR.diveSlug('Muk (Alolan)', 'great', false, {}, 'euic2027'),
          MR.diveSlug('Forretress', 'great', false, { 'Forretress|great|0': 'forretress-volt-switch-great-league' }),
          MR.diveSlug('Forretress', 'great', false, { 'Forretress|great|0': 'forretress-volt-switch-great-league' }, 'euic2027')],
  resolved: S.resolve('great', q.mons, 'euic2027').map(m => [m.entry && m.entry.core.file, m.note]),
  leagueMons: S.leagueMons('great').length, cupMons: S.leagueMons('great', 'euic2027').length,
}));
"""


@pytest.mark.node
def test_the_page_indexes_a_cup_apart_from_its_league():
    out = subprocess.run(['node', '-e', NODE, str(REPO_ROOT / 'scripts' / 'meta_report_engine.js')],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    # pre-fix: scopes == ['great'] (cup files skipped)
    assert got['scopes'] == ['great', 'great/euic2027']
    assert got['league'] == ['guzzlord'] and got['cup'] == ['guzzlord', 'hydreigon_shadow:m1']
    assert got['leagueFile'] == 'Guzzlord_great.m0.core'
    assert got['cupFile'] == 'Guzzlord_great_euic2027.m0.core'
    assert got['cupScores'] == 'Guzzlord_great_euic2027.m0.scores'
    assert got['ids'] == ['quagsire_shadow', 'muk_alolan_shadow', None]
    assert got['q']['cup'] == 'euic2027' and got['q']['errors'] == []
    assert got['back'] == '?league=great&cup=euic2027&mons=guzzlord,nope'
    assert got['bad'] == ['unknown cup "EUIC 2027"']
    assert got['noCup'] == '?league=great&mons=guzzlord'
    assert got['slugs'] == ['shadow-hydreigon-euic2027-cup', 'alolan-muk-euic2027-cup',
                            'forretress-volt-switch-great-league', 'forretress-euic2027-cup']
    assert got['resolved'] == [['Guzzlord_great_euic2027.m0.core', None],
                               [None, 'no export file for "nope" in the euic2027 cup']]
    assert got['leagueMons'] == 1 and got['cupMons'] == 2
