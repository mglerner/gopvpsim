# Reddit Post B: working notes

Status: collecting candidates. Nothing here is drafted post text.
Started 2026-12-05 during the post-move-update cold bake.

## Theme

Cases where stat product (SP: Attack x Defense x HP at the league cap,
the usual "rank 1 IVs" measure) is clearly not the whole story: the
spread with the best simulated results sits far from SP rank 1.

## Format constraints (Michael, 2026-12-05)

- Reddit limits the number of links and the number of images in a post
  (exact limits not yet looked up).
- So: build ONE combined image from the candidate charts, and link to
  pogodives ONCE.

## Candidates

Numbers below were recomputed 2026-12-06 from the published bake's
replay files (the 69-opponent Great League pool, i.e. with plain
Wartortle added), through the bake dashboard's summary cache
(`scripts/bake_dashboard_lib/spgap.py`), primary moveset only. They
replace the 68-opponent figures read off the terminal on 2026-12-05.
They are still leads, NOT verified figures: re-read every number from
the published dive page before it goes in a post.

Columns: "avg" is the mean battle score over 69 opponents x 9 shield
scenarios (PvPoke-default opponent IVs, baiting on, level cap 50);
"won" is matchups won out of 621 (69 x 9).

| Dive                   | Moveset                             | Spread    | IVs      | SP rank | avg   | won |
| ---------------------- | ----------------------------------- | --------- | -------- | ------- | ----- | --- |
| Shadow Vigoroth (GL)   | Scratch / Brick Break, Rock Slide   | SP rank 1 | 1/15/15  | 1       | 506.8 | 289 |
| Shadow Vigoroth (GL)   | Scratch / Brick Break, Rock Slide   | best avg  | 14/15/12 | 1354    | 509.3 | 302 |
| Shadow Vigoroth (GL)   | Scratch / Brick Break, Rock Slide   | most won  | 14/13/15 | 1243    | 509.3 | 304 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | SP rank 1 | 0/12/15  | 1       | 491.1 | 297 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | best avg  | 3/5/15   | 116     | 491.9 | 303 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | most won  | 1/3/15   | 127     | 490.6 | 303 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | SP rank 1 | 2/15/15  | 1       | 516.3 | 315 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | best avg  | 1/6/15   | 32      | 520.6 | 324 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | most won  | 1/14/4   | 34      | 519.8 | 327 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | SP rank 1 | 0/15/9   | 1       | 480.2 | 297 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | best avg  | 7/4/14   | 548     | 481.9 | 300 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | most won  | 10/1/3   | 2392    | 477.1 | 305 |

### Shadow Vigoroth (GL): the strong one

- The scatter (avg score vs SP rank) splits into two clean bands about
  5 points apart across the whole rank range. The best spread is in the
  upper band at SP rank 1243 to 1354; SP rank 1 is in the lower band.
- 15 more matchups won than SP rank 1 (304 vs 289).
- The terminal chart was checked by eye against the dive page's two
  headline charts on 2026-12-05 (the 68-opponent bake): same bands,
  same top point, same 284 / 299. Not re-checked at 69 opponents.
- Unverified reading: the band split looks like an Attack breakpoint
  that the bulky high-SP spreads miss. The page's legend names Attack
  builds against Araquanid and Empoleon, and tags the rank-1 end
  "Empoleon (Shadow) Bulk". Still owed: which opponent and move cause
  the split, and whether it holds with rank-1 opponent IVs.

### Shadow Annihilape (GL): definitely in (Michael, 2026-12-05)

- Two bands again, about 4 to 5 points apart, but here they converge
  toward SP rank 1, and rank 1 itself (2/15/15) sits in the LOWER band.
- The best spreads are only ranks 32 and 34, so this is not "ignore
  stat product": it is "the very top of the list is on the wrong side
  of a threshold". 12 more matchups won than rank 1 (327 vs 315), 4.3
  avg.
