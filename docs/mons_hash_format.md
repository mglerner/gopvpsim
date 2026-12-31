# `#mons=`: a reader's own Pokemon in a dive page link

A link to a dive page can carry Pokemon in the URL fragment (the part after
`#`). The page reads them at load and adds them to its manual-entry list, as
if the reader had typed each one into "Add one Pokemon". The gobattlekit
native app builds these links, so this format is a published contract:
shipped apps depend on it. A breaking change is raised with the app's
maintainers before it is published; an added trailing field is not breaking.

Code: `parseMonsHash` / `applyMonsHash` in `scripts/deep_dive_engine.js`,
`_mons_hash_species` in `scripts/deep_dive.py`. Tests:
`tests/test_mons_hash.py`.

## Format

```
#mons=<entry>,<entry>,...
<entry> = <speciesId>:<atk>/<def>/<sta>[:<level>][:s][:l]
```

| part        | meaning                                                             |
| ----------- | ------------------------------------------------------------------- |
| `speciesId` | PvPoke species id of the copy itself (`wimpod`, `golisopod_shadow`) |
| IVs         | attack / defense / stamina, each 0 to 15                            |
| `level`     | optional current level, whole or half (`29`, `29.5`)                |
| `s`         | shadow; the same as a `_shadow` suffix on the id                    |
| `l`         | lucky                                                               |

Example:
`.../shadow-golisopod-ultra-league/#mons=golisopod_shadow:4/13/15:29.5:l,wimpod_shadow:0/15/14`

- The id is case-insensitive. Fields after the IVs may come in any order.
- No level means "current level unknown": the page judges the copy at its
  best level under the league cap, as it does for every spread it plots.
- A trailing field the page does not know is ignored, so a later version can
  add one. Readers of this format must do the same.
- The value may be percent-encoded or not; `:`, `/` and `,` are legal in a
  fragment as they are.
- `mons` sits beside the page's other hash keys, joined by `&`
  (`#wb=flat&mons=...`). It does not combine with a bare anchor
  (`#some-block-id`): that form has no key.
- Limit: 200 entries. Entries past the limit are left out and the page says
  how many.

## Which species a page accepts

Each copy is sent as its own species. A page accepts:

- its own species (on a shadow page, only the shadow id; on a plain page,
  only the plain id);
- each pre-evolution the collection loader already walks up from (the
  `preToFinals` map baked into the page), e.g. `wimpod_shadow` on the Shadow
  Golisopod page;
- on a Mega page, the plain species (`sableye` on the Mega Sableye page),
  never its shadow: a Shadow Pokemon cannot Mega Evolve.

An entry of any other species, or one that does not parse, is skipped and
counted in the note the page shows ("N skipped"). Known gap, inherited from
the CSV loader: a page for a middle evolution (Wartortle) accepts no
pre-evolution (Squirtle), because that map only leads to final forms.

## A plain copy on a Mega page

Such a copy is judged as the Mega with the same IVs, at the Mega's best
level under the cap, and is never marked "over cap" however high its own
level is. This rests on an assumption, stated on the page whenever it is
used: in the Mega editions of Great and Ultra League the game lowers an
over-cap Mega's CP (Combat Power) for the battle, and we take that to mean
its level drops to the highest one that fits. The game's exact rule is not
confirmed and we have not tested it.

## Privacy

The fragment is never sent to the server. The page does not copy it into a
query string, a request, or any link it builds; it only rewrites the
fragment in place (other hash keys) and carries it along when the reader
switches moveset pages, which is also a fragment.

## Pages that honor it

Dive pages rendered with this code (the note "N Pokemon loaded from the
link" appears above the manual-entry list). Not the Meta Explorer, not
articles or guides.
