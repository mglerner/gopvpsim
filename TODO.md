<!-- Live backlog: open items and forward-looking notes only. Finished work =
one condensed CHANGELOG.md entry + delete the bullet (gated, .hygiene.toml). -->

## Resume here

Current state and next steps only. Replace in place, max 40 lines (gated);
detail lives in the sections below.

- LIVE SITE = the two-tier bake of 2026-12-19 (188 dives, engine
  `3aacd3306fd3`, pvpoke `175bbf479`, stamp `03e5a8ab48f4`), last published
  2026-12-21 with the strategy page (`articles/pogodives-strat/`), every
  dive linking it, and the paired PvPoke links under the GDF rule
  (CHANGELOG 2026-12-20, 2026-12-21). The chain's status line still reads
  `[FAIL]` (stale, not a publish gate). A dive re-render changes the
  Cramorant page hashes: re-run `cramorant_certify.py --out` after one.
  Michael to look at: the Vegas default-play tile, 19 / 44 (was 20 / 46).
- Committed 2026-12-30, NOT live: the dive-page viewport tag and the
  fidelity-clause 99% cap (CHANGELOG). Needs a re-render and publish. With
  the tag, a 390 px phone scrolls sideways (page 540 px wide): the
  `wb-builds-table` in "Which one to build?" runs to 597 px. Not fixed.
- Michael: send the reply to the community reporter (text settled in chat
  2026-12-21; "Reply to the community reporter" below); read the eight
  folded strategy-page passages (2026-12-16 drafts, unedited).
- Salvage from the 2026-11-19 history rewrite (CHANGELOG):
  `userdata/hygiene/unreachable-archive-20261119/` (skim or delete) and the
  CPM 52.5-55 patch `userdata/hygiene/agent-worktree-cpm-52.5-55.patch`.
- Snapshot `~/.cache/gopvpsim/sweep_pre_rebalance_20261205` (49 GB):
  Michael 2026-12-06, "don't delete the snapshot yet".
- META EXPLORER, untested by hand: the laptop layout
  (`scripts/meta_report_wide.css`, reference 1288 x 759), the divider drag
  and double-click, hover and the sticky left column, the phone layout.
  Claude saw headless screenshots only. Selection bar stays until Michael
  has looked at the EUIC meta ("Site polish"). `MR.quotableLines` is
  unused. Greninja (Mega) has no sprite (404 at the source).
- Site index: find box and phone layout untested by hand.
- Then: Reddit Post B (`docs/reddit/post_b/notes.md`; lead Shadow Vigoroth
  GL).
- Bake dashboard: Cup and Meta rows and the ETA-by-part line are new
  2026-12-10, seen by Claude only as one-shot renders ("Bake dashboard").

## PoGoDives strat: universal rules (design: docs/pogodives_strat_universal_rules.md)

Michael 2026-12-15: the strat is on for everyone in the battle, is the page
default, and every dive gets a PvPoke toggle that says "no difference" when
the baked tiers are identical. Lab evidence: `userdata/lab/hold_bug/`.

- **Handoff: before publish:** checked 2026-12-19 on the baked site:
  `publish_website.sh` dry run green through every gate (tests, links,
  dashes, `--check-record`); an @51 link (Minior (Core) UL vs Lapras,
  776) and a mirror link (Shadow G-Weezing UL, 204) show our strat
  rating on pvpoke.com (headless Chrome; no dive bakes an energy-lead
  mode). A re-render after this needs the dry run again. 1,024 of
  670,976 strat cells (17 dives, code `v`) did not replay and carry the
  plain link labeled as PvPoke's line: not looked into. The US artifacts
  (`userdata/certify/u1only/`, stride 1) cover the strat screen's page
  set (GL 6 pages, UL 5), which is not the live site's. The two Minior
  (Core only) pages carry no sandbox links (PvPoke has no such species).
- **Auto-optimize search dir** `userdata/auto-optimize/2026-12-16-strat-cost`
  is not formally ended (final pairing skipped, Michael 2026-12-18); the
  dashboard publisher and a JupyterLab may still run. Delete on his word.
- **Handoff: publishing from this tree is blocked until the bake:** the Meta Explorer
  export is pgdx v1 and `meta_export.py --all` refuses the two old
  Cramorant blobs. Old dive ETAs read low (single-tier timings).
- **Handoff: waiting on Michael:** a read of the strategy page's folded
  passages (eight are the 2026-12-16 drafts, marked "mixed", unedited by
  him); a reply to the community reporter.