- The two winners trade Defense and HP in opposite directions (1/6/15
  and 1/14/4; ties not re-counted at 69 opponents). Both have Attack IV 1
  where rank 1 has 2... so whatever separates the bands is NOT simply
  "more Attack". Unverified; work out what it is (a bulkpoint? a level
  difference: both are level 17.5 vs rank 1's 17?) before writing it up.
- Moveset shown is 1 of 6 for this dive.

### Malamar (GL): worth a look (Michael, 2026-12-05)

- A different shape again: the cloud is wide and nearly flat. SP rank 1
  (0/15/9) and a rank-548 spread (7/4/14) have nearly the same average score
  (480.2 vs 481.9), so here SP rank 1 is fine on average.
- The interesting point is "most won": 10/1/3 at SP rank 2392 wins 305
  matchups against rank 1's 297 while averaging 3.1 points LOWER (477.1).
  It wins more fights but wins them narrowly / loses the rest harder
  (unverified reading). Tied with 2 other spreads.
- Possible angle for the post: "best average" and "most wins" are
  different questions, and they can point at opposite ends of the IV
  list. That is a second theme, separate from the band-split cases;
  decide whether one post can carry both.
- Moveset shown is 1 of 5 for this dive.

#### Malamar: what 10/1/3 gains and loses against SP rank 1 (0/15/9)

STALE: this subsection is the 68-opponent bake (293 vs 300 wins, net
+7). The published 69-opponent bake reads 297 vs 305 (net +8);
recompute the lists from the 2026-12-06 Malamar replay file before
quoting any row.

Computed 2026-12-05 from the dive's replay file
(`userdata/replay/20261205_165834_Malamar_great.replay.pkl.gz`,
moveset Psywave / Foul Play, Superpower, PvPoke-default opponent IVs,
baiting on). A win is a score above 500. The totals reproduce the
dashboard (293 and 300 wins, 480.9 and 476.1 avg). "Shields" is the
page's scenario label; which side is written first was NOT checked
here, so confirm it on the page before quoting a scenario.

Stats at level 24.5: 0/15/9 is 117.04 Atk / 119.02 Def / 138 HP;
10/1/3 is 123.65 Atk / 109.76 Def / 134 HP.

Net +7: it gains 24 matchups and loses 17. Where both spreads win,
10/1/3 scores 6.1 lower on average; where both lose, 9.0 lower. That
is why it wins more and still averages less.

Gained (24): rank 1 loses, 10/1/3 wins.

| Opponent            | Shields | 0/15/9 | 10/1/3 |
| ------------------- | ------- | ------ | ------ |
| Annihilape          | 0v1     | 360    | 574    |
| Annihilape (Shadow) | 0v1     | 360    | 503    |
| Cradily             | 2v1     | 447    | 578    |
| Electrode (Hisuian) | 0v0     | 482    | 522    |
| Electrode (Hisuian) | 0v1     | 265    | 522    |
| Electrode (Hisuian) | 2v2     | 400    | 768    |
| Fearow              | 0v0     | 491    | 552    |
| Florges             | 2v1     | 459    | 656    |
| Lopunny             | 0v1     | 491    | 682    |
| Malamar             | 2v2     | 352    | 623    |
| Malamar (Mega)      | 2v2     | 379    | 619    |
| Malamar (Shadow)    | 0v0     | 312    | 660    |
| Malamar (Shadow)    | 1v1     | 352    | 619    |
| Malamar (Shadow)    | 2v2     | 392    | 578    |
| Mandibuzz           | 2v0     | 385    | 582    |
| Mantine             | 0v0     | 487    | 597    |
| Medicham            | 0v0     | 446    | 705    |
| Mimikyu             | 2v2     | 378    | 589    |
| Quagsire (Shadow)   | 1v1     | 459    | 686    |
| Sableye (Mega)      | 2v1     | 495    | 712    |
| Thievul             | 0v0     | 413    | 578    |
| Thievul             | 2v1     | 456    | 600    |
| Toxapex             | 0v0     | 474    | 589    |
| Toxapex             | 1v2     | 411    | 526    |

Five of the 24 are Malamar mirrors (plain, Shadow, Mega). The higher
Attack wins charge-move priority (CMP: when both sides throw a charged
move on the same turn, the higher Attack stat goes first) there;
unverified that CMP is the mechanism, but it is the obvious candidate.

Lost (17): rank 1 wins, 10/1/3 loses.

| Opponent             | Shields | 0/15/9 | 10/1/3 |
| -------------------- | ------- | ------ | ------ |
| Aegislash (Shield)   | 1v2     | 550    | 348    |
| Annihilape           | 1v2     | 528    | 467    |
| Corsola (Galarian)   | 1v1     | 539    | 435    |
| Corviknight (Shadow) | 1v1     | 594    | 400    |
| Cramorant            | 0v0     | 525    | 500    |
| Dunsparce            | 0v2     | 521    | 250    |
| Empoleon (Shadow)    | 1v1     | 528    | 168    |
| Furret               | 1v2     | 510    | 268    |
| Hippowdon            | 1v1     | 543    | 478    |
| Hippowdon            | 1v2     | 528    | 292    |
| Jumpluff             | 1v0     | 594    | 457    |
| Marowak              | 1v1     | 554    | 420    |
| Ninetales            | 0v0     | 561    | 226    |
| Ninetales            | 1v1     | 510    | 476    |
| Stunfisk (Galarian)  | 2v2     | 561    | 203    |
| Umbreon              | 0v0     | 539    | 346    |
| Vigoroth             | 1v2     | 554    | 286    |

The losses are bulk: several collapse (Empoleon (Shadow) 528 -> 168,
Stunfisk (Galarian) 561 -> 203, Ninetales 561 -> 226), i.e. matchups
rank 1 was winning narrowly on Defense. Cramorant 0v0 is an exact 500
(a tie, counted as not a win).

Two other spreads tie at 300 wins: 12/1/7 and 14/3/9 (their gained and
lost lists were not computed).

### Stunfisk (GL): the subtle one

- No band split; the gap is small (0.8 avg, 6 matchups), but the top
  of the cloud is a cluster of low-Defense spreads (3/5/15, 1/3/15)
  rather than the 0/12/15 SP rank 1. "Most won" is a 4-way tie.
- Weaker headline than Vigoroth. Possibly useful as the contrast case
  ("sometimes it is a few matchups, sometimes it is a whole band").

## Full ranking (2026-12-06, all 149 published dives)

Every dive of the published bake, primary moveset, sorted by avg gap
(best average minus SP rank 1's average). Same source and the same
"leads, not verified" status as the table above. "fit" is the
Spearman rank correlation between SP order and average score over all
spreads (1.0 = SP order is the score order). "top-100 misses" is how
many of the 100 best-averaging spreads sit outside SP's top 100. UL
rows are out of 684 (76 opponents x 9).

82 of the 149 dives show an avg gap of +0.1 or more; 57 of +1.0 or
more. Dives at or above +2.5 avg, or with a wins gap of
10 or more:

| Dive                   | avg gap | wins gap | fit  | top-100 misses | SP rank 1 | best avg (SP rank) | most won (SP rank) |
| ---------------------- | ------- | -------- | ---- | -------------- | --------- | ------------------ | ------------------ |
| Minior (UL)            | +10.1   | +14      | 0.92 | 80             | 7/15/14   | 15/14/15 (163)     | 14/9/15 (186)      |
| Charjabug (GL)         | +6.8    | +7       | 0.85 | 83             | 0/13/15   | 1/0/13 (362)       | 0/15/11 (16)       |
| Shadow Malamar (GL)    | +6.3    | +14      | 0.27 | 100            | 0/15/9    | 6/1/12 (692)       | 5/0/15 (550)       |
| Sableye (GL)           | +6.1    | +8       | 0.82 | 75             | 0/15/15   | 3/9/15 (64)        | 3/9/13 (85)        |
| Feraligatr (GL)        | +6.1    | +11      | 0.90 | 52             | 0/11/13   | 1/15/7 (19)        | 1/15/7 (19)        |
| Melmetal (UL)          | +5.4    | +7       | 0.81 | 75             | 0/13/15   | 0/6/15 (39)        | 0/6/14 (40)        |
| Shadow Empoleon (UL)   | +5.4    | +8       | 0.91 | 96             | 1/15/14   | 1/2/15 (198)       | 1/2/15 (198)       |
| Shadow Weezing-G (UL)  | +5.2    | +10      | 0.95 | 50             | 8/15/15   | 12/14/13 (19)      | 12/9/15 (47)       |
| Mimikyu (GL)           | +5.1    | +6       | 0.80 | 35             | 1/14/15   | 1/6/15 (30)        | 1/10/12 (22)       |
| Electrode-H (GL)       | +4.9    | +11      | 0.93 | 82             | 1/14/14   | 2/4/15 (48)        | 2/4/15 (48)        |
| Shadow Golisopod (UL)  | +4.9    | +8       | 0.90 | 62             | 1/14/15   | 0/9/11 (15)        | 4/8/2 (758)        |
| Snorlax (UL)           | +4.8    | +10      | 0.94 | 80             | 0/12/15   | 1/4/15 (146)       | 0/4/13 (77)        |
| Shadow Charjabug (GL)  | +4.6    | +5       | 0.12 | 67             | 0/13/15   | 0/4/15 (46)        | 13/0/1 (3944)      |
| Dusknoir (UL)          | +4.5    | +8       | 0.96 | 60             | 0/15/15   | 5/2/15 (147)       | 5/2/15 (147)       |
| Ampharos (UL)          | +4.5    | +7       | 0.89 | 82             | 0/13/15   | 0/0/15 (393)       | 0/5/15 (89)        |
| Shadow Annihilape (GL) | +4.3    | +12      | 0.82 | 67             | 2/15/15   | 1/6/15 (32)        | 1/14/4 (34)        |
| Aegislash Blade (GL)   | +4.3    | +12      | 0.84 | 52             | 5/15/15   | 2/8/14 (38)        | 0/0/15 (279)       |
| Aegislash Shield (GL)  | +4.3    | +3       | 0.83 | 46             | 0/12/14   | 0/15/15 (2)        | 0/15/15 (2)        |
| Weezing-G (UL)         | +3.9    | +15      | 0.92 | 58             | 8/15/15   | 12/9/15 (47)       | 11/10/14 (62)      |
| Shadow Marowak (GL)    | +3.6    | +2       | 0.96 | 84             | 0/14/14   | 3/12/14 (52)       | 1/3/6 (453)        |
| Shadow Greninja (UL)   | +3.6    | +8       | 0.95 | 80             | 0/13/14   | 0/7/14 (99)        | 0/5/14 (94)        |
| Shadow Sableye (GL)    | +3.4    | +6       | 0.74 | 62             | 0/15/15   | 2/11/13 (31)       | 2/11/13 (31)       |
| Mega Malamar (GL)      | +3.4    | +7       | 0.70 | 90             | 0/15/12   | 5/5/12 (147)       | 1/2/11 (89)        |
| Florges (UL)           | +3.4    | +8       | 0.94 | 53             | 0/14/15   | 2/2/14 (88)        | 4/13/15 (29)       |
| Shadow Cradily (GL)    | +3.2    | +5       | 0.98 | 33             | 0/15/15   | 1/7/14 (17)        | 0/4/12 (34)        |
| Annihilape (GL)        | +3.1    | +11      | 0.83 | 58             | 2/15/15   | 1/14/4 (34)        | 5/0/14 (345)       |
| Shadow Typhlosion (UL) | +3.0    | +10      | 0.76 | 97             | 0/13/15   | 2/4/15 (196)       | 10/3/14 (1823)     |
| Thievul (GL)           | +2.9    | +6       | 0.89 | 27             | 0/15/11   | 0/12/14 (2)        | 12/3/13 (1548)     |
| Walrein (UL)           | +2.9    | +12      | 0.91 | 91             | 0/15/15   | 2/9/14 (82)        | 1/10/9 (127)       |
| Shadow Ampharos (UL)   | +2.9    | +10      | 0.96 | 55             | 0/13/15   | 0/10/15 (10)       | 1/15/4 (103)       |
| Mega Greninja (UL)     | +2.8    | +7       | 0.94 | 17             | 0/11/15   | 2/15/9 (12)        | 2/15/9 (12)        |
| Greninja (UL)          | +2.8    | +6       | 0.94 | 66             | 0/13/14   | 0/14/6 (53)        | 2/11/13 (69)       |
| Shadow Vigoroth (GL)   | +2.5    | +15      | 0.52 | 95             | 1/15/15   | 14/15/12 (1354)    | 14/13/15 (1243)    |
| Annihilape (UL)        | +2.4    | +11      | 0.84 | 83             | 0/15/15   | 5/10/12 (115)      | 6/6/15 (298)       |

Reading it:

- New leads not in "Candidates" above: Shadow Malamar (GL) is the
  strongest whole-cloud case (fit 0.27, none of the 100 best averages
  in SP's top 100, +14 wins); Shadow Charjabug (GL) has the lowest fit
  of any dive (0.12) and a most-won spread at SP rank 3944; Feraligatr
  (GL) and Electrode-H (GL) are clean "rank ~20 to ~50 beats rank 1 by
  11 matchups" cases; Weezing-G (UL) ties Shadow Vigoroth for the
  largest wins gap of any dive (+15).
- Caveats before using a row: Minior (UL) is unverified in-game and its
  pages carry open items (TODO "Minior -- open items"); both Aegislash
  forms sit on documented PvPoke divergences; the dashboard also flags
  dives where a non-primary moveset gaps more (e.g. Shadow Golisopod
  UL, Shadow Weezing-G UL, Shadow Empoleon UL), not listed here.
- Shadow Vigoroth's avg gap is modest (+2.5); what makes it the
  headline is the best spread's SP rank (1243+) and the two-band chart.

## Matchup sweep (2026-12-06): what a non-rank-1 build actually wins

Michael's brief: a meta-relevant species where the SP rank 1 build
loses several meta-relevant matchups that another build wins. Swept
all 149 dives (every moveset; results below are primary movesets) from
the replay files. Scripts and output are local scratch, not committed:
`userdata/analysis/reddit_post_b/` (`sweep.py`, `sweep2.json`).

Definitions. A win is a score above 500, baiting on. "Robust" means
the cell goes the same way against BOTH opponent-IV settings the dive
stores (PvPoke-default IVs and rank-1 IVs): a robust gain is a cell
the build wins in both where SP rank 1 loses in both. "Core" is an
opponent in the first 20 of the pool (pool order is PvPoke rank order).

Findings (leads, not verified against the pages; no mechanism named):

- There is no free lunch. No dive has a build that loses nothing SP
  rank 1 wins and robustly gains more than one matchup. Most flips
  seen with one opponent-IV setting vanish with the other (e.g.
  Mimikyu GL 2/14/13: +6 core with PvPoke-default IVs, 0 of them
  survive rank-1 IVs).
- Many robust gains are mirrors, where SP rank 1 ties itself (score
  500) and more Attack wins.
- The cases that survive are trades. Scores are SP rank 1 > build,
  PvPoke-default opponent IVs:
  - Shadow Vigoroth (GL, PvPoke rank 18), 8/6/3 (SP rank 1685) vs
    1/15/15: beats Clefable (pool rank 3) in 1v1, 1v2 and 2v2
    (404>603, 278>603, 408>778), Florges 2v2 (463>725), Jellicent
    1v1 and 2v2, Shadow Sableye 0v0, 1v1 and 2v2, plus both Vigoroth
    mirrors. 26 robust gains against 11 robust losses (Stunfisk-G
    1v1, Marowak 1v1, Shadow Marowak 0v0, Guzzlord 2v2, ...).
  - Shadow Feraligatr (UL, rank 8), 9/14/3 (SP rank 1274) vs 1/15/14:
    beats Empoleon in 0v0, 1v1, 2v2 and Shadow Empoleon in 0v0, 1v1,
    1v2, Cramorant 0v0 and 1v1, and the mirrors; but 22 robust
    losses (Corviknight 0v1, Melmetal 0v0, Zygarde 1v2, ...). A
    real fork, not an upgrade.
  - Shadow Empoleon (UL, rank 15), 3/10/12 (SP rank 98) vs 1/15/14:
    wins the Empoleon and Shadow Empoleon mirrors in even shields and
    Lapras 2v2; 8 robust gains against 2 robust losses (Shadow
    Steelix 0v0, Shadow Weezing-G 1v2). The closest to an upgrade.
  - Weezing-G (UL, rank 55), 13/8/14 (SP rank 137) vs 8/15/15:
    Tinkaton 2v2 (497>844), Empoleon 1v1 and 2v1, Mimikyu 0v0,
    Florges 0v0, Skeledirge 0v0; 12 robust gains against 6 robust
    losses, none core.
  - Annihilape (UL, rank 56), 12/15/8 (SP rank 655) vs 0/15/15:
    Feraligatr 0v0, 2v1, 2v2, Shadow Feraligatr 2v2, Empoleon 1v2;
    20 robust gains against 11 robust losses.
- Caveats: each build above is the best of 4096 by this score, so it
  is selected on the data it is judged on; "robust losses" omit cells
  lost under only one opponent-IV setting (15 to 32 per build above).

## To do before drafting

- Pick the dives for the post from "Full ranking" above (Michael).
- For each chosen dive: pin species, moveset, IVs and the opponent-IV
  setting; name the breakpoint or bulkpoint that explains the gap.
- Look up the current image and link limits for the target subreddit.
- Decide the combined-image layout (how many panels, which chart per
  dive: avg score or matchups won).
- Post A's archive is `docs/reddit/post_a/` (for format and tone).
- Publishing pages to pogodives needs Michael's explicit go; the post
  links to pages that must be live first.
