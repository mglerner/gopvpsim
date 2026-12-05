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

Numbers below were read off the terminal bake dashboard
(`scripts/bake_dashboard.py`) while the bake was still running. They
are leads, NOT verified figures: re-read every number from the
published dive page before it goes in a post.

Columns: "avg" is the mean battle score over 68 opponents x 9 shield
scenarios (PvPoke-default opponent IVs, baiting on, level cap 50);
"won" is matchups won out of 612 (68 x 9).

| Dive                   | Moveset                             | Spread         | IVs      | SP rank | avg   | won |
| ---------------------- | ----------------------------------- | -------------- | -------- | ------- | ----- | --- |
| Shadow Vigoroth (GL)   | Scratch / Brick Break, Rock Slide   | SP rank 1      | 1/15/15  | 1       | 506.3 | 284 |
| Shadow Vigoroth (GL)   | Scratch / Brick Break, Rock Slide   | best, most won | 14/13/15 | 1243    | 509.1 | 299 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | SP rank 1      | 0/12/15  | 1       | 491.2 | 293 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | best avg       | 3/5/15   | 116     | 492.2 | 299 |
| Stunfisk (GL)          | Thunder Shock / Discharge, Mud Bomb | most won       | 1/3/15   | 127     | 490.9 | 299 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | SP rank 1      | 2/15/15  | 1       | 516.6 | 310 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | best avg       | 1/6/14   | 33      | 520.9 | 319 |
| Shadow Annihilape (GL) | Low Kick / Ice Punch, Rage Fist     | most won       | 1/14/4   | 34      | 520.8 | 323 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | SP rank 1      | 0/15/9   | 1       | 480.9 | 293 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | best avg       | 7/4/14   | 548     | 481.0 | 295 |
| Malamar (GL)           | Psywave / Foul Play, Superpower     | most won       | 10/1/3   | 2392    | 476.1 | 300 |

### Shadow Vigoroth (GL): the strong one

- The scatter (avg score vs SP rank) splits into two clean bands about
  5 points apart across the whole rank range. The best spread is in the
  upper band at SP rank 1243; SP rank 1 is in the lower band.
- 15 more matchups won than SP rank 1 (299 vs 284).
- The terminal chart was checked by eye against the dive page's two
  headline charts on 2026-12-05: same bands, same top point, same
  284 / 299.
- Unverified reading: the band split looks like an Attack breakpoint
  that the bulky high-SP spreads miss. The page's legend names Attack
  builds against Araquanid and Empoleon, and tags the rank-1 end
  "Empoleon (Shadow) Bulk". Still owed: which opponent and move cause
  the split, and whether it holds with rank-1 opponent IVs.

### Shadow Annihilape (GL): definitely in (Michael, 2026-12-05)

- Two bands again, about 4 to 5 points apart, but here they converge
  toward SP rank 1, and rank 1 itself (2/15/15) sits in the LOWER band.
- The best spreads are only ranks 33 and 34, so this is not "ignore
  stat product": it is "the very top of the list is on the wrong side
  of a threshold". 13 more matchups won than rank 1 (323 vs 310), 4.3
  avg.
- The two winners trade Defense and HP in opposite directions (1/6/14
  and 1/14/4), each tied with one other spread. Both have Attack IV 1
  where rank 1 has 2... so whatever separates the bands is NOT simply
  "more Attack". Unverified; work out what it is (a bulkpoint? a level
  difference: both are level 17.5 vs rank 1's 17?) before writing it up.
- Moveset shown is 1 of 6 for this dive.

### Malamar (GL): worth a look (Michael, 2026-12-05)

- A different shape again: the cloud is wide and nearly flat. SP rank 1
  (0/15/9) and a rank-548 spread (7/4/14) have the same average score
  (480.9 vs 481.0), so here SP rank 1 is fine on average.
- The interesting point is "most won": 10/1/3 at SP rank 2392 wins 300
  matchups against rank 1's 293 while averaging 4.8 points LOWER (476.1).
  It wins more fights but wins them narrowly / loses the rest harder
  (unverified reading). Tied with 2 other spreads.
- Possible angle for the post: "best average" and "most wins" are
  different questions, and they can point at opposite ends of the IV
  list. That is a second theme, separate from the band-split cases;
  decide whether one post can carry both.
- Moveset shown is 1 of 5 for this dive.

#### Malamar: what 10/1/3 gains and loses against SP rank 1 (0/15/9)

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

- No band split; the gap is small (1.0 avg, 6 matchups), but the top
  of the cloud is a cluster of low-Defense spreads (3/5/15, 1/3/15)
  rather than the 0/12/15 SP rank 1. "Most won" is a 4-way tie.
- Weaker headline than Vigoroth. Possibly useful as the contrast case
  ("sometimes it is a few matchups, sometimes it is a whole band").

## To do before drafting

- Wait for the bake to finish, then sort every dive by the dashboard's
  stat-product-gap column to find all candidates, not just the ones
  seen while scrolling.
- For each chosen dive: pin species, moveset, IVs and the opponent-IV
  setting; name the breakpoint or bulkpoint that explains the gap.
- Look up the current image and link limits for the target subreddit.
- Decide the combined-image layout (how many panels, which chart per
  dive: avg score or matchups won).
- Post A's archive is `docs/reddit/post_a/` (for format and tone).
- Publishing pages to pogodives needs Michael's explicit go; the post
  links to pages that must be live first.
