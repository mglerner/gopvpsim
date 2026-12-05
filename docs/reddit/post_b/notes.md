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

| Dive                 | Moveset                             | Spread         | IVs      | SP rank | avg   | won |
| -------------------- | ----------------------------------- | -------------- | -------- | ------- | ----- | --- |
| Shadow Vigoroth (GL) | Scratch / Brick Break, Rock Slide   | SP rank 1      | 1/15/15  | 1       | 506.3 | 284 |
| Shadow Vigoroth (GL) | Scratch / Brick Break, Rock Slide   | best, most won | 14/13/15 | 1243    | 509.1 | 299 |
| Stunfisk (GL)        | Thunder Shock / Discharge, Mud Bomb | SP rank 1      | 0/12/15  | 1       | 491.2 | 293 |
| Stunfisk (GL)        | Thunder Shock / Discharge, Mud Bomb | best avg       | 3/5/15   | 116     | 492.2 | 299 |
| Stunfisk (GL)        | Thunder Shock / Discharge, Mud Bomb | most won       | 1/3/15   | 127     | 490.9 | 299 |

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