- **Baked 2026-12-19 (Resume block).** U1 is in the engine (CHANGELOG 2026-12-15) and the
  sweep's strat tier runs it on both seats (`sweep.tier_policies`, column
  tag `pogodives_both`), the quad shares identical battles per cell
  between the tiers (`sweep._quad_pair`, batch and background paths, the
  base mode included: one call list, `deep_dive._page_calls`; the
  reference, base-form and L51 loops: one batch each,
  `deep_dive._mode_sweeps`, and the base-form census sweeps only the
  analysis tier), and
  the Cramorant re-check below comes first (one cold bake, not two).
  The strategy article follows the pages' seats (PLAN2 C4, CHANGELOG
  2026-12-16); on both-seat pages its false sentences are empty
  `OWNER_SLOTS` (Michael's text), or the chain's article step refuses.
  `--check-claims` is a pre-launch row in `docs/predive_checklist.md`
  (PLAN2 C5), but before the first both-seat bake it sees focal-only
  pages and prints "none" (MEASURED): the slots that bake blocks for
  certain (hero, methods_bar, ul_bar, pvpoke_defers) need Michael's text
  first; on both-seat pages the render also reads the stride-1 US
  artifacts (the slots' `plan_*` fields) and refuses without them.
  The chain's Cramorant step now starts with
  `cramorant_certify.py --check-artifact`, which fails today (no
  artifacts until the stride-1 run, C6).
- **Pipeline:** plan + critique in `userdata/lab/hold_bug/p5_pipeline/`
  (`design/PLAN.md`, `critique/`; read the critique's fixes first: one
  shared sheet-activation helper for the marking loop and `_tier_probe_on`,
  real `n_sims` accounting, a replay-blob strat-semantics marker, cost gate
  on Cramorant UL and Malamar). Michael 2026-12-15: analysis sections
  (moveset screen, thresholds, anchors, slayer, mirror population,
  gobattlekit export) MOVE to the strat ("leaning", threshold changes are
  fine; `deep_dive.py --analysis-tier pogodives` moves the screen and
  Phase 2 and records `state['analysis_mode']` / `strat_seats`, and the
  mirror slayer follows it, and every server-side analysis reader, the
  mirror population and the dive card's robustness read that tier only,
  `deep_dive_rendering.analysis_modes`, and so does the gobattlekit owned
  bundle (`export_owned_breakdown_bundle.grid_key`); every registry dive
  runs `--policy both --analysis-tier pogodives --sandbox-links`
  (`dive_registry.DEFAULT_POLICY`, PLAN2 R1, CHANGELOG 2026-12-16), so the
  pages open on the strat and the narrative's headline numbers follow it;
  still on PvPoke play: compare pages (`compare_loadouts` reads
  `0_pvpoke`), the CD articles' opponent-IV variants, bake dashboard,
  joint-IV / Worlds; the matchup web follows the strat,
  `build_matchup_web.DEFAULT_POLICY`, Michael 2026-12-16); Master League gets the strat (measured: top-250 ML, 7,918 of
  562,500 cells change for the adopter, 59 wins gained / 0 lost, bait on;
  the ML IV guides run on it, `run_iv_guides.GUIDE_POLICY`, Michael
  2026-12-16, one tier and no toggle; their links still open PvPoke's own
  line, with a note on the page: sandbox links for the guides are not built); "no difference" is
  computed per opponent row as well as per page; the Cramorant bar is
  sheet + U1 vs U1 alone (`cramorant_certify.py`, PLAN2 C2); cold vs
  migration decided when the rule is final.
- **Strat cells link to a PvPoke sandbox replay** of our line
  (`scripts/pvpoke_sandbox.py`), built now, not a caveat. The module is
  ready (PLAN2 X1, CHANGELOG 2026-12-16: mirrors, move-id links, @51
  levels, `verify_urls` batch, `replay_mismatches`), and so are the
  bake-time builder (X2, `deep_dive_lib/sandbox_cells.py`, `deep_dive.py
  --sandbox-links`, on for every registry dive since R1; the bake needs
  node and `../pvpoke` at the data cache's gamemaster, checked before the
  first dive by `run_website_dives.check_sandbox_preflight`, not in
  `--dry-run`) and the page link rule (X3, `scripts/deep_dive_sandbox.js`, only
  on pages with `DATA.sandbox`). Open: which-build examples are not yet
  named spreads (computed from the blob at render, after the builder runs);
  owner calls O7 (`PAGE_LINK_PARTIAL_BUFFS`), the two link tooltips, and
  the `-4-4-1-1` bait digits of a `:nobait` plain link; one real-browser
  check per publish ("Handoff: before publish").
- **Strategy page** (live since 2026-12-21, CHANGELOG; the
  page calls rule U1 "Go down fighting", GDF). Open: a Cramorant cert
  section (SS vs US from the record); the ML pool is Mega Master League
  only at level 50 (`MASTER_LEVEL`), owner's call; two example rows
  (UL bait off Cetitan vs Alolan Sandslash 0-2, ML bait off Mega
  Dragonite vs Kyurem 1-1) show no plain PvPoke link: with bait off our
  PvPoke play keeps Super Power out of a shield it cannot get past
  (divergence 6, `docs/pvpoke_divergences.md`) where PvPoke throws it;
  score and HP agree, the line does not (traced 2026-12-21,
  `userdata/lab/strat_links_20261221/`); a note under the tables says a
  dash is a left-out link; the page does not say that GDF is 1v1 play against an
  opponent that throws its KO at once (Michael 2026-12-20: in 3v3 a
  shieldless Pokemon often farms on to force that throw; count in
  `userdata/lab/u1_cheap_throw_20261220/`: in 5,864 of 5,874 GL throws
  made short of a bigger move, PvPoke play fainted holding energy) beyond
  one sentence in the intro; dive pages cannot deep-link one battle (the
  strategy page's three paired links stand in), and their own sandbox
  links are hard to find (Compare candidates, six spreads, tooltip only).
- **Cramorant (screened 2026-12-15, stride 13, verified; lab
  `userdata/lab/hold_bug/p4_cram/`):** the sheet's marginal value over
  U1-only is >= 0 in all 720 slice-scenarios, vs PvPoke and vs strat
  opponents. GL Peck / Hydro Pump + Surf, PvPoke opp IVs, 0v0 is below
  the PvPoke tier but passes the new bar: a stated U1 limit, not a bar item
  (design doc). Open: (b) mirror exemption shipped (CHANGELOG 2026-12-15); (c) stride-1 certification before the
  bake (PLAN2 C6): `cramorant_certify.py --simulate-us --stride 1
  --with-ss`, runbook in `docs/cramorant_policy_plan.md` (about 2.9 h at 3
  workers, INFERRED, now that `SP_UP = 'off'`); look first at GL
  Peck / Dive + Fly 2v2 bait (+0.045 mean at stride 1 on the lab engine;
  on a 16-IV stride-256 sample, SS simulated, its 2v2 bait cells fail at
  both opponent-IV modes, net -4 / -5).
- **Pages:** the dive page's Strategy toggle, default, "no difference"
  state, rank-1 / mirror view notes and hedged row marks are in (PLAN2 P2,
  CHANGELOG 2026-12-16; public wording owner-approved). Open: row marks are on the opponent-filter list only
  (not the compare table or matchup-diff lists); site tagline and attribution (P3);
  pre-existing raw PvPoke-tier mode names in the brief
  ("Fails in: rank1:nobait", "Floor cell in pvpoke:nobait"); the view note
  and row hovers count over all shield scenarios (`tierDiff` has no
  per-scenario split; the text now says so); the "Wins vs mirror cohort"
  axis stays on the analysis play after a toggle (baked
  `mirrorWinsByIv`); the scatter hover's reference-IV diff still tests
  `=== 'rank1'` (a `rank1:*` view diffs against the PvPoke-default IV).
  Sparse PvPoke-tier grids (P4, CHANGELOG 2026-12-16) are in behind
  `deep_dive.SPARSE_PVPOKE_TIER` (on): owner call O2 (the Meta Explorer
  export needs no sparse format: strat modes are coded against their
  PvPoke twins, P5). A re-render changes every
  Cramorant page's sha: re-run the certifier after the last one
  (CRITIQUE2 F6).
- **Meta Explorer** carries both plays (PLAN2 P5, CHANGELOG 2026-12-16):
  pgdx v2, a Strategy switch on the dive pages' key (wording
  owner-approved). Open: the live
  `userdata/meta_export` is v1, so `publish_website.sh` stops at the meta/
  rebuild (`build_meta_report_page.check_export_version`) until
  `meta_export.py --all` re-exports (about an hour; the real-export tests
  skip until then); before the bake that re-export refuses the two
  marker-less Cramorant blobs, so their v1 files stay and `write_manifest`
  refuses the mixed directory (exit 1, files named): delete the v1
  Cramorant files by hand to publish the Vegas meta without Cramorant, or
  re-export after the bake.
- **Follow-up rules, unmeasured:** holder-with-shields deaths; fast-KO
  holds; a "throw your lethal move" rule for strat sides (would remove the
  [910] holds U1 loses to when both sides are on the strat).
- Our Aegislash farm-rule port tests max affordable damage where PvPoke
  tests `bestChargedMove.damage`; not in `docs/pvpoke_divergences.md`.
- **Reply to the community reporter:** owed; draft in chat 2026-12-20,
  written after the strategy page went live (publish 2026-12-20). The
  reporter-sheet comparison (`userdata/lab/hold_bug/reporter_sheet/`) was
  re-run 2026-12-20: every cell equals the 2026-12-17 run. Still a guess,
  not checked: the "turns-to-live" cause of the battles their patch misses.
  A PvPoke patch for rule U1 (2026-12-22, to send to the reporter, who
  asked for one): `userdata/lab/hold_bug/p7_gdf_patch/` (gitignored; diff
  against pvpoke `175bbf479`, `Battle.js` + `ActionLogic.js`). Patched
  PvPoke vs our U1 on both sides: of 839 sampled GL / UL cells where stock
  PvPoke equals our PvPoke play, 831 exact on score, winner and charged
  log and 8 (all Cramorant) equal on score and winner with one extra
  logged throw; the other 113 sampled cells differ before the patch
  (mostly Aegislash and Mimikyu at the sample's off-default IVs: not
  looked into, so the Disguise clause is thinly covered).
  Michael's answer on the Charcadet Community Day dive (Armarouge,
  Ceruledge: not in the registry): queue it once the Community Day move's
  stats are reliably known. Michael's exception to the by-role rule
  (2026-12-19): the reporter is credited by Reddit username on the
  strategy page only (intro and methods passages,
  `articles/pogodives-strat.toml`); by role everywhere else.

## Minior -- open items (port shipped 2026-10-24; record: CHANGELOG 2026-10-24)

Michael 2026-10-24: "take your recommendation. we can improve later" -- the
port is PvPoke-exact on its 90 oracle cells; these are the loose ends.

- **Medicham vs Minior links:** before linking any Medicham-vs-Minior PvPoke
  battle from a page, check which seat PvPoke puts Medicham in (seat 1
  reproduces our 1-2/2-2 numbers; DEVELOPER_NOTES Minior "2 of 702"). Any
  re-sweep pins `level=50` for Lickitung.
- **Minior GL pages: published 2026-12-06 on Michael's go** (built:
  CHANGELOG 2026-10-24 (night)). Still open on the live pages: (a) `anchors.py` breakpoint/bulkpoint
  labels use CORE stats on both sides (~15% of spread pairs swap attack
  order across forms; labels only): caveat or decide; (b) the callout's
  "(Core only)" pointer is plain text, not a link; (c) the Core-only mirror
  has no PvPoke link (PvPoke can't start a Minior in Core): say so or hide
  the slot; (d) tier-card anchors read "Minior Core (Move)", not "Minior
  (Core)"; (e) the Mimikyu-ordering fix touches 2 of 693 cells. The hand-built
  UL/ML pools still read DRIFT and are not inputs; the pool preflight checks
  every pool, not the selected dives' (small runner change).
- **Minior UL pages: published 2026-12-06; the Core page's shell level is Michael's
  decision** (CHANGELOG 2026-10-25; readings:
  docs/validations/2026-10-25_minior_ul_level_readings.md). The 55 ceiling
  is confirmed in-game, so +6 CPM entries (PvPoke 52.5-55) are owed
  regardless. That is an engine bump that must first pin the Aegislash
  shield-level clamp (formchange.py:222 `max(CPM)`) at 52; predicate "Minior
  or Aegislash on either side". Below the ceiling PvPoke's formula is wrong
  too: low IV totals (<=20) get no boost (shell = Core + 0.5; total 21 is
  boosted, re-read 2026-11-20, game unchanged), and the boost formula
  above it is open (Ultra multiplier 1.5 to 1.64, rising with IVs). Next:
  decide the model. Until
  then the UL Core page keeps its caveat callout; the
  Core-only page is unaffected.
- **Level rule:** `MINIOR_HALF_LEVEL_STEP` (False = PvPoke's simulator path).
  Re-check go-iv PR #48 and pvpoke master for a settled rule before a bake.
- **Report 11** (`docs/pvpoke_bug_reports.md`) stays a draft: Michael
  2026-10-24, not filing anything upstream while PvPoke has not responded to
  the 2026-07-16 batch.

## PvPoke a8d512b52 port -- open items (record: CHANGELOG 2026-12-05)

- **The 0.6 knife edge** (Michael 2026-12-05: "let's wait"): Kyurem vs
  Dondozo UL 1-1 fires at 100 of 4,096 Kyurem spreads, non-monotone in
  attack IV; Florges, Ninetales (Alolan), Seismitoad, Enamorus (Therian),
  Sylveon and Yveltal sit at ratios 0.60-0.63. Open: whether pages flag
  rule-driven "breakpoints".
- **Aegislash farm gate, one look owed** (from the B.5 pass, CHANGELOG
  2026-12-05): ours reads the max AFFORDABLE move's damage where PvPoke
  reads `bestChargedMove.damage`, and sits before the DP (PvPoke: after,
  `ActionLogic.js:1043`). The oracle audit is green on it.

## PvPoke sync 2026-11-17 -- open items (record: CHANGELOG 2026-11-05, 2026-11-17)

Re-vetted at pvpoke `d02018eb6` (DEVELOPER_NOTES "PvPoke re-vetting log"):
engine `a6dffb536332`, slayer `1294f3bbff20`, gamemaster `10d0d903c162`.

- Headless mega ML batches: pin `--pN-level` or `initialize(10000)` without
  IV edits (DEVELOPER_NOTES PvPoke bug 12).
- **Thievul/Tinkaton candidate cull (Michael):** Nickit, Tinkatink and
  Tinkatuff cannot reach GL or UL (hundo L51 817 / 984 / 1495 CP) and IVs
  carry through evolution, so rank by the evolved form's page: paste the
  Poke Genie export into its collection box, or `owned_breakdown.py --csv`.
- Data-cache refresh: docs/rebalance_checklist.md section C (`cp` from
  ../pvpoke, incl. the mega rankings; sandboxed runs need
  `GOPVPSIM_PIN_DATA_CACHE=1`).
- Before a cold re-dive: docs/predive_checklist.md (launch + watch lines
  are there).

## OPEN: Bake speed -- residue (record: CHANGELOG 2026-09-25, 2026-09-26/27)

- Undecided (perf doc Q5): the 12 test-pinned replay blobs already missing
  from disk -- re-pin or drop (the tests skip on them today).
- MICHAEL: the 258-blob superseded replay prune (9.5 GB; keep-set rule in
  `docs/perf/2026-09-25_bake_attribution_and_cruft_scout.md` R7) was left to
  you on 2026-09-25, not run by the session.
- Next lever: `--jobs N` dive overlap, `docs/parallelize_dive_plan.md`
  (memory-bound, 4.9-11.6 GB peak RSS per render, September engine). Post-
  mortem 2026-12-06 sizes it at about 2.3x warm at J=3 and 1.24-1.5x cold;
  2x cold needs it PLUS a 1.4-1.7x sim cut (inferred, unrefuted). First:
  sample per-process CPU and peak RSS during the next bake.
- MICHAEL (product): the 4 sweep modes per moveset ({PvPoke, rank-1 IVs} x
  {bait, no-bait}) feed only the opp-IV and bait toggles; one mode is about
  1.9-2.0x cold, rank-1 only 1.55x (shares from Tinkaton GL only).
- Pool-edit re-bakes: pass the league filter to `run_website_dives.py`
  instead of the whole chain (12-06 Wartortle run: 4,334 s vs 11,166 s).
- After the 2026-12-10 warm-bake search (CHANGELOG): the best-buddy L51
  slayer cohort still re-sims on every bake (`cache=None` by design; about
  103 s per real re-bake by the search's A6 notes). Giving it a disk cache
  needs a benchmark seeded with L51 entries. 16 smaller ideas (each under
  3%) are listed in the search's `finish/final-report.md`.
- EUIC 2027 after its first bake: the chain's Meta Explorer step and
  `publish_website.sh`'s meta rebuild have never run with cup files; the
  pool recipe takes movesets from the cup rankings, not the group's own
  (they differ for Ariados, Shadow Armaldo and Shadow Beedrill).
- Untested 1.1-1.3x: L51 sweeps on the batched/twin path (no Ultra
  best-buddy dive was in either search's benchmark).

- After the 2026-12-05 bake: `deep_dive.py` logs "--split-movesets: only
  one moveset surviving" as a WARNING even when the moveset was pinned on
  purpose (both Aegislash pages). Log it at info level when `--fast` /
  `--charged` pinned it. The dashboard already treats it as a note.

## Dive tensors vs per-profile truth -- residue (record: CHANGELOG 2026-09-23..25)

- Re-run the statfx lab's plain-PvPoke cross-check once on the current
  tensors (expect 0 of 165 class pages mismatching; it was 25 of 165 on the
  9ac12a2754a1 bake) to close the loop.

## Thievul CD -- residue (shipped record: CHANGELOG 2026-08-15/16 + TODO_archive)

- MICHAEL: reply to u/LeansCenter on the r/TheSilphArena launch thread
  (as u/SpaceBearAI; open since 2026-08-15). Drafted bullets: 44W-44L
  -> 62W-25L at 1-1/rank-1 IVs/88-mon pool; IW+PR beats PvPoke's
  NS+IW default by ~14 wins; PvPoke overall GL rank 122 -> 41.
  Context: docs/thievul_cd_plan.md "The request". Their post-rebalance
  IV-reshuffle question is actionable now (the rebalance landed).
- MICHAEL: HSH discord message (docs/hsh_message_notes.md) -- the
  draft is pre-Worlds stale (bullets 1 and 5 are written as future
  events that have passed); refresh to post-Worlds framing before
  sending, or kill.
- Shipped thievul robustness pages carry two wording issues from the
  pair-1 review: the 'IV tech without meta cost' card costs 5W on the
  lickilicky page (its own max-meta card shows 63W vs 58W), and the
  debuff-stage cross-check ladder was built from the rank-1 opponent
  instead of the simulated probe (stage -3 renders 21; correct is 22;
  `stage_ladder_from_rank1` in pairs/thievul_lickilicky.toml
  preserves the shipped bytes and documents it). Rebuilding with the
  current kit fixes both -- republishing is Michael's call.

## Cramorant -- open items (record: CHANGELOG 2026-08-24..27, 2026-09-10..12, 2026-09-12, 2026-09-15, 2026-09-27)

**PUBLISH GUARD:** `cramorant_certify.py --check-record` checks the page
sha256, the bar version, stride 1 and SS read from the page: it passes any
page that matches the record, however old the record's engine. Before relying on it after an engine change, re-run the
certification (runbook below).

- After any bake touching Cramorant: run docs/cramorant_policy_plan.md
  "Post-bake certification runbook" (certify -> rehearse -> render ->
  `--check-record`; `publish_website.sh` enforces the last step).

**Michael's open decisions** (leave as-is until answered):

- **Guzzlord 2v2: documented cost or target?** GL Dive+Fly 2v2 nobait:
  -1559 win-cells, +72.6 mean (the rush pads rating onto lost fights and
  pays with 504-519 razor wins). RECOMMENDATION: documented cost -- it
  passes the bar, and every gate retune that removes it fails the UL
  Dive+Fly holdout by -320..-830 net. "Target" means a GL-only 2v2 gate
  conditional (M5 in `docs/validations/2026-09-12_cramorant_deep_vet.md`)
  and a new campaign.
- **Gate-column refactor.** `gate on iff opp_start_shields >=
  my_start_shields` reproduces all 9 rows. RECOMMENDATION: yes, as a
  behaviour-neutral hygiene commit on its own engine-hash bump
  (always-true blessing predicate, like `neutral_batch_20260810`), together
  with deleting the three dead constants (`_POGODIVES_GATE_DPT_MAX`,
  `_POGODIVES_GATE_MIN_ENERGY`, `_POGODIVES_TANK_CHEAP_FRAC`; still in
  `src/gopvpsim/battle.py` and `scripts/cramorant_sensitivity.py` as of
  2026-09-27) and their `cmp_dpt`/`cmp_dpt_e`/`cmp_ready_dpt`/`cheap`
  branches; needs `tests/test_pogodives.py`'s synthetic rows and
  `cramorant_sensitivity.py` updated. Same hash bump: repoint
  `log_cancel`'s `see TODO "KO-EDGE"` comment in battle.py (the KO-edge
  cancelled-action record is the CHANGELOG 2026-08-27 KO-edge
  entry; battle.py can't be touched alone).
- **P-C / P-D, next cycle** (deep-vet doc): P-C = the KO guard at 1v1
  (measured positive in GL); P-D = the constant-free 1v2 `lead_drained`
  (costs most of the row).
- **Jumpluff / Kingdra at 0v1 -- engine side DONE 2026-09-28 (sheet v8,
  rule R; CHANGELOG 2026-09-28 "PoGoDives sheet v8").** Row (0,1) keeps the
  early Surf while behind on HP fraction; stride-1 recert of the GL Peck /
  Fly + Surf page and byte-identity controls on every other page are in
  that entry. Still open: apply `migrate_cache.py --predicate
  cram_0v1_rule_r_20260928` (re-pin --from-engine to the base engine at
  merge), Cramorant GL re-dive, `cramorant_certify.py --out` record,
  article re-render (the 0-0/0-1 cheat-sheet row gained the Surf rule
  text -- Michael reviews), publish on Michael's go.
- **Article follow-ups (Michael's).** The 2026-12-06 rewrite made the
  cheat sheet follow `_POGODIVES_SHEET` and computes the data claims at
  render time (CHANGELOG 2026-12-06). Left for a human read: the four
  showcases are still machine proposals. Outside this repo: the `~/coding/reports/pogo-reports.html`
  Cramorant card still states the v4 "every start scenario >= 0" claim.
- **PvPoke Report 8 -- drafted, NOT FILED** (`docs/pvpoke_bug_reports.md`):
  two `move.moveID` typos in ActionLogic.js, at :378 and :1271 on pvpoke
  d02018eb6 (2026-11-17); the :1271 one makes defenders never shield a
  lethal Cramorant Dive. Check the tracker for duplicates first. (Report 9
  was fixed upstream in e87448291, 2026-09-27: do not file.)

**Lens-grid item, OPEN: the data-cache TTL keeper.** A launch-time
preflight should refuse a bare `run_website_dives.py` run without the TTL
keeper, or the runner should own the keeper. 7090ce0 (2026-09-20) pins the
data cache (`GOPVPSIM_PIN_DATA_CACHE=1`) only inside `overnight_redive.sh`;
a direct `run_website_dives.py` launch -- how the 2026-09-12 rebake ran,
letting the live gamemaster refresh mid-bake -- is still unpinned.

Parked in docs/TODO_backlog.md: the UL Dive+Surf 2v2 tank discriminator
("Policies to add"), the strategy article pair + hard-counters re-derive
("Features to add"), and accepted test debt (a) ("Accepted test debt").

ACCEPTED TEST DEBT (per policy, recorded): (b) The opponent-pool curation
call: see "Opponent-pool curation" under Michael's open decisions above.

## Worlds 2026 -- dormant until 2027

The rest of the dormant Worlds residue (retire-together bundle, editorial
decisions, deferred bakes, polish) is parked in docs/TODO_backlog.md
"Worlds 2026 -- dormant residue".

- Before ANY Worlds re-render or bake: docs/worlds_prep_plan.md "Revival
  standing rules" (gamemaster re-pin, `WORLDS_RERENDER=1`, publish/bake
  rules; a 2027 bake is new-mechanics).
- **Un-skip at the 2027 cycle** (or earlier if IV-robustness needs them):
  the three Worlds artifact tests skipped in e044959
  (`test_worlds_meta.py`, `test_worlds_bake_guards.py`,
  `test_build_worlds_pair_pages.py`; reason in each skip marker).

## Article regen triage (Twilight Trails, post-2026-09-08)

The per-article regen / no-regen triage (Michael 2026-08-31; gate = meta
relevance in open + cups) folds into the season-start teardown
(`docs/article_archive_plan.md`). Residue:

- **Oinkologne CD article** (`articles/oinkologne-cd-2026-05.toml`, never
  rendered, 6 PLACEHOLDER bodies): regen-vs-drop on the open+cups meta test
  before any authoring; Take Down 5->14 power can invert its Mud Slap vs
  Tackle/Take Down thesis.

Still open, Michael's: what counts as "in the meta" for the cups half,
given the season ships eight of them (Willpower, Retro, Mega Color,
Little, Fantasy, Halloween, GO LAIC, Mega Catch).

- At each new season's start ALL prior-season surfaces come down (Michael
  2026-09-02; no staleness markers, removal not caveats): policy, removal
  mechanism + season-start bake checklist in docs/article_archive_plan.md
  "Site lifecycle and removal policy".

## Mirror population -- open residue (built 2026-09-28, e83a834 / d5ca413; record: CHANGELOG 2026-09-28)

Decision of record: `docs/expert_verdict_plan.md` "Mirror population:
decision of record". Schema: the `scripts/deep_dive_lib/mirror_population.py`
module docstring.

- Corpus coverage: a page shows the population block only after a re-dive.
  The 2026-11-17 Tinkaton blobs carry `state['mirror_population']`; the
  rest of the corpus gets it on the next (cold) bake.
- Residue: (b) only the 1v1 scenario is printed (all nine are in
  `population_facts`); (c) league cap only -- an L51 section keeps the
  cohort paragraph; (d) the plot's mirror trace + caption still read the
  cohort; (e) a thresholds-TOML override list of what the community runs
  (candidate 3) is deferred; (f) the block is not gated on the mirror being
  a decision cell (the cohort paragraph was), so it appears on arms that had
  none (Melmetal GL arms 1-2) -- Michael to confirm.

## "Which one to build?" -- what is next (record: CHANGELOG 2026-09-12..22)

Design of record: `docs/expert_verdict_plan.md`. The build brief (v2/v3),
the spread-sets and builds-lattice analyses and the section's v4 (rounds
1-10) are shipped; see CHANGELOG. Open:

- **Retire the flavor guide's `[Recommended]` badge AND the "almost any will
  do" catch phrase** (Michael 2026-09-12, D10: two separate commits "when the
  brief ships"). NOT done: both still in `scripts/deep_dive_narrative.py`
  (:52, :1368, :1399) and the badge is on all 136 local dive pages
  (2026-09-27).
- **Shield scenarios in the section:** the v4 Build-criteria presets (all
  nine equal / even shields / 1v1 only) partly cover follow-up (1); a
  section-own selector over any one of the nine scenarios is not built.
  Follow-up (2), a usage prior over shield states (lead / safe swap /
  closer), needs an expert-supplied or usage-derived prior the sim does not
  have ("lead-and-closer" placeholder was skipped in v4).
- **Spread sets** (report `~/coding/reports/gopvpsim-spread-sets-2026-09-15.html`):
  (1) the per-arm set-keeping cut (18 per arm) still uses the old interest
  score; adopt the material-cells ranking and re-run the corpus (~2.5 h,
  nice'd); (2) extend the score column to the corpus; (3) export explicit
  IV lists to gobattlekit behind its four-target cap (the color-group plot
  half of this shipped as v4). Not re-verified item by item after v4:
  `deep_dive_builds.py` still ranks kept sets by `rank_interest`, and the
  gobattlekit export had not been run as of 2026-09-22.
- **Builds lattice** (report `~/coding/reports/gopvpsim-builds-lattice-2026-09-16.html`):
  (1) the lattice searches only the 18 named sets per arm (a hand-built
  (Def, HP) box out-guarantees every lattice region on 45 arms: the
  generators are the binding constraint); (2) decide the material /
  all-modes bars for headlines (the median build guarantees ZERO cells
  that are both material and survive all opponent IV/bait modes); (3)
  objective B under the prior needs the per-scenario win cube. Item (4),
  the product, shipped as v4.
- **Which-build JSON sidecar for the gobattlekit native app** (asked
  2026-12-30 by its session; waiting on Michael for priority). Today the
  app bundles a snapshot its own exporter scrapes; the page's `wb-data`
  payload is a renderer payload, not a contract. Wanted: a versioned JSON
  per dive page, listed in the site manifest, numbers not captions.
  - Identity: page slug, species, shadow, league, moveset, opponent count,
    decision-matchup count over all shields, level cap, and the manifest's
    `engine_hash` / `gamemaster_hash` stamps; a `simulated_at` date.
  - Per shield preset (all / even / 1v1 only): label, decision-matchup
    count, the ordered builds, the "family around X" regions.
  - Per build: role (primary, fork, bulk, wide); the member set as an
    exact list or 4096-bit mask (the app treats the set as truth); size;
    the rule as structured data (stat floors, Def/HP staircase steps,
    linear coefficients) plus its text; fit as numbers (extra, missed,
    exact flag); guaranteed wins as numbers (in the preset, over all
    shields, how many material, how many hold in every opponent-IV / bait
    mode, modes run); the best member with its wins and total.
  - Per family: the same set and rule, and guaranteed wins WITH the shield
    scope they are counted over (the page prints them over all shields
    even on the even and 1v1 views).
  - Related asks from the same session, also open: the live
    `meta/data/manifest.json` is served uncompressed (1.48 MB; 184 KB
    gzipped), so gzip it server-side or split it per league; the manifest
    has no per-dive date.
- **Rankings-vintage sensitivity** (49507a3, 1d33e7c): opponent PvPoke
  ranks are a LIVE read at render time (`build_opp_meta_ranks` ->
  `get_rankings_for`), so a rankings refresh can change a page's verdict
  with no sim change (2026-09-15: Charjabug 60 -> 41 deleted Melmetal's
  floor). Bakes now see one vintage via the chain's data-cache pin
  (7090ce0; the direct-launch gap is the TTL-keeper item in the Cramorant
  section). Proper fix still open: stamp opponent facts (ranks, default
  builds) into the blob at dive time (expert_verdict_plan Phase 0 "blob
  stamping") so replay re-renders cannot drift; other test modules that read
  live rankings were not audited.

## PLAN ONLY: parallelize the dive step

- **Parallelize the dive step (`--jobs N` in run_website_dives.py): PLAN
  ONLY** -- do not implement without Michael's go (2026-09-12).
  Memory-bound (4.9-11.6 GB peak RSS per render), ceiling <=6.9 h serial.
  Plan + measurements: `docs/parallelize_dive_plan.md`.

## Engine bug-hunt round 2 (2026-07-02) -- open residue

(Report: `docs/reviews/2026-07-02_engine_bug_hunt_round2.md`; all 16
findings dispositioned, record CHANGELOG 2026-07-03 + 2026-08-09.)

- **js-parity residue** (LOW): winsMirror branch of the collection-table
  "Gives up vs #1" column (`deep_dive_engine.js` ~:1673-1711, inside the
  `patch_dive_gives_up_column.py` REGION_SHA256 pin) reuses that header for
  a mirror win-shortfall COUNT. Rename when something next pays the
  re-stamp.

### Open follow-ups (non-gating; render/tooling-only ones re-render from replay)

- **[cli] breakpoints max-level default divergence:**
  `iv_breakpoints`/`iv_bulkpoints` default attacker/defender max level
  to 51.0 while `iv_rank`/`at_best_level` default to LEAGUE_MAX_LEVEL
  (50.0 in GL/UL), so `scripts/breakpoints.py`'s rank column and damage
  table can disagree on level for EVERY species. Changing the default
  moves every CLI number -- needs its own scoped decision. (Surfaced by
  the BP-3 fix `89bf7b1`, which strictly reduced the mismatch.)
- **[render, product decision] js-parity-3 scale half:** on a
  `--species-iv-floor` dive, `spRanks` is dense 1..n over the pruned
  subset while `rankLookup` stays global 1..4096, and the JS column
  interleaves both scales. Fix = bake spRanks from
  `compute_rank_lookup` (rank table needed before the DATA block,
  alt-cap for the L51 twin, "(Shadow)" key path) -- and it changes what
  IV-floor pages display (rank 1 may not appear at all). Caveat
  documented at `deep_dive_engine.js:~1270` + `sp_rank_array`'s
  docstring.
- **[render] matchup_clusters' own SP rank**
  (`deep_dive_matchup_clusters.py:~980-983`) is a FOURTH convention
  (argsort over the 2dp display arrays); it now diverges from the
  unified three post-`881d415`. Fixing changes rendered cluster
  "SP #a-#b" labels.

## Top-N opponent filter + limited-cup dives -- Phase 3

Phases 1-2 shipped (CHANGELOG 2026-07-03). Open: Phase 3 -- more cups,
legality-filter eval, app-side cup toggles (needs a coordinated
`default_thresholds.toml` format axis), mega engine. Plan:
`docs/topn_cup_filter_plan.md`.

## Morpeko dive is missing its form-change note

- **A Morpeko dive must carry a form-change note at the top** (Full Belly
  <-> Hangry toggles AURA_WHEEL Electric/Dark after each charged move; same
  `_FORM_CHANGE_NOTES` mechanism, `scripts/deep_dive.py`). The trigger has
  fired: a Morpeko (Full Belly) GL dive exists locally in
  `userdata/website/morpeko-full-belly-great-league/` (rendered 2026-09-27)
  WITHOUT the note (`_FORM_CHANGE_NOTES` has no Morpeko entry). Add the
  entry and re-render from replay; publish-blocking if the page is live.

## Bake dashboard -- open items (record: CHANGELOG 2026-12-06)

- Cup dives have their own "Cup" rail and histogram group since 2026-12-10
  (CHANGELOG), in the accent color: no league hue of their own, no timing
  history yet (their ETA is a guess on the first bake), and the replay-blob
  browser still lists league blobs only.

- The code is the package `scripts/bake_dashboard_lib/` (35 modules; its
  `__init__` docstring lists them). Left by the refactor: the state is
  still module-level (registered in `bd.STATE`, not passed as a
  context); `panels.py` is 1,337 lines; `layout._render1` calls up into
  `browser`; `details.cell_rows` has an unused `import numpy`. The
  before/after dump tool (2,472 scenes) is uncommitted, in
  `userdata/validation_20261206/dashboard_refactor/`.
- First use of some layouts (`d`, `/`, `l`, `i`, `v`, `x`) paints an
  approximate frame, then the exact one 100-280 ms later; `v` / `x` are
  never prewarmed. NOT fixed by the refactor.
- The header counts one failed sprite fetch where the log has two (the
  snorlax rename line has no WARNING prefix); 80x24 is one row off.
- Never tried in a real terminal: Ctrl-Z / fg, mouse mode 1003,
  Terminal.app draw cost, shell state after quit.
- `scripts/overnight_eta.py` should read the chain log's `timing:` /
  `ML timing:` lines.

## Site polish

- Meta Explorer selection bar (Michael 2026-12-10: "completely redundant
  because we could just click a cell? If so, let's remove it"). Checked:
  the A/B chips, swap and clear all have a matrix equivalent (the mirrored
  cell, a second click on the pinned cell, the row and column headers for
  My Pokemon). The type-two-names box has none, and it is the only picker
  that does not need the 41 x 41 EUIC matrix. Not removed; Michael to say
  whether the whole bar goes or only the chips and buttons.

- **Favicon.** pogodives.com has never had one (the 2026-08-27 publish
  removed DreamHost's 0-byte placeholder `favicon.ico`/`favicon.gif`,
  provisioned 08-24 -- we never made a real one). To add: drop
  `favicon.ico` (or PNG + `<link rel="icon">` in the templates) into
  `userdata/website/`; it then rides every publish. Candidate art: the
  Cramorant HOME sprite / a dive-flag glyph.

## Deferred cleanup: backwards-compatibility removal pass

- **parse_types lazy alias in data.py** (`data.py:637` `__getattr__`):
  gobattlekit's `tools/threshold_export/export_thresholds.py:55` still
  imports it from `gopvpsim.data`. Unblocked (Worlds 2026 is over): switch
  that import to `gopvpsim.moves`, re-pin
  `tests/test_gobattlekit_api_pin.py`, delete the alias.

## Battle simulator

* **PvPoke upstream** (filed 2026-07-16 as #378-#382; record in CHANGELOG
  "Archived: PvPoke bugs found"). Open: Report 5 held back (paste-ready,
  `docs/pvpoke_bug_reports.md` "Holding back for now - Report 5"; if filed
  later, adjust the opener's "5 reports today" line and re-check
  `git log 10fd1a6e4..master -- src/js/` first); engage with Matt's
  replies as they come (don't re-ping); site 429 vs headless 510
  (Aegislash SB-only vs Azumarill) unexplained, possibly Report 9's
  double-sim root cause (fixed upstream e87448291), see that doc's header.
  Until resolved, don't cite harness ratings as site-reproducible in
  razor-thin cells.

* **Known PvPoke divergences** -- DEVELOPER_NOTES "Known divergences from
  PvPoke implementation" + `docs/pvpoke_divergences.md`; audit baseline
  lives in DEVELOPER_NOTES "Current status" (re-audit:
  `python scripts/audit_oracle_harness.py`).

## Tests to add

* **pvpoke.com/battle round-trip for the iv-tech no-bait oracles**
  (Tinkaton 0-1 vs Shadow Altaria, Spidops 1s vs Altaria): click through
  the key cells on the site when convenient (human step).
* **BUG: "Which one to build?" is dropped on GL dives run with
  `--opponents N`** (found 2026-12-03, verified on `9412ba4`). The pool
  label `f"Top {N} from {args.league} rankings"` (`deep_dive.py`) reaches
  the brief's G-words guard as `pool_label`; lowercase "great" is in
  `BANNED_WORDS` (only "Great League" is exempt), so the guard raises and
  the section is omitted for every moveset. Website dives use
  `--opponents-file` and are unaffected, but the shared `small_dive_html`
  fixture (Marill GL `--opponents 2`) hits it, so no fast-tier render test
  sees that section from the fixture. Fix: label the pool with the pretty
  league name, or exempt the label from the word gate; ship with a test
  that the fixture renders the section.
* **Test renders fetch sprites over the network** (found 2026-12-03;
  observed as sandbox denials to img.pokemondb.net, not traced further).
  Every in-process dive render in the suite tries to download the focal's
  sprite; offline it serves the stale cached copy and the tests pass. Add
  an offline pin for sprite fetching (like `GOPVPSIM_PIN_DATA_CACHE`) and
  set it in the tests.

## Refactoring

* **Pain points captured during real debugging** — memory file
  `project_post_ship_cleanup_pain_points.md` in the retired
  pogo-simulator project's dir
  (`~/.claude/projects/-Users-mglerner-coding-MGLPoGo-pogo-simulator/memory/`):
  silent early-returns with no logging, hardcoded magic numbers
  assuming `nS=9`, parallel call-site duplication, free-form-string
  opponent identity, `data_obj`-as-mutable-bag (the note's
  replay-from-saved-state and `id()`-keyed-cache items are marked
  resolved there, arc S4). Specific friction encountered while
  diagnosing the 2026-04-25 mirror-tier-synthesis no-fire bug;
  read this *before* starting the deep_dive.py split below so the
  cuts address actual pain rather than aesthetic ones.

* **deep_dive.py split step 6 (not scheduled):** extract the page-assembly
  half of `generate_interactive_html` into `deep_dive_lib/page.py` (`main`
  stays). `build_collection_data()` is already extracted
  (tests/test_collection_data.py). Doc gap: DEVELOPER_NOTES has no
  `deep_dive_lib` entry (layout lives in `deep_dive_lib/__init__.py`); no
  dedicated test_render.py / test_sweep.py. Don't recreate the originally
  planned `deep_dive_lib/anchor_flips.py` / `slayer.py` (spawn workers are
  test-pinned in deep_dive_slayer.py).

## User-facing documentation (Reader's Guides)

- **Review the IV Robustness guide** (`guides/iv-robustness/`, at
  `authorship=ai` -> promote to `both`).
- **Glossary gap:** `docs/concepts.md` does not define the envelope-crosser
  vocabulary the dives print (`elevated-band-crosser` /
  `depressed-band-crosser`, `deep_dive_rendering.py:~1551`); found closing
  the Shadow Sableye GL bands reminder (CHANGELOG 2026-09-22).

The IV Flavor Guide write-up is owed to an HSH Discord member (the
write-up commitment note lives in the retired pogo-simulator project's
memory dir, not this project's) — the guide sits at `both` today; promoting it to
`expert` is the closing of that commitment.

## Turn-system / Aegislash residue

History: CHANGELOG 2026-09-02..03, 2026-09-09..10, 2026-09-27/28.

- **Aegislash Blade-atk fix (CHANGELOG 2026-09-27, 2026-09-27/28): publish
  pending.** The GL re-dive is local; published GL pages still carry the old
  Aegislash numbers + G-caveat stamp until the next push (Michael's call).
- **F1 (decide):** farm-gate ordering vs PvPoke's farm-down early return
  (touched set: Aegislash either side). F2a/F3/F4 closed (CHANGELOG
  2026-09-28).
- **Threshold-TOML prose (3b(c) of the 2026-09-09 re-vet):** 182
  descriptions cited a decimal number in prose; each one whose underlying
  threshold moved is now a wrong published sentence. e35db9f has since
  archived the 58 derived stat-cutoff spreads, so re-count first
  (`grep -hE '^\s*description\s*=.*[0-9]+\.[0-9]+' thresholds/*.toml`
  finds 135 single-line hits on 2026-09-25; not the same method). Where a
  value is re-derivable we can propose it, but which bulkpoint defines a
  named spread is editorial and stays Michael's; ship-mode narrative
  policy applies.
- **Duplicate `af-<hash>` DOM ids** (low, standards-only):
  `deep_dive_rendering.anchor_group_id` emits them once per moveset
  section; 0 anchor targets affected (measurement + template-stripping
  trigger: `docs/predive_checklist.md` Lens 4). Fix when the renderer is
  next open.

## Backlog (someday / maybe)

Long-tail design notes, research reproductions and the UI wishlist live in
`docs/TODO_backlog.md`; finished work in `CHANGELOG.md`.
