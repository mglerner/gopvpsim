#!/usr/bin/env python
"""The dive page's "Which one to build?" section.

A page-facing renderer for the build brief (``scripts/deep_dive_brief.py``).
The brief module owns every number and every sentence; this module lays its
already-rendered fragments out as one collapsed ``<details>`` that sits
directly above the scatter controls, adds the section's own plot payload, and
marks first uses of six terms against ``scripts/glossary.py``.

Vocabulary (docs style rule, per document):

- Arm: one moveset of the blob, the brief's own word for it. Reader-facing
  text says "moveset"; the brief's G-voice gate bars "arm" from prose.
- Line / floor: the brief's printed stat threshold for this moveset. "Floor"
  is the internal name (``facts['floor']``); the page says "line".
- Rung: a clean cut ABOVE the line, each owning its own named matchup(s).
- Clearer: an IV spread at or above the line. Page text says "at or above
  the line" -- ``gate_voice`` bars the noun from the headline, and the same
  wording is used here for consistency.
- Payload: the small inline JSON the section's Plotly panel reads. It carries
  thresholds, marked spreads and one packed membership mask per threshold;
  every per-IV array it draws with (stats, stat-product rank, scores,
  cluster labels) is already on the page in ``DATA`` / ``SCORES`` / the
  clusters section's own payload.

NOTHING here simulates and nothing here recomputes a printed number: the
strip, the headline paragraphs, the sixteen evidence fields and the guards
block are the brief's own HTML.
"""
from __future__ import annotations

import html as _html
import json
import math
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import deep_dive_analysis as analysis  # noqa: E402
import deep_dive_brief as brief  # noqa: E402
import deep_dive_builds as builds  # noqa: E402
import deep_dive_logging  # noqa: E402
import glossary  # noqa: E402

SECTION_ID = 'dd-which-build'
SECTION_TITLE = 'Which one to build?'
# Top-N clearers the expander lists before the "show all" control. Matches the
# flavor guide's Member-IVs pattern (a short default list plus a toggle); the
# rest are built in the browser from DATA, so a 2220-spread line costs the
# page no extra bytes.
CLEARER_TOP_N = 25

# One colour per selected build, in selection order (primary, fork, bulk).
# Light-theme values, carried in the payload for the same reason
# WB_FALLBACK exists in the engine: a trace with no colour is a legend key
# pointing at invisible points. The CSS custom properties below are what
# normally drives them, so the panel still re-themes with the picker.
BUILD_COLORS = ('#7a4fc0', '#c0682a', '#16706a')

# Every view the section plot can show, with the selector label. The caption
# is per-page (it is a sentence of the brief's own headline), so it travels in
# the payload rather than here.
VIEWS_FLOOR = (('line', 'the line'), ('rungs', 'the rungs'),
               ('trade', 'the trade'), ('clusters', 'clusters'))
VIEWS_NO_FLOOR = (('clusters', 'clusters'), ('rank1', 'rank-1'))
# v4: the builds view leads on any page that HAS builds, and the four (or
# two) views above stay exactly as they were behind it. The line view is
# still the single-stat floor; the builds are the section's new primary
# object, not a replacement for the line.
VIEW_BUILDS = ('builds', 'the builds')
# v5: the same builds on the Def / HP plane, where a box IS a box
# (2026-09-16 review item 8). Second in the list, directly behind the builds
# view it re-draws.
VIEW_STATS = ('stats', 'stats')
# Round 9 item 4: the third tab of the one tabbed figure -- the MERGED
# nine-mini grid. The section's own grid and the Matchup clusters section's
# grid drew the same nine shield scenarios on the same x axis, one directly
# above the other; this is the one grid, with a Y toggle and a colour toggle
# where the two differed.
VIEW_ALLSCEN = ('allscen', 'per shield scenario')

# Terms marked on FIRST use in the section, longest-first so "stat-product
# rank-1" is claimed before "stat product" can match inside it. Each entry is
# (glossary term, regex over page text); the matched text is what gets
# wrapped, so a plural stays plural.
_TERM_PATTERNS = (
    # "SP1" is the same term under its short form: the section defines it
    # once ("stat-product rank-1 (SP1)") and then writes SP1 everywhere, so
    # whichever spelling a reader meets first gets the tooltip.
    ('stat-product rank-1', r'stat-product rank-1 \(SP1\)|stat-product rank-1'
                            r'|SP1'),
    ('decision matchup', r'decision matchups?'),
    # Round 10: the qualifier every Guarantees cell carries, and the
    # one that keeps "guarantees" honest -- printed since round 9 and
    # defined nowhere on the page (2026-09-19 round-10 review).
    ('opponent-iv mode', r'opponent-IV modes?'),
    ('build criteria', r'Build criteria'),
    ('outside rate', r'outside rates?'),
    ('guaranteed', r'guarantees?(?:d)?'),
    ('material', r'material'),
    ('build', r'builds?'),
    ('fork', r'forks?'),
    # Round 9 item 7: each of these is printed on the page and, before this,
    # defined nowhere on it. Longest-first inside the tuple for the same
    # reason "stat-product rank-1" precedes "stat product".
    ('upset plot', r'[Ss]et panel'),
    ('bulk box', r'bulk box(?:es)?'),
    ('staircase', r'staircases?'),
    ('family', r'famil(?:y|ies)'),
    ('wide', r'wide'),
    ('rung', r'rungs?'),
    # 'CMP' is the same term under its short form, marked the way SP1
    # is: the mirror block writes the words once and the initialism
    # after it, and whichever a reader meets first gets the tooltip.
    ('charge-move priority', r'charge-move[- ]priority|\bCMP\b'),
    ('mirror cohort', r'mirror cohorts?'),
    ('contested matchups', r'contested matchups?'),
    ('one-sided gate', r'one-sided gates?'),
    ('stat product', r'stat product(?!s)'),
    ('bulkpoint', r'bulkpoints?'),
)

# A legend label drops a moveset-variant parenthetical -- "Thievul (Sucker
# Punch / Night Slash+Icy Wind)" is four words of opponent moveset inside a
# key that has to fit beside five others. A FORM parenthetical ("(Shadow)")
# is part of the opponent's name and stays; the two are told apart by the
# move-list punctuation, which a form never carries. The full name is in the
# hover.
_VARIANT_PAREN = re.compile(r'\s*\(([^()]*[/+][^()]*)\)\s*$')

_TAG_SPLIT = re.compile(r'(<[^>]*>)')
_SENTENCE_END = re.compile(r'(?<=[.!?])(?=\s|$)')


def _esc(s):
    return _html.escape(str(s), quote=True)


def display_moveset(label):
    """A moveset the way the rest of the page spells it.

    The blob's label is the gamemaster's ids ("SHADOW_CLAW / DRAIN_PUNCH,
    FOUL_PLAY"); the page header, the Moveset dropdown and every other
    reader-facing surface print "Shadow Claw / Drain Punch, Foul Play". The
    section's own sentences sit two inches under that header, so they use the
    page's spelling. ``deep_dive_analysis.pretty_moveset`` is the one rule for
    the conversion (it goes through the gamemaster's own ``name``, so
    SUPER_POWER reads "Superpower" here exactly as it does up there).

    The brief's fields and its guards block keep the identifiers: those are
    the audit, and the id is what a re-run is keyed on.
    """
    return analysis.pretty_moveset(label)


def relabel(text, all_facts):
    """Re-spell every raw moveset id in one of the brief's sentences.

    The brief writes "Same line as SHADOW_CLAW / DRAIN_PUNCH, FOUL_PLAY" into
    the headline of every moveset after the first. That is a reader-facing
    sentence on a page that spells the same moveset four different places in
    title case, so the label -- and only the label, by exact match against the
    page's own list -- is swapped for the display spelling. No other word of
    the brief's prose is touched.
    """
    for f in all_facts or []:
        raw = f['header']['arm_label']
        pretty = display_moveset(raw)
        if pretty != raw:
            text = text.replace(raw, pretty)
    return text


# The brief writes the object out in full ("The stat-product rank-1
# spread, 0/15/15, misses it by 6.35 attack"); the section defines it once
# and then writes SP1. Applied to the brief's headline sentences where the
# section embeds them, so the v3 half of the section and the v4 half spell
# one object one way (2026-09-17 round 6 review). Longest form first.
_SP1_SUBS = ((re.compile(r'The stat-product rank-1 spread'), 'SP1'),
             (re.compile(r'the stat-product rank-1 spread'), 'SP1'),
             (re.compile(r'stat-product rank-1'), 'SP1'),
             (re.compile(r'\brank-1\b'), 'SP1'))


def sp1_prose(text):
    """One of the brief's sentences, with its rank-1 spellings shortened."""
    for pat, short in _SP1_SUBS:
        text = pat.sub(short, text)
    return text


def short_movesets(all_facts):
    """One distinguishing name per moveset, or the full labels.

    Four movesets that share a fast move and a charged move differ in exactly
    one slot, and the lead reads as four near-identical strings unless it
    names that slot: "Drain Punch", "Power Gem", "Shadow Sneak", "Dazzling
    Gleam". Falls back to the full display label whenever the short names
    would not be unique (or there is nothing shared to drop), so the lead can
    never name two movesets the same way.
    """
    full = [display_moveset(f['header']['arm_label']) for f in all_facts]
    if len(all_facts) < 2:
        return full
    parsed = [analysis.parse_moveset_label(f['header']['arm_label'])
              for f in all_facts]
    if any(not charged for _fast, charged in parsed):
        return full
    common = set(parsed[0][1])
    for _fast, charged in parsed[1:]:
        common &= set(charged)
    short = []
    for _fast, charged in parsed:
        rest = [c for c in charged if c not in common]
        short.append(', '.join(analysis.pretty_name(c) for c in rest))
    if len(set(short)) != len(short) or any(not x for x in short):
        return full
    return short


def plain_value(fl):
    """The line's value at two places, with no precision parenthetical.

    :func:`printed_value` speaks the line the way the headline does, which on
    a page where stage 7 had to escalate is "123.42 (123.419)". That is the
    right string inside a paragraph that explains it, and the wrong one in a
    collapsed one-liner or under a plot, where it reads as a typo. The
    three-place selector still prints in the headline and in field 2.
    """
    if fl['axis'] == 'hp':
        return brief._n(fl['printed'])
    return brief.fmt(fl['printed'], 2)


def stat_words(fl):
    """'148.10 attack' / '125 HP' -- two places, no parenthetical."""
    return f"{plain_value(fl)} {brief.AXIS_WORD[fl['axis']]}"


# ---------------------------------------------------------------------------
# Glossary marking
# ---------------------------------------------------------------------------

class TermMarker:
    """Marks the FIRST use of each glossary term across a run of fragments.

    Substitution happens only in the text between tags, so a term appearing
    inside an attribute (a ``title=``, a table cell's ``data-`` value) is
    never rewritten into broken markup. State is per-instance: one marker per
    rendered section, fed the fragments in document order.
    """

    def __init__(self):
        # term -> (fragment number, offset of the first use in it). A set
        # would do for "have I marked this", but the terms list at the foot
        # of the section prints them in READING order, and the loop below
        # walks terms longest-first rather than left-to-right -- so within
        # one fragment the marking order is not the reading order.
        self.used = {}
        self._frag = 0

    def ordered(self):
        """The marked terms, in the order a reader meets them."""
        return sorted(self.used, key=lambda t: self.used[t])

    @staticmethod
    def _first_offset(original, pattern):
        """Where a term first occurs in the UNMARKED fragment, or None.

        Measured on the original text, never on the partially-marked one.
        The loop below claims terms in _TERM_PATTERNS order rather than in
        reading order, so a term claimed LATER can sit EARLIER in the text --
        and an offset read off the working copy would then carry the length
        of every tooltip inserted before it. On the v4 section that put
        "guaranteed" after "decision matchup" in the Terms list although a
        reader meets it first (the two are one sentence apart in the builds
        lead).
        """
        off = 0
        for piece in _TAG_SPLIT.split(original):
            if not piece.startswith('<') and piece.strip():
                m = re.search(pattern, piece, re.IGNORECASE)
                if m:
                    return off + m.start()
            off += len(piece)
        return None

    def mark(self, fragment):
        # One term per outer pass, re-splitting the fragment each time. The
        # markup a substitution inserts carries the DEFINITION in a title=
        # attribute, and re-splitting puts that text inside a tag piece where
        # the next term cannot match it. (No definition in the registry
        # contains another registered term today -- test_no_definition_
        # contains_another_term keeps it that way -- but a marker that only
        # works while that holds is a trap for whoever adds the seventh term.)
        original = fragment
        for term, pattern in _TERM_PATTERNS:
            if term in self.used:
                continue
            pieces = _TAG_SPLIT.split(fragment)
            # Depth inside an <abbr class="wb-term"> this marker already
            # inserted. Text there is a term that has been CLAIMED, and a
            # later shorter term matching inside it nests one tooltip in
            # another -- on the v4 page "Build criteria" was marked, then
            # "build" re-matched the word inside it, and the inner title (the
            # WRONG definition) is the one a hover shows. Splitting on tags
            # is not enough: the substitution puts the claimed text in its
            # own text piece.
            depth = 0
            for k, piece in enumerate(pieces):
                if piece.startswith('<'):
                    if piece.startswith('<abbr') and 'wb-term' in piece:
                        depth += 1
                    elif piece.startswith('</abbr') and depth:
                        depth -= 1
                    continue
                if depth or not piece.strip():
                    continue
                m = re.search(pattern, piece, re.IGNORECASE)
                if not m:
                    continue
                pieces[k] = (piece[:m.start()]
                             + glossary.abbr_html(term, text=m.group(0))
                             + piece[m.end():])
                # Offset in the WHOLE fragment as it arrived, not in this
                # piece and not in the working copy: see _first_offset.
                self.used[term] = (self._frag,
                                   self._first_offset(original, pattern))
                fragment = ''.join(pieces)
                break
        self._frag += 1
        return fragment


# ---------------------------------------------------------------------------
# Sentence surgery on the brief's headline
# ---------------------------------------------------------------------------

def sentences(paragraph):
    """Split a headline paragraph into sentences.

    Splits only at a terminator FOLLOWED BY whitespace, so "148.10" and
    "L45.5" stay whole; every printed stat value in the brief is written
    without a space after its decimal point.
    """
    return [s.strip() for s in _SENTENCE_END.split(paragraph) if s.strip()]


def example_spreads(facts):
    """The brief's example spreads, deduplicated, in the brief's order."""
    out, seen = [], set()
    for ex in facts.get('examples') or []:
        key = tuple(ex['ivs'])
        if key in seen:
            continue
        seen.add(key)
        out.append(ex)
    return out


def _spread_str(ivs, level):
    return f"{ivs[0]}/{ivs[1]}/{ivs[2]} at L{float(level):g}"


# The brief's opening sentence is a DIRECTIVE -- "Most Sableye (Shadow)
# running X in Great League should have at least 148.10 attack" -- which
# Michael's 2026-09-16 review called a strategy read the page has not earned:
# it tells a reader what to do, when what this section knows is what each
# region wins. The section rewrites the clause in place (the rest of the
# sentence, and the whole rest of the paragraph, are untouched) and the
# BUILDS carry the reader-facing verdict, one paragraph each.
_DIRECTIVE_OPENING = re.compile(r'^Most\s+(.+?)\s+should have at least\s+',
                                re.IGNORECASE)


def descriptive_opening(first):
    """The headline's opening sentence, with the directive taken out.

    "Most X should have at least 148.10 attack." -> "X has a line at 148.10
    attack." Returns the sentence unchanged when it is not the directive
    template (a moveset sharing an earlier one's line opens "Same line as
    ...", and a page with no line has no such sentence at all), so this can
    never half-rewrite a sentence it did not recognise.
    """
    m = _DIRECTIVE_OPENING.match(first)
    if not m:
        return first
    return f"{m.group(1)} has a line at {first[m.end():]}"


def extended_first_sentence(facts):
    """The headline's opening sentence, with the spreads that reach the line.

    "... should have at least 148.10 attack" becomes "... at least 148.10
    attack, which 6/9/7 at L50, 7/2/14 at L49.5, 10/13/11 at L45.5 and 2217
    other spreads reach." The counts are the brief's (``n_above`` minus the
    spreads named); nothing is recomputed.

    Returns the sentence unchanged on a page with no line -- there is no set
    of spreads that reach anything to name -- and on a moveset that shares an
    earlier moveset's line, whose opening sentence ALREADY ends in "reached by
    2220 of the 4096 IV spreads (54.2%)". Extending that one printed the same
    count twice in one sentence, once as a total and once as a remainder.
    """
    first = descriptive_opening(sentences(facts['_headline'][0])[0])
    fl = facts['floor']
    if fl is None or 'reached by' in first:
        return first
    exs = example_spreads(facts)
    if not exs:
        return first
    named = [_spread_str(ex['ivs'], ex['level']) for ex in exs]
    rest = int(fl['n_above']) - len(exs)
    if rest > 0:
        named.append(f"{brief._n(rest)} other "
                     f"{brief._noun(rest, 'spread')}")
    body = first[:-1] if first.endswith('.') else first
    return f"{body}, which {brief._and_list(named)} reach."


# ---------------------------------------------------------------------------
# The lead: which movesets on this page carry a line
# ---------------------------------------------------------------------------

# An arm whose brief failed a guard: NOT the same as an arm with no line.
# "No line" is a computed answer; this is the absence of one, and the lead
# has to say so rather than fold it into the no-line group.
FAILED_LINE = object()


def failed_arm_facts(state, arm, detail):
    """The placeholder :func:`prepare` leaves where one arm failed a guard.

    Index-aligned on purpose: every cross-arm helper here indexes
    ``all_facts`` BY ARM (``_shared_clause`` reads ``facts['header']['arm']``
    straight into it), so compacting the list would hand one moveset's prose
    to another moveset's page.

    It carries the arm's LABEL -- the page's own moveset list already has it,
    and the lead has to be able to name the moveset it could not compute --
    and deliberately no ``floor`` key at all. A ``floor`` of None would read
    downstream as the computed answer "this moveset carries no line", which
    is a claim about numbers nobody has; a KeyError from a path that assumes
    otherwise is the outcome we want.
    """
    return {
        '_failed': detail,
        '_builds': None,
        'header': {'species': state['species'],
                   'shadow': bool(state.get('shadow')),
                   'league': state.get('league'), 'arm': arm,
                   'arm_label': state['moveset_data'][arm]['label'],
                   'n_arms': len(state['moveset_data'])},
    }


def _line_words(f):
    """This moveset's line as the lead speaks it, None, or FAILED_LINE."""
    if f.get('_failed'):
        return FAILED_LINE
    fl = f['floor']
    return None if fl is None else stat_words(fl)


def lead_sentences(all_facts, arm):
    """Two sentences: what the page's movesets share, then which one this is.

    Round 1 wrote this in the machinery's voice -- "All 4 movesets rendered
    here carry a build line. This file is SHADOW_CLAW / DRAIN_PUNCH,
    FOUL_PLAY at Atk >= 148.10." -- which is three pieces of internal
    vocabulary ("rendered here", "this file", "build line") before the reader
    reaches a number. It says "page", never "file"; "line", never "build
    line"; and it names the movesets the way the Moveset dropdown does.

    The second sentence exists because each split file carries only ITS
    moveset's section: a reader who landed on the Power Gem page from a
    search has no way to see that Drain Punch prints the same line unless
    this sentence says so.
    """
    n = len(all_facts)
    mine = _line_words(all_facts[arm])
    names = short_movesets(all_facts)
    if n == 1:
        return [f"The only moveset on this page is {names[0]}"
                + (", and it carries no line."
                   if mine is None else f", at least {mine}.")]

    values = [_line_words(f) for f in all_facts]
    # An arm whose brief failed a guard has no line EITHER WAY: it is counted
    # out of the totals and named, never folded into the no-line group.
    uncomputed = [names[i] for i, v in enumerate(values) if v is FAILED_LINE]
    known = [v for v in values if v is not FAILED_LINE]
    n_known = len(known)
    with_line = [v for v in known if v is not None]
    if uncomputed:
        if not with_line:
            tail = 'none of them carries a line'
        elif len(with_line) == n_known and len(set(with_line)) == 1:
            tail = f'they share one line: at least {with_line[0]}'
        elif len(with_line) == n_known:
            tail = 'they all carry a line, at different values'
        else:
            carries = 'carries' if len(with_line) == 1 else 'carry'
            tail = f'{len(with_line)} of them {carries} a line'
        first = (f"{n_known} of the {n} movesets on this page could be "
                 f"computed here, and {tail}.")
    elif not with_line:
        first = f"None of the {n} movesets on this page carries a line."
    elif len(with_line) == n and len(set(with_line)) == 1:
        first = (f"All {n} movesets on this page share one line: at least "
                 f"{with_line[0]}.")
    elif len(with_line) == n:
        first = f"All {n} movesets on this page carry a line, at different values."
    else:
        carries = 'carries' if len(with_line) == 1 else 'carry'
        first = (f"{len(with_line)} of the {n} movesets on this page "
                 f"{carries} a line.")

    second = (f"This page is {names[arm]}"
              + (", and it carries no line" if mine is None
                 else f", at least {mine}"))
    # Grouped by what they print, so a four-moveset page reads as one clause
    # and not as four. Semicolons between the groups: a moveset named by two
    # charged moves already carries a comma.
    same, other, none = [], [], []
    for i, f in enumerate(all_facts):
        if i == arm:
            continue
        val = values[i]
        if val is FAILED_LINE:
            continue                       # named in its own clause below
        if val is None:
            none.append(names[i])
        elif val == mine:
            same.append(names[i])
        else:
            other.append((names[i], val))
    bits = []
    if same:
        bits.append(f"{brief._and_list(same)} "
                    f"{'prints' if len(same) == 1 else 'print'} the same line")
    for name, val in other:
        bits.append(f"{name} is at least {val}")
    if none:
        bits.append(f"{brief._and_list(none)} "
                    f"{'carries' if len(none) == 1 else 'carry'} no line")
    if uncomputed:
        bits.append(f"{brief._and_list(uncomputed)} could not be computed")
    if bits:
        second += '; ' + '; '.join(bits)
    return [first, second + '.']


# ---------------------------------------------------------------------------
# The summary line (what a reader sees before opening the section)
# ---------------------------------------------------------------------------

def _shared_clause(facts, all_facts):
    """'(the same line as its other 3 movesets)' / '(Power Gem)' / ''.

    A split file's summary is the whole verdict for a reader who never opens
    the section, so on a multi-moveset dive it has to say WHICH moveset it is
    the verdict for -- or, when every moveset prints the same line, that the
    choice of moveset does not change it.
    """
    if not all_facts or len(all_facts) < 2:
        return ''
    arm = facts['header']['arm']
    values = [_line_words(f) for f in all_facts]
    if values[arm] is not None and len(set(values)) == 1:
        return f"(the same line as its other {len(all_facts) - 1} movesets)"
    return f"({short_movesets(all_facts)[arm]})"


def summary_sentence(facts, all_facts=None):
    """The one sentence in the collapsed ``<summary>``.

    It is a DIRECTIVE, built here from the facts, not the headline's opening
    sentence quoted:

    - On a moveset that shares an earlier moveset's line the brief opens
      "Same line as SHADOW_CLAW / DRAIN_PUNCH, FOUL_PLAY: ...", which makes
      the answer to "which one to build?" a reference to a moveset on a
      DIFFERENT file. Here every file says the value.
    - The brief keeps its directive whenever the line's net cost is inside
      the materiality band, so the summary could say "should have at least
      123.42 attack" on a page whose own second paragraph says rank-1 wins
      one MORE matchup. A reader who reads only the summary would be sent
      after a line the evidence prices. The clause is in the same sentence.
    - The value prints at two places; the proven three-place selector stays
      in the headline and field 2, where the sentence around it explains why
      there are two numbers.

    A page with no line cannot be directive: its two replacements say what a
    reader who only reads the summary should do.
    """
    fl = facts['floor']
    if fl is None:
        # n_tied: "wins more than any other spread" is a strict claim, and
        # ``sp1_wins_most`` asks the same fact dict how many spreads share
        # the top count. The advice call-out under the notable list asks the
        # same predicate, so the two cannot disagree.
        if sp1_wins_most(facts):
            # This sentence is its own surface -- the collapsed line of a
            # page with no line -- so the term is spelled out here at first
            # use rather than inheriting the builds lead's definition, which
            # a reader of the summary alone never reaches (round 6 review).
            return ("Your stat-product rank-1 (SP1): it already wins more "
                    "matchups than any other spread.")
        return "Any of them: no single stat threshold decides a matchup here."
    who = brief.focal_name(facts['header'])
    cost = facts.get('floor_cost') or {}
    if cost.get('material'):
        # The brief demoted its own directive here; the summary follows it
        # rather than re-promoting the line in the one line a reader reads.
        return (f"{who} has a line at {stat_words(fl)}, and clearing it "
                f"costs more than it buys.")
    out = f"Most {who} should have at least {stat_words(fl)}"
    clause = _shared_clause(facts, all_facts)
    if clause:
        out += ' ' + clause
    net = int(cost.get('net', 1) if cost else 1)
    if net <= 0:
        r1 = brief._ivs(facts['rank1']['ivs'])
        if net == 0:
            out += (f" -- though SP1 {r1} already wins as many matchups "
                    f"as anything above it")
        else:
            out += (f" -- though SP1 {r1} still wins {brief._n(-net)} "
                    f"more {brief._noun(-net, 'matchup')} overall")
    return out + '.'


# ---------------------------------------------------------------------------
# Plot payload
# ---------------------------------------------------------------------------

def mask_b64(flags):
    """Pack a per-spread boolean into base64, LSB-first inside each byte.

    Why the panel carries masks at all: ``DATA.ivAtk`` / ``ivDef`` on the
    page are ROUNDED TO 2 dp (``deep_dive.py``: ``iv_atk = [round(m[5], 2)
    ...]``), while the line is a full-precision value. Comparing the rounded
    array against it mis-sides the spreads inside the rounding window -- 19
    of 4096 on the Shadow Sableye grid, which would have shown as 19
    wrong-colored points under a sentence claiming the split is exact. The
    mask is computed here from the SAME full-precision plane the brief
    selected the line on, so the plot and the sentence cannot disagree.

    512 bytes per 4096-spread mask, ~684 base64 characters. That is the
    classification, not a second copy of the stats.

    The packing itself lives in ``deep_dive_builds.pack_mask`` -- the builds
    payload packs masks too, and the browser has exactly one unpacker
    (``_wbMask`` / ``_wbBit``), so there is one implementation per side.
    """
    return builds.pack_mask(flags)


def line_key(axis, T):
    """Pool key for one threshold. Two lines at the same value on the same
    axis are the same set of spreads, and nine shield scenarios share their
    values often enough to be worth saying once (the Shadow Sableye page's
    1v1 and 2v2 both turn over at 148.71)."""
    return f"{axis}:{float(T):.9f}"


def page_rounded(plane, axis):
    """The plane as the PAGE carries it.

    ``deep_dive.py`` embeds ``iv_atk = [round(m[5], 2) for m in meta]`` and
    the same for defense; HP is an integer and is embedded whole. This is
    that array, so a cut selected here selects the same spreads in the
    browser.
    """
    return plane if axis == 'hp' else np.round(plane, 2)


def rounded_cut(plane, axis, T):
    """One threshold, re-expressed against the page's own 2-dp stats.

    The panel has to split the grid at a full-precision value using an array
    that is rounded to two places. The section's own line does it with a
    packed 512-byte membership mask (:func:`mask_b64`), which is the right
    trade for a value the whole section is about -- but there is one of those
    per printed rung, and the Shield scenario control asks for up to a dozen
    MORE thresholds on one page.

    So a scenario line ships two things instead: the cut in the page's OWN
    rounded array -- ``min(rounded[at or above T])``, the smallest value a
    clearer displays -- and the indices where comparing against it disagrees
    with the full-precision plane. The second list is the exactness: it is
    computed here and applied in the browser, so the split the panel draws is
    the split the brief measured whether or not the rounding happens to be
    kind. On all three preview blobs it comes back EMPTY for every scenario
    line (the naive 19-spread hazard is comparing the rounded array against
    the raw threshold, not against the lowest rounded clearer), which is why
    this costs a float and an empty array per line rather than 684 base64
    characters.

    Returns ``(cut, wrong_indices)``.
    """
    exact = plane >= T
    rd = page_rounded(plane, axis)
    cut = float(rd[exact].min())
    wrong = np.nonzero((rd >= cut) != exact)[0]
    return cut, [int(x) for x in wrong]


def compute_masks(state, arm, facts, mode=None, level='l50'):
    """Membership masks for the line, each rung above it, the bulk pair, and
    every per-scenario line the Shield scenario control can draw.

    Recomputed from the blob's own stat planes rather than carried out of
    ``compute_brief`` (which drops every numpy array on the way to JSON).
    The counts are cross-checked against the brief's printed counts before
    anything is packed: a mismatch means the plot would draw a different set
    from the one the page describes, and there is no honest way to render
    that.

    The per-scenario lines do NOT get masks: they get a cut in the page's own
    rounded array plus the indices it gets wrong (:func:`rounded_cut`), which
    is a float and (so far always) an empty list per distinct value instead
    of 684 base64 characters. Pooled by (axis, value) all the same, since
    scenarios share their values. ``mode`` None is the analysis grid.
    """
    if mode is None:
        mode = brief.analysis_page_mode(state)
    _scores, meta = brief.arm_view(state, arm, mode, level=level)
    atk, dfn, hp = brief.stat_planes(meta)
    planes = {'atk': atk, 'def': dfn, 'hp': hp}
    lines = {}
    for entry in (facts.get('scenario_lines') or {}).values():
        for row in entry['lines']:
            key = line_key(row['axis'], row['T'])
            if key in lines:
                continue
            plane = planes[row['axis']]
            flags = plane >= row['T']
            got = int(flags.sum())
            if got != int(row['n_pass']):
                raise ValueError(
                    f"scenario line {row['printed']} covers {got} "
                    f"spreads, the brief counts {row['n_pass']}")
            cut, wrong = rounded_cut(plane, row['axis'], row['T'])
            # The reconstruction the browser will do, checked here against
            # the plane the brief measured on. It cannot fail by
            # construction; it is asserted anyway, because the whole point of
            # shipping the exceptions rather than a mask is that the two
            # sides agree, and a silent disagreement is 4096 points drawn in
            # the wrong colors under a sentence that says the split is exact.
            rebuilt = page_rounded(plane, row['axis']) >= cut
            rebuilt[wrong] = ~rebuilt[wrong]
            if not np.array_equal(rebuilt, flags):
                raise ValueError(
                    f"scenario line {row['printed']} does not reconstruct "
                    f"from the page's rounded stats")
            lines[key] = {'cut': cut, 'wrong': wrong}
    fl = facts['floor']
    if fl is None:
        return {'rungs': [], 'alt': None, 'lines': lines}
    plane = planes[fl['axis']]
    rungs = []
    for row, count in [(fl, fl['n_above'])] + [
            (r, r['n_pass']) for r in (facts.get('rungs_above') or [])]:
        flags = plane >= row['T']
        got = int(flags.sum())
        if got != int(count):
            raise ValueError(
                f"mask for {row['printed']} covers {got} spreads, the page "
                f"prints {count}")
        rungs.append(mask_b64(flags))
    alt = facts.get('alternative')
    alt_mask = None
    if alt is not None and not alt['too_wide']:
        # Read the rectangle off its OWN axes. ``def_cut`` / ``hp_cut`` are
        # back-compat aliases that deep_dive_brief attaches only when the
        # pair really is (Def, HP) -- deliberately, because an attack-paired
        # rectangle has no Def-and-HP reading. Reading them unconditionally
        # raised KeyError on every attack-paired arm, which the caller's
        # broad ``except`` turned into one log line and a page with no
        # section at all (2026-09-20 pre-dive grid, B1: 4 of 13 sampled GL
        # blobs and 3 of 17 UL). This reduces to the old expression when
        # ``axes == ('def', 'hp')``; the count cross-check below is the
        # guard against a wrong generalisation.
        a0, a1 = alt['axes']
        flags = (planes[a0] >= alt['cut_a']) & (planes[a1] >= alt['cut_b'])
        got = int(flags.sum())
        if got != int(alt['n']):
            raise ValueError(
                f"bulk-pair mask covers {got} spreads, the page prints "
                f"{alt['n']}")
        alt_mask = mask_b64(flags)
    return {'rungs': rungs, 'alt': alt_mask, 'lines': lines}


def printed_value(fl):
    """The line's value EXACTLY as the headline speaks it.

    Two decimal places, plus the proven selector in parentheses when stage 7
    had to escalate past two ("123.42 (123.419)"): at three places the 2-dp
    rendering selects a different set of spreads, which is why the brief
    prints both. The section reuses the same string so the value a reader
    clicks is the value the sentence around it just said.
    """
    if fl['axis'] == 'hp':
        return brief._n(fl['printed'])
    return brief.headline_value(fl['printed'], fl['dp'])


def _rung_label(printed, dp, names, n_cells, short=False):
    """'148.10 (0v1 Annihilape)' -- one rung of the ladder, for a legend key.

    Two places ALWAYS, including the floor: the ladder is six keys in one
    horizontal legend, and a floor printed at three places under a headline
    that says two reads as a different kind of number. The value labels a
    group whose membership comes from the packed mask, so it is a name, not a
    selector -- the selector prints at full precision in field 2.

    ``short`` drops the opponent's moveset-variant parenthetical, which the
    hover still carries in full.
    """
    head = brief.fmt(printed, 2)
    if not names:
        return head
    name = names[0]
    if short:
        name = _VARIANT_PAREN.sub('', name)
    more = n_cells - 1
    tail = f"{name}{f' +{more}' if more > 0 else ''}"
    return f"{head} ({tail})"


# The brief's example-selection rules are audit vocabulary ("cells",
# "clearers", "SP"), and the panel would otherwise print them as legend keys
# under a caption written for a reader. Same three spreads, same rules, said
# the way the rest of the section says them. An unmapped rule falls through
# unchanged rather than being dropped: a legend key with no label is worse
# than one in the brief's words.
_EXAMPLE_LABELS = {
    'highest stat product clearing the floor':
        'highest stat product above the line',
    'most cells won on the whole grid':
        'most contested matchups won on this grid',
    'highest stat product (the rank-1 spread)':
        'highest stat product (rank-1)',
}
_EXAMPLE_PREFIXES = (
    ('most cells won among clearers with SP >= ',
     'most contested matchups won above the line, stat product >= '),
    ('most cells won among the whole grid with SP >= ',
     'most contested matchups won on this grid, stat product >= '),
    ('bulkiest (max Def x HP) among clearers with SP >= ',
     'bulkiest above the line, stat product >= '),
    ('bulkiest (max Def x HP) among the whole grid with SP >= ',
     'bulkiest on this grid, stat product >= '),
)


def example_label(rule):
    """One example-spread selection rule, in the section's own words."""
    if rule in _EXAMPLE_LABELS:
        return _EXAMPLE_LABELS[rule]
    for raw, reader in _EXAMPLE_PREFIXES:
        if rule.startswith(raw):
            return reader + rule[len(raw):]
    return rule


# ---------------------------------------------------------------------------
# The rung ramp
# ---------------------------------------------------------------------------

# The two ends of the ramp per theme, light first. Every step between them is
# interpolated for the number of rungs the page actually prints: a fixed
# six-color ramp painted the 6th and 7th rung of a seven-rung page in the same
# color, on the one view whose entire encoding is color. The ends (not the
# steps) are what the contrast test pins; interpolation stays inside the
# segment they bound.
RUNG_ENDS = {'light': ('#9d61d1', '#301547'),
             'dark': ('#9859cf', '#e6d7f4')}


def _hex_to_rgb(value):
    v = value.lstrip('#')
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def rung_ramp(n, theme='light'):
    """``n`` distinct colors along this theme's rung ramp, floor first."""
    n = max(int(n), 0)
    if n == 0:
        return []
    a, b = (_hex_to_rgb(x) for x in RUNG_ENDS[theme])
    if n == 1:
        return [RUNG_ENDS[theme][0]]
    out = []
    for i in range(n):
        t = i / (n - 1)
        out.append('#' + ''.join(
            f"{round(a[c] + (b[c] - a[c]) * t):02x}" for c in range(3)))
    return out


def ramp_css(n, prefix='r'):
    """The ``--wb-<prefix>*`` custom properties for a ramp of ``n`` steps.

    TWO ramps ship, not one stretched over both: ``--wb-r*`` is the page's own
    rung ladder and ``--wb-s*`` is whatever the Shield scenario control draws.
    A scenario's ladder can be LONGER than the page's (six on Shadow Sableye
    1v1 against the page's own count), and sizing one shared ramp to the
    longer of the two would have re-colored every printed rung on the page --
    a visible change to the default state, to fix a case the default state
    never reaches. Sized separately, the overflow rungs stop sharing a color
    and the "all" view is untouched.
    """
    if n <= 0:
        return ''
    def block(theme, sel):
        vals = '; '.join(f"--wb-{prefix}{k}: {c}"
                         for k, c in enumerate(rung_ramp(n, theme)))
        return f"{sel} {{ {vals}; }}\n"
    return (block('light', f"#{SECTION_ID}")
            + block('dark', f'[data-theme="gruvbox-dark"] #{SECTION_ID},\n'
                            f'[data-theme="pokemon-dark"] #{SECTION_ID}'))


def _corroboration_sentence(fields):
    """The brief's own cluster-corroboration sentence, or None.

    It lives in the "How sure" field and nowhere else; the clusters view's
    caption quotes it rather than authoring a second sentence about the same
    partition.
    """
    for field in fields:
        if field['title'] != 'How sure':
            continue
        for line in field['lines']:
            if line.startswith('Independent check:'):
                return line
    return None


# The clusters view's caption when the brief found no corroboration to
# quote -- a live path: cluster_corroboration is None whenever the clustering
# does not clear the floor. Section-authored, so prepare() puts it through the
# brief's word gates with the rest of this module's prose ("partition", the
# word the first draft used, is barred from reader-facing text by G-voice).
CLUSTERS_FALLBACK_CAPTION = (
    "The Matchup clusters section's own groups over this same grid, drawn "
    "here on the same axes.")


def fixed_note(facts, page_movesets=1):
    """The sentence under the panel: which view it is pinned to, and why.

    Round 3 replaced "this panel is inert to the page's dropdowns" with what
    is now true: the panel HAS a shield control, its own, on the selector row
    above. The rest of the pinning is unchanged -- PvPoke-default opponent
    IVs, the league cap, the whole opponent pool -- because those are the
    view the line was derived on, and the scatter's dropdowns still do not
    reach in here.
    """
    out = ("Stat-product rank against matchups won with PvPoke-default "
           "opponent IVs at the league cap over the whole opponent pool and, "
           "with Shield scenario on all, every baked shield state -- the view "
           "the single-stat line in the expander below was derived on. The "
           "Shield scenario selector on this row is the section's own; the "
           "scatter's dropdowns and the opponent filter do not drive this "
           "panel.")
    if page_movesets > 1:
        out += (f" This whole section is about "
                f"{display_moveset(facts['header']['arm_label'])}, which the "
                f"Moveset dropdown above does not change.")
    return out


# ---- the section's own all-shield-scenarios grid (round 7 item 2) --------
# A checkbox under the UpSet + panel pair, offered on the builds view only,
# drawing nine minis -- one per baked shield scenario -- on the panel's own x
# axis against matchups won in THAT scenario. Everything is client-side off
# the page's embedded score grid (deep_dive_engine.js `_wbAllScen`); no new
# payload, no new sims.
ALLSCEN_CAPTION = (
    "One mini per baked shield scenario, on the panel's own x axis: "
    "stat-product rank across (reversed), and on Y either the matchups a "
    "spread wins in THAT shield state or its avg battle score there. "
    "Colour is either the Build criteria setting's builds -- chosen on the "
    "shield scenarios that setting counts taken together, so a build that "
    "sits above the rest in the panel above can look ordinary in a single "
    "state -- or the matchup clusters for that state, which are IV spreads "
    "grouped by which contested matchups they win. Click a mini to narrow "
    "the Shield scenario control to it. The grid re-draws when you change "
    "Build criteria."
)


# Two sentences, not a re-description of every legend key: the legend
# already names each key on its own line, and at 900 px round 9's 150-word
# caption was twenty lines under it (2026-09-19 round-10 review). The family
# clause is gated on the page HAVING families -- it printed on Melmetal GL,
# which has none.
BUILDS_CAPTION = (
    "Every spread on this grid, by stat product rank against the matchups "
    "it wins in the shield scenarios the Build criteria setting counts, one "
    "colour per build. A hollow ring is a region that holds a spread "
    "without it being a member -- the wide rule{fam} -- and the marked "
    "points are the spreads the list below names. Gold stars are your own "
    "collection, each outlined in the colour of the build that holds it.")
BUILDS_CAPTION_FAMILY = ', a family'


# The one sentence that explains the mirror trace, on both builds planes.
# Its second half is measured, not fixed: on a page where no build holds a
# spread that clears the threshold the key starts toggled OFF, and a caption
# describing a visible trace would be describing something that is not there.
MIRROR_TRACE_CAPTION = (
    "An open triangle marks each of the {n} spreads whose attack wins "
    "charge-move priority against at least half the mirror cohort ({cut} and "
    "up){tail}")
MIRROR_TRACE_ON = ", and its legend key toggles them."
MIRROR_TRACE_OFF = ("; no build on this page holds one of them, so its "
                    "legend key starts switched off.")


def mirror_trace_caption(arm_builds):
    """The mirror trace's clause, or '' when this page draws no mirror."""
    pay = builds.mirror_payload(arm_builds or {})
    if not pay:
        return ''
    return ' ' + MIRROR_TRACE_CAPTION.format(
        n=brief._n(pay['n']), cut=pay['cut'],
        tail=(MIRROR_TRACE_ON if pay['on'] else MIRROR_TRACE_OFF))


def builds_caption(arm_builds=None):
    """The builds view's caption for this page.

    One string for every Build criteria setting (the payload carries one
    caption per VIEW, not per setting), so the family clause is printed when
    any setting on this page draws a family and left out when none does.
    """
    fam = ''
    for bl in ((arm_builds or {}).get('presets') or {}).values():
        if bl.get('families'):
            fam = BUILDS_CAPTION_FAMILY
            break
    return BUILDS_CAPTION.format(fam=fam) + mirror_trace_caption(arm_builds)

UPSET_CAPTION = (
    "The set panel (an UpSet plot: a bar chart of set intersections, "
    "Lex et al. 2014). Left: the named sets the lattice was built from (rows, labelled "
    "'spreads in the set / decision matchups every member of it wins') "
    "and the candidate regions made by intersecting them (columns -- bar "
    "height is spreads, the number above it is decision matchups guaranteed "
    "in the shield scenarios this setting counts, and a coloured column is "
    "one of the builds in the table above). A dot means the region sits "
    "inside that row's set. The letters index THIS setting's own eight sets "
    "and are re-assigned when the Build criteria change, so compare the row "
    "names across Build criteria settings, not the letters.")


STATS_CAPTION = (
    "The same spreads on the two stats a build's rule is usually written in: "
    "defense across, HP up, marker size for attack. Each build's members are "
    "in its own colour, everything else is muted, and each build is outlined "
    "where it IS a region on this plane -- a two-stat box as a rectangle, an "
    "attack floor plus a defense staircase as the staircase itself, a linear "
    "trade as its boundary line. A build no rule fits is drawn as its points "
    "and nothing else. Build 1 wide is the hollow ring around each spread it "
    "holds, drawn under the rest at one size -- it is the only marker here "
    "whose size does not follow attack, and a family's ring-with-a-dot is "
    "drawn the same way. "
    "A cut on ATTACK cannot be drawn on these axes, so a "
    "build that has one carries it in the legend key instead: two spreads at "
    "the same defense and HP can sit on opposite sides of it. The diamond is "
    "stat-product rank-1 (SP1), the open square the spread that wins the most "
    "matchups, the open cross the highest Avg Battle Score, and gold stars "
    "your own collection -- each star outlined in the colour of the build "
    "that holds it, a lighter tint for the wide region, a family's own "
    "colour for a family and grey for none.")


def _caption_for(view, facts, fields, all_facts=None, arm_builds=None):
    """One sentence of the brief's prose per view, chosen by what it shows.

    The builds view is the one view the brief has no sentence about -- it
    draws this module's own object -- so its caption is authored here and
    gated with the rest of this module's prose in :func:`prepare`.
    """
    if view == 'builds':
        return builds_caption(arm_builds)
    if view == 'stats':
        return STATS_CAPTION + mirror_trace_caption(arm_builds)
    if view == 'allscen':
        return ALLSCEN_CAPTION
    head = facts['_headline']
    first = [sp1_prose(relabel(x, all_facts)) for x in sentences(head[0])]
    rest = ([sp1_prose(relabel(x, all_facts)) for x in sentences(head[1])]
            if len(head) > 1 else [])
    if view == 'line':
        # NOT the summary sentence: that one is six inches above and in the
        # collapsed <summary> above that, and a caption's job is to say what
        # the picture shows. The brief's own two sentences about the split
        # and about where rank-1 lands are exactly that.
        reach = next((x for x in first[1:] if ' reach' in x),
                     first[0] if 'reached by' in first[0] else None)
        pair = [x for x in (reach, rest[0] if rest else None) if x]
        return ' '.join(pair) if pair else first[0]
    if view == 'rank1':
        return rest[-1] if rest else first[0]
    if view == 'rungs':
        for s in first + rest:
            if s.startswith('The next step up is'):
                return s
        for s in first + rest:
            if s.startswith('It decides'):
                return s
        return first[0]
    if view == 'trade':
        for s in first + rest:
            if s.startswith('Trading ') or s.startswith('What bulk does'):
                return s
        for s in first + rest:
            if 'bulk' in s:
                return s
        return first[0]
    if view == 'clusters':
        cc = _corroboration_sentence(fields)
        if cc:
            return cc
        return CLUSTERS_FALLBACK_CAPTION
    return first[0]


# ---------------------------------------------------------------------------
# The Shield scenario control
# ---------------------------------------------------------------------------

# The "every scenario" entry of the section's own Shield scenario selector.
# It is the section's default and it is what every sentence outside the panel
# -- the collapsed summary, the lead, the headline, the evidence -- is about;
# the control changes the panel, its caption and the rung list note, and
# nothing else.
ALL_SCEN = 'all'
ALL_SCEN_LABEL = 'all'


def _axis_value(row):
    """One threshold's value, two places, no parenthetical."""
    if row['axis'] == 'hp':
        return brief._n(row['printed'])
    return brief.fmt(row['printed'], 2)


def _axis_words(row):
    """'148.10 attack' / '92.68 defense' / '125 HP'."""
    return f"{_axis_value(row)} {brief.AXIS_WORD[row['axis']]}"


def _cell_name(scen, label):
    """A cell label with its scenario prefix dropped.

    Inside a view that draws ONE shield scenario, "0v1 Annihilape" says the
    scenario twice: once in the selector the reader just set and once in
    every legend key under it.
    """
    prefix = scen + ' '
    return label[len(prefix):] if label.startswith(prefix) else label


def scen_line_label(scen, row, short=False):
    """'148.10 (Annihilape)' -- one per-scenario line, for a legend key.

    The axis word rides along only when the axis is NOT attack: every page
    that has printed a line so far prints an attack one, and a legend of six
    keys each carrying the same redundant word is six keys of noise. A
    defense or HP line has to say so, because the x-axis and the hover are
    both about stat product and nothing else on the panel names the axis.
    """
    head = _axis_value(row)
    if row['axis'] != 'atk':
        head += ' ' + brief.AXIS_WORD[row['axis']]
    name = _cell_name(scen, row['names'][0])
    if short:
        name = _VARIANT_PAREN.sub('', name)
    more = row['n_cells'] - 1
    return brief.cell_label_with_caveat(
        f"{head} ({name}{f' +{more}' if more > 0 else ''})")


def _decides_sentence(scen, row, where=None):
    """What one per-scenario line decides, in the primitive's own terms.

    ``where`` drops the "in 0v0 shields" phrase (pass ``''``) for a caller
    that has just named the shield state in the clause before it.
    """
    who = brief.cell_label_with_caveat(_cell_name(scen, row['names'][0]))
    v = _axis_words(row)
    w = f" in {scen} shields" if where is None else where
    if row['kind'] == 'exact':
        return (f"At or above {v} every spread wins {who}{w}, "
                f"and below it none does.")
    if row['kind'] == 'gate' and row['gate_side'] == 'necessary':
        return (f"No spread below {v} wins {who}{w}, and "
                f"{brief._n(row['n_win_above'])} of the "
                f"{brief._n(row['n_above'])} spreads at or above it do.")
    if row['kind'] == 'gate':
        return (f"Every spread at or above {v} wins {who}{w}, "
                f"and {brief._n(row['n_win_below'])} of the "
                f"{brief._n(row['n_below'])} below it win it as well.")
    return (f"{v} splits {who}{w} with "
            f"{brief._n(row['n_wrong'])} of {brief._n(row['n_above'] + row['n_below'])} "
            f"spreads on the wrong side of it.")


# A per-scenario line is a WEAKER claim than the page's own: it is a real cut
# in a real cell, but stage 6's cross-setting gates never ran on it. Nothing
# else on the panel says so, and "at or above X every spread wins Y" reads
# exactly as strong as the printed line's own sentence. One clause, once per
# caption, stating the scope rather than apologising for it.
SCOPE_CLAUSE = ("Unlike this page's line, a scenario line is not checked "
                "against the other baked opponent-IV settings.")


def _degeneracy_finding(entry):
    """The Matchup clusters section's OWN sentence about a dead scenario.

    Imported rather than rewritten. The section used to state this absence in
    the brief's counts ("2 contested matchups over 3 distinct win patterns")
    while the clusters view of the SAME shield state stated it in the clusters
    section's ("1 opponent is a sharp marginal"), and a reader flipping Show:
    met two different numbers for what reads as one quantity, neither defined
    where it was printed. One claim, one source, one set of numbers.
    """
    return brief.clusters.degenerate_finding(
        int(entry['win_lo']), int(entry['win_hi']), int(entry['n_opp']))


def _degeneracy_tail(scen, entry):
    """The degeneracy note beside a line, when the scenario has both.

    G-scenario is a hard exclusion for the PAGE's line, and it is not applied
    to a scenario line -- so a shield state where the IV choice moves three
    matchups can still carry an in-band cut, and did (Melmetal 2v0). Stating
    the cut without the scale reads as "this threshold matters here"; the
    clusters view of the same state says the opposite two clicks away.
    """
    if not entry.get('degenerate'):
        return ''
    return (f" In {scen} shields little turns on IVs at all: "
            f"{_degeneracy_finding(entry)}.")


def _scope_tail(rows, off):
    """The scope clause, unless every line drawn IS the page's own."""
    if off or any(not r['is_floor'] for r in rows):
        return ' ' + SCOPE_CLAUSE
    return ''


def _off_axis_sentence(scen, off):
    """The in-band thresholds this scenario carries on the OTHER stats.

    They are named and they are not drawn. A ladder is a nesting claim --
    every clearer of a rung clears the rungs below it -- and across axes that
    is simply false: on Sableye GL 1v1, 1295 spreads clear the 123.92 attack
    line and miss the 119.55 defense one, and 1288 the reverse. Ranked into
    one ramp they were colored "by the highest line cleared" under a grey key
    reading "Below 119.55 defense", which mis-described a quarter of the grid.
    """
    if not off:
        return ''
    if len(off) == 1:
        o = off[0]
        return (f" {_decides_sentence(scen, o)} That is a "
                f"{brief.AXIS_WORD[o['axis']]} line, not a rung of this "
                f"ladder.")
    body = ' '.join(_decides_sentence(scen, o) for o in off)
    return (f" {body} Those are {brief._n(len(off))} thresholds on the other "
            f"stats, not rungs of this ladder.")


def _no_line_caption(scen, entry, facts):
    """What the muted grid says when one scenario has no ladder to draw.

    Two different absences, and they are not the same claim. A DEGENERATE
    scenario (G-scenario) barely turns over at all, and it says so in the
    Matchup clusters section's own words and numbers. A scenario with cuts
    that all sit outside the decision band has rules -- they are simply not
    build decisions, because almost everything or almost nothing clears them
    -- and the nearest one is named with its share AND with which side of the
    band it missed on, so the number is not doing all the work.
    """
    lo, hi = brief.DECISION_BAND
    n_iv = int(facts['header']['n_iv'])
    if entry.get('degenerate'):
        # No "closest rule" here on purpose: the finding is that nothing
        # moves, and naming a threshold under it tells the reader there is
        # something to reach for.
        return (f"In {scen} shields little turns on IVs at all: "
                f"{_degeneracy_finding(entry)}. There is no line to "
                f"draw.")
    head = (f"No attack, defense or HP threshold in {scen} shields splits "
            f"between {brief.pct(lo, 0)} and {brief.pct(hi, 0)} of the grid, "
            f"which is the range a line has to sit in to be a build "
            f"decision.")
    c = entry.get('closest')
    # A cut every spread clears (or none does) is not a rule a reader can act
    # on; stage 13 drops those, and this is the belt to that braces.
    if not c or not (0 < int(c['n_pass']) < n_iv):
        return head
    who = _cell_name(scen, c['names'][0])
    share = float(c['pool_share'])
    if c.get('dirty') and lo <= share <= hi:
        tail = (f"but {brief._n(c['n_wrong'])} spreads fall on the wrong "
                f"side of it")
    elif share > hi:
        tail = 'too much of the grid for that to be a build decision'
    else:
        tail = 'too little of the grid for that to be a build decision'
    return (f"{head} The nearest, {_axis_words(c)} ({who}), is cleared by "
            f"{brief._n(c['n_pass'])} of {brief._n(n_iv)} spreads "
            f"({brief.pct(share)}) -- {tail}.")


def _rungs_head(scen, rows):
    """'4 attack thresholds each turn a matchup over in 1v1 shields, from ...'

    The primitives are counted rather than flattened: a one-sided gate does
    not turn a matchup over, and the multi-line caption used to say every
    line on the ladder did.
    """
    aw = brief.AXIS_WORD[rows[0]['axis']]
    kinds = [r['kind'] for r in rows]
    n_ex = kinds.count('exact')
    if n_ex == len(rows):
        head = (f"{brief._n(len(rows))} {aw} thresholds each turn a matchup "
                f"over in {scen} shields")
    else:
        n_gate = kinds.count('gate')
        n_ne = kinds.count('near_exact')
        if n_gate == len(rows):
            note = 'all one-sided'
        elif n_ne == len(rows):
            note = 'all near-exact'
        else:
            bits = []
            if n_ex:
                bits.append(f"{brief._n(n_ex)} outright")
            if n_gate:
                bits.append(f"{brief._n(n_gate)} in one direction only")
            if n_ne:
                bits.append(f"{brief._n(n_ne)} with spreads on the wrong side")
            note = ', '.join(bits)
        head = (f"{brief._n(len(rows))} {aw} thresholds each decide a matchup "
                f"in {scen} shields ({note})")
    return (f"{head}, from {_axis_value(rows[0])} "
            f"({_cell_name(scen, rows[0]['names'][0])}) up to "
            f"{_axis_value(rows[-1])} "
            f"({_cell_name(scen, rows[-1]['names'][0])}); each spread is "
            f"colored by the highest it clears.")


def scenario_caption(view, scen, entry, facts, base=''):
    """One caption, for one view, with one shield scenario selected.

    ``base`` is the view's all-scenario caption (the brief's own sentence),
    which two of the views keep: the trade is a whole-grid trade whatever the
    selector says, so its caption is extended rather than rewritten.
    """
    rows = entry.get('lines') or []
    off = entry.get('off_axis') or []
    if view in ('line', 'rungs') and not rows:
        return _no_line_caption(scen, entry, facts)
    if view == 'line':
        out = _decides_sentence(scen, rows[0])
        if len(rows) > 1:
            out += (f" It is the lowest of {brief._n(len(rows))} "
                    f"{brief.AXIS_WORD[rows[0]['axis']]} lines in {scen} "
                    f"shields.")
        if rows[0]['is_floor']:
            # A statement about the SET, not about the cell. The same value
            # can be the page's line and be owned in THIS scenario by a
            # different opponent (0v0 Marowak against 0v1 Annihilape on
            # Sableye GL), and "it is this page's own line" then read as a
            # claim about the cell that the evidence table contradicts.
            out += (f" These are the same {brief._n(rows[0]['n_pass'])} "
                    f"spreads as this page's line.")
        return (out + _off_axis_sentence(scen, off)
                + _degeneracy_tail(scen, entry) + _scope_tail(rows, off))
    if view == 'rungs':
        if len(rows) == 1:
            out = (_decides_sentence(scen, rows[0])
                   + f" It is the only "
                     f"{brief.AXIS_WORD[rows[0]['axis']]} line in {scen} "
                     f"shields.")
        else:
            out = _rungs_head(scen, rows)
        return (out + _off_axis_sentence(scen, off)
                + _degeneracy_tail(scen, entry) + _scope_tail(rows, off))
    if view == 'trade':
        return (f"{base} Counted over every shield scenario; the y-axis here "
                f"is {scen} wins only.")
    if view == 'builds':
        return (f"The same builds, drawn against their {scen} shields win "
                f"count only. Which builds these ARE is still the Build "
                f"criteria setting's answer; this control moves the y axis, "
                f"not the selection.")
    if view == 'stats':
        # The stats view's axes are DEFENSE and HP, which no shield state
        # moves: the control changes only what the hover counts. Saying so
        # is the whole caption -- the alternative is a reader expecting the
        # picture to change and reading the unchanged one as a bug. NOT the
        # whole STATS_CAPTION with a clause bolted on: this string is
        # emitted once per shield scenario, so repeating a 900-character
        # caption nine times is nine copies of it in every file's payload.
        return (f"Defense against HP, builds in their own colours, each "
                f"outlined where it is a region on this plane. These axes "
                f"do not move with the shield state; with {scen} selected "
                f"the hover counts {scen} wins.")
    if view == 'clusters':
        return (f"The Matchup clusters section's own groups for {scen} "
                f"shields, drawn here on the same axes.")
    if view == 'rank1':
        out = (f"Every spread on this grid, by stat product rank against "
               f"its {scen} shields win count.")
        # A NEGATIVE page offers neither threshold view, so a shield state
        # that does carry a line of its own had nowhere to say so -- and this
        # is the page whose reader most wants to know ("is there really
        # nothing, even in one shield state?").
        if facts['floor'] is None and rows:
            said = _decides_sentence(scen, rows[0], where='')
            out += (f" {scen} shields does carry a threshold of its own: "
                    f"{said[0].lower()}{said[1:]}"
                    f"{_off_axis_sentence(scen, off)}"
                    f"{_degeneracy_tail(scen, entry)} It is not this page's "
                    f"line: a line has to hold across the other baked "
                    f"opponent-IV settings as well, and this one is not "
                    f"checked against them.")
        return out
    return base


def scenario_payload(facts, pay):
    """``pay['scen']``: per shield scenario, its lines and its captions.

    Lines are emitted only on a page that HAS a line: the two views that draw
    them ("the line", "the rungs") exist only there, and a payload carrying
    groups no view can select is a payload that has to be kept honest for
    nothing.

    A line costs a label, five numbers and (so far always) an empty
    exceptions list -- see :func:`rounded_cut`. No per-IV array, packed or
    otherwise, enters the payload through this control.
    """
    base = {v['id']: v['caption'] for v in pay['views']}
    # The merged nine-mini grid is not a per-scenario view: it draws EVERY
    # shield scenario, and the Shield-scenario control narrows the panel on
    # the other tabs, not this one. Emitting a caption for it per scenario
    # put nine copies of one 700-character paragraph in every file's payload
    # -- the same duplication the 'stats' caption above is written to avoid.
    # The browser falls back to the view's own caption when the map has no
    # entry for it (deep_dive_engine.js wbRenderBox).
    view_ids = [v['id'] for v in pay['views'] if v['id'] != 'allscen']
    has_floor = facts['floor'] is not None
    out = {}
    for scen in facts['header']['scenarios']:
        entry = (facts.get('scenario_lines') or {}).get(scen) or {
            'lines': [], 'off_axis': [], 'closest': None,
            'degenerate': False, 'win_lo': 0, 'win_hi': 0,
            'n_opp': int(facts['header']['pool_size'])}
        rows = []
        if has_floor:
            for row in entry['lines']:
                sel = facts['_masks']['lines'][line_key(row['axis'], row['T'])]
                rows.append({
                    'axis': row['axis'],
                    'axisWord': brief.AXIS_WORD[row['axis']],
                    'printed': _axis_value(row),
                    'n': int(row['n_pass']),
                    'kind': row['kind'],
                    'cut': sel['cut'], 'wrong': sel['wrong'],
                    'isFloor': bool(row['is_floor']),
                    'label': scen_line_label(scen, row, short=True),
                    'full': scen_line_label(scen, row)})
        # The captions are authored against the ENTRY, not against ``rows``:
        # on a page with no line of its own a scenario can still have one,
        # and a caption that said "no line here" because this payload drops
        # the group would be false. The two views that would draw it do not
        # exist on that page; the caption still never lies about the data.
        out[scen] = {
            'lines': rows,
            'degenerate': bool(entry['degenerate']),
            'captions': {vid: scenario_caption(vid, scen, entry, facts,
                                               base.get(vid, ''))
                         for vid in view_ids}}
    return out


def build_payload(facts, fields, moveset_idx, mode='pvpoke',
                  all_facts=None, arm_builds=None):
    """The section plot's inline JSON.

    Thresholds, marked spreads, and one packed membership mask per printed
    threshold. Everything else the panel draws with -- attack / defense / HP,
    stat-product rank, the score grid it counts wins from, the Matchup
    clusters labels -- is already embedded once on the page and is read from
    there; a second copy of the 4096-point stats is exactly what this payload
    exists to avoid. The masks are not that copy: they are the
    classification, which the page's 2-dp stats cannot reproduce (see
    :func:`mask_b64`), at 512 bytes each.
    """
    fl = facts['floor']
    r1 = facts['rank1']
    gb = facts['grid_best']
    views = VIEWS_FLOOR if fl is not None else VIEWS_NO_FLOOR
    has_builds = bool(arm_builds and arm_builds['presets'])
    if has_builds:
        views = (VIEW_BUILDS, VIEW_STATS, VIEW_ALLSCEN) + tuple(views)
    pay = {
        'mi': int(moveset_idx),
        'mode': mode,
        'hasFloor': fl is not None,
        'rank1': {'iv': [int(x) for x in r1['ivs']],
                  'level': float(r1['level'])},
        'gridBest': {'iv': [int(x) for x in gb['ivs']],
                     'level': float(gb['level']),
                     'nTied': int(gb['n_tied'])},
        'views': [{'id': vid, 'label': lbl,
                   'caption': _caption_for(vid, facts, fields, all_facts,
                                           arm_builds)}
                  for vid, lbl in views],
        # The corroboration line the clusters caption quotes is computed on
        # the ALL-scenario concatenated fingerprint, so that is the partition
        # the view draws. Key comes from the clusters module, not a literal:
        # the payload it has to match is keyed by the same constant.
        'clusterScen': (brief.clusters.ALL_SCEN_KEY
                        if facts.get('cluster_corroboration') else None),
        'examples': [], 'rungs': [], 'alt': None,
    }
    if fl is not None:
        pay['axis'] = fl['axis']
        pay['axisWord'] = brief.AXIS_WORD[fl['axis']]
        pay['T'] = float(fl['T'])
        pay['printed'] = printed_value(fl)
        pay['cell'] = fl['cell']
        pay['nAbove'] = int(fl['n_above'])
        # How many clearers the expander lists before the "show all" control.
        # In the payload, not a JS literal: the two sides would otherwise
        # drift and the button would promise a count the table does not show.
        pay['topN'] = CLEARER_TOP_N
        masks = facts['_masks']
        pay['rungs'].append(
            {'axis': fl['axis'], 'T': float(fl['T']), 'n': int(fl['n_above']),
             'mask': masks['rungs'][0],
             'label': _rung_label(fl['printed'], fl['dp'], [fl['cell']], 1,
                                  short=True),
             'full': _rung_label(fl['printed'], fl['dp'], [fl['cell']], 1)})
        for k, row in enumerate(facts.get('rungs_above') or []):
            pay['rungs'].append(
                {'axis': fl['axis'], 'T': float(row['T']),
                 'n': int(row['n_pass']), 'mask': masks['rungs'][k + 1],
                 'label': _rung_label(row['printed'], row['dp'],
                                      row['names'], row['n_cells'],
                                      short=True),
                 'full': _rung_label(row['printed'], row['dp'],
                                     row['names'], row['n_cells'])})
        # The light-theme ramp, for the same reason WB_FALLBACK exists in the
        # engine: getComputedStyle can come back empty and a trace with no
        # color is a legend key pointing at invisible points. The CSS
        # properties are what normally drives the colors, so the ramp still
        # re-themes with the picker.
        pay['rungColors'] = rung_ramp(len(pay['rungs']), 'light')
        pay['examples'] = [
            {'iv': [int(x) for x in ex['ivs']], 'level': float(ex['level']),
             'rule': ex['rule'], 'label': example_label(ex['rule'])}
             for ex in example_spreads(facts)]
        # The spread the headline names as winning the most above the line.
        # It is NOT one of the examples whenever the example rules' stat-
        # product filter excludes it, and a reader who just read that
        # sentence and clicked Compare did not find the spread it named.
        cost = facts.get('floor_cost') or {}
        best = cost.get('best_ivs')
        if best is not None:
            best = [int(x) for x in best]
            known = [list(e['iv']) for e in pay['examples']]
            known.append([int(x) for x in facts['rank1']['ivs']])
            if best not in known:
                pay['bestAbove'] = {
                    'iv': best,
                    'label': 'wins the most matchups above the line'}
        alt = facts.get('alternative')
        if alt is not None and not alt['too_wide']:
            pay['alt'] = {'label': brief.alt_pair_short(alt),
                          'mask': facts['_masks']['alt'],
                          'n': int(alt['n'])}
    # ---- the section's own Shield scenario control ------------------------
    # Labels in grid order, from the brief's header, which built them with
    # the same deep_dive_rendering.scenario_label the page's DATA.
    # scenarioLabels comes from -- the panel looks a selected label up in
    # THAT array to get the index it slices the score grid with, so the two
    # vocabularies cannot drift apart.
    pay['scenLabels'] = list(facts['header']['scenarios'])
    pay['band'] = [float(x) for x in brief.DECISION_BAND]
    pay['scen'] = scenario_payload(facts, pay)
    # The scenario ladder's own ramp, sized to the longest ladder the control
    # can select. See ramp_css: the page's --wb-r* ramp stays sized to the
    # page's own rungs, so the default view does not move.
    pay['nScenRamp'] = max([len(e['lines']) for e in pay['scen'].values()]
                           + [0])
    if pay['nScenRamp']:
        pay['scenColors'] = rung_ramp(pay['nScenRamp'], 'light')
    # ---- v4: the builds half ---------------------------------------------
    # One nested object rather than a second <script> block: on a best-buddy
    # dive the section is rendered TWICE (once per level) and the L51 copy
    # rides in an inert <template> until the toggle swaps it in, so one
    # payload per section is what survives that unchanged. (Until 2026-09-20
    # this comment claimed the L51 pass re-parented the L50 section wholesale
    # -- it did not: only the clusters nested inside it had a host/template
    # pair, so a toggled page showed L51 clusters under an L50 headline.)
    if has_builds:
        pay['bp'] = builds.builds_payload(
            arm_builds, moveset_idx, mode=mode,
            prose=builds_prose(facts, arm_builds, all_facts))
        pay['bp']['colors'] = list(BUILD_COLORS)
        pay['bp']['topN'] = CLEARER_TOP_N
    return pay


def compare_spreads(facts, arm_builds=None, preset=None):
    """The spreads the "Compare these spreads" button prefills, in order.

    Rank-1 first (it is the build a reader most likely already has), then the
    brief's example spreads -- or, with no line, the spread that wins the
    most matchups, which is the only other spread the page names.

    v5 appends the section's two STANDOUTS -- the spread that wins the most
    matchups and the one with the highest Avg Battle Score -- because the
    standouts block names both and a reader who just read it and clicked
    Compare did not find either (2026-09-16 review item 3). Deduplicated
    against everything already listed, so a standout that IS an example or
    IS rank-1 does not appear twice.
    """
    r1 = facts['rank1']
    out = [('rank-1', [int(x) for x in r1['ivs']])]
    if facts['floor'] is not None:
        for ex in example_spreads(facts):
            out.append((example_label(ex['rule']),
                        [int(x) for x in ex['ivs']]))
        cost = facts.get('floor_cost') or {}
        best = cost.get('best_ivs')
        if best is not None:
            best = [int(x) for x in best]
            if best not in [iv for _rule, iv in out]:
                out.append(('wins the most matchups above the line', best))
    else:
        gb = facts['grid_best']
        if list(gb['ivs']) != list(r1['ivs']):
            out.append(('wins the most matchups',
                        [int(x) for x in gb['ivs']]))
    for rule, iv in standout_spreads(arm_builds, preset):
        if iv not in [x for _r, x in out]:
            out.append((rule, iv))
    return out


def standout_spreads(arm_builds, preset=None):
    """(label, [a, d, s]) for each standout of one preset, in block order."""
    if not arm_builds or not arm_builds.get('presets'):
        return []
    key = preset or (builds.PRESET_FLAT
                     if builds.PRESET_FLAT in arm_builds['presets']
                     else next(iter(arm_builds['presets'])))
    bl = arm_builds['presets'].get(key)
    out = []
    for t in (bl or {}).get('standouts') or []:
        ivs = [int(x) for x in t['iv'].split('@')[0].split('/')]
        out.append((STANDOUT_KIND.get(t['kind'], t['kind']), ivs))
    return out


# ---------------------------------------------------------------------------
# CSS. Scoped under the section id, drawn from the page's own theme tokens.
# ---------------------------------------------------------------------------

# Palette. Chosen OUTSIDE the page's win / loss / tie / notable hues so a
# reader cannot read a section group as an outcome -- the mockup's pink for
# the bulk pair sat 20 degrees from --loss on the hue wheel and is now a
# magenta 45 away -- and every value clears 3:1 against its own theme's plot
# fill, including the FIRST rung step, which is the floor itself and so the
# most important group on the panel. The ramp runs dark-to-light on a dark
# canvas and light-to-dark on a light one, which is why there are two of
# everything.
# tests/test_which_build_section.py::test_section_palette_is_legible_in_every
# _theme recomputes the ratios from theme.py, so a re-valued token fails there
# rather than shipping an invisible legend entry.
CSS = """
#dd-which-build { background: var(--surface); padding: 14px 18px;
  border-radius: 8px; margin: 16px 0; border: 1px solid var(--border);
  --wb-line: #7a4fc0; --wb-below: #7f858f; --wb-alt: #a63089;
  --wb-mark1: #16706a; --wb-mark2: #2f5fd0; --wb-mirror: #0e7fa3; }
[data-theme="gruvbox-dark"] #dd-which-build,
[data-theme="pokemon-dark"] #dd-which-build {
  --wb-line: #b18cf0; --wb-below: #9aa3ad; --wb-alt: #ec93d6;
  --wb-mark1: #55d9c9; --wb-mark2: #8fb4ff; --wb-mirror: #6fd0ee; }
#dd-which-build > summary { cursor: pointer; font-size: 1.05rem;
  color: var(--title); list-style: revert; padding: 2px 0; }
#dd-which-build > summary b { color: var(--title); margin-right: 6px; }
#dd-which-build > summary .wb-head { font-weight: 400; color: var(--text);
  font-size: 0.92rem; }
#dd-which-build .wb-body { margin-top: 10px; }
#dd-which-build .wb-lead { font-size: 0.92rem; margin: 0 0 10px; }
#dd-which-build .strip { display: grid; grid-template-columns: 8.5rem 1fr;
  gap: 2px 12px; margin: 12px 0; padding: 10px 12px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; font-size: 0.85rem; }
#dd-which-build .strip dt { color: var(--text-muted); font-weight: 600;
  letter-spacing: .04em; text-transform: uppercase; font-size: .72rem;
  padding-top: 3px; }
#dd-which-build .strip dd { margin: 0; }
@media (max-width: 34rem) {
  #dd-which-build .strip { grid-template-columns: 1fr; }
  #dd-which-build .strip dd { margin: 0 0 6px; } }
#dd-which-build .wb-headline { border-left: 3px solid var(--accent);
  padding-left: 12px; margin: 12px 0 16px; }
#dd-which-build .wb-headline p { margin: 0 0 10px; font-size: 0.95rem; }
#dd-which-build .field { margin: 0 0 16px; }
#dd-which-build .field h3 { font-size: .74rem; letter-spacing: .09em;
  text-transform: uppercase; color: var(--text-muted); margin: 0 0 6px;
  font-weight: 600; }
#dd-which-build .field p { margin: 0 0 6px; font-size: 0.88rem; }
#dd-which-build .note { color: var(--text-muted); font-size: 0.85rem; }
#dd-which-build .tw { overflow-x: auto; margin: 8px 0; }
#dd-which-build table { border-collapse: collapse; font-size: 0.82rem;
  min-width: 100%; }
#dd-which-build th, #dd-which-build td { text-align: left;
  padding: 4px 10px 4px 0; vertical-align: top;
  border-bottom: 1px solid var(--border); white-space: nowrap; }
#dd-which-build th { color: var(--text-muted); font-weight: 600; }
#dd-which-build td.wrapcell, #dd-which-build th.wrapcell {
  white-space: normal; min-width: 16rem; }
#dd-which-build .wb-evidence, #dd-which-build .wb-guards {
  margin-top: 14px; border-top: 1px solid var(--border); padding-top: 10px; }
#dd-which-build .wb-evidence > summary, #dd-which-build .wb-guards > summary {
  cursor: pointer; font-size: .78rem; color: var(--text-muted);
  letter-spacing: .05em; text-transform: uppercase; font-weight: 600; }
#dd-which-build .wb-term { border-bottom: 1px dotted currentColor;
  text-decoration: none; cursor: help; }
#dd-which-build .wb-term-link { color: var(--accent); text-decoration: none; }
#dd-which-build .wb-val { background: none; border: 0; padding: 0;
  font: inherit; color: var(--accent); cursor: pointer;
  border-bottom: 1px dashed currentColor; }
#dd-which-build .wb-clearers { margin: 0 0 12px; padding: 8px 10px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; font-size: 0.82rem; max-height: 320px;
  overflow-y: auto; }
#dd-which-build .wb-btn { background: var(--accent); color: var(--surface);
  border: 0; border-radius: 4px; padding: 6px 12px; font-size: 0.86rem;
  font-weight: 600; cursor: pointer; }
#dd-which-build .wb-btn:hover { filter: brightness(1.1); }
#dd-which-build .wb-spreads { font-size: 0.82rem; color: var(--text-muted);
  margin-left: 8px; }
#dd-which-build .wb-plotbox { margin: 12px 0; }
#dd-which-build .wb-controls { display: flex; flex-wrap: wrap;
  align-items: center; gap: 6px 18px; font-size: 0.85rem; }
#dd-which-build .wb-controls label { white-space: nowrap; }
#dd-which-build .wb-panel { height: 400px; min-height: 400px; }
#dd-which-build .wb-caption { font-size: 0.85rem; color: var(--text-muted);
  margin: 4px 0 0; }
#dd-which-build .wb-fixed { font-size: 0.78rem; color: var(--text-muted);
  margin: 4px 0 0; }
#dd-which-build .wb-terms { display: grid; grid-template-columns: auto 1fr;
  gap: 2px 12px; margin: 14px 0 0; padding: 10px 12px; font-size: 0.82rem;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; }
#dd-which-build .wb-terms dt { font-weight: 600; white-space: nowrap; }
#dd-which-build .wb-terms dd { margin: 0; color: var(--text-muted); }
#dd-which-build .wb-terms a { color: var(--accent); }
#dd-which-build .wb-terms-head { font-size: .74rem; letter-spacing: .09em;
  text-transform: uppercase; color: var(--text-muted); margin: 14px 0 0;
  font-weight: 600; }
@media (max-width: 34rem) {
  #dd-which-build .wb-terms { grid-template-columns: 1fr; }
  #dd-which-build .wb-terms dd { margin: 0 0 6px; } }
/* ---- v4: builds ---- */
#dd-which-build { --wb-b0: #7a4fc0; --wb-b1: #c0682a; --wb-b2: #16706a; }
[data-theme="gruvbox-dark"] #dd-which-build,
[data-theme="pokemon-dark"] #dd-which-build {
  --wb-b0: #b18cf0; --wb-b1: #f0a860; --wb-b2: #55d9c9; }
#dd-which-build .wb-builds { margin: 0 0 8px; }
#dd-which-build .wb-tables { margin: 12px 0 16px; }
/* The strip's three sentences: who (once), the verdict for the selected
   Build criteria setting, and the single-stat line (once). */
#dd-which-build .wb-who { font-size: 0.9rem; margin: 0 0 6px; }
#dd-which-build .wb-answer-line { font-size: 0.95rem; margin: 0;
  font-weight: 600; }
#dd-which-build .wb-builds-table { width: 100%; }
#dd-which-build .wb-builds-table td { white-space: normal; }
/* On a phone a table wider than the screen scrolls inside its own box
   instead of widening the page (the page carries a viewport tag). */
@media (max-width: 700px) {
  #dd-which-build table { display: block; overflow-x: auto;
    max-width: 100%; }
}
#dd-which-build .wb-fid { color: var(--text-muted); font-size: 0.76rem; }
#dd-which-build .wb-swatch { display: inline-block; width: 10px;
  height: 10px; border-radius: 2px; margin-right: 6px;
  background: var(--wb-b0); }
#dd-which-build .wb-swatch[data-build="1"] { background: var(--wb-b1); }
#dd-which-build .wb-swatch[data-build="2"] { background: var(--wb-b2); }
/* The wide region borrows Build 1's colour at the tint the panel draws it
   in, whatever index its row carries. */
#dd-which-build .wb-swatch.wb-wide { background: var(--wb-b0); opacity: 0.4; }
/* A family is not a build and does not take a build hue: it is drawn in its
   own standout's marker colour, as a hollow ring with a centre dot, and the
   table's swatch says the same thing in 10px. */
#dd-which-build .wb-swatch.wb-fam { background: transparent;
  border: 2px solid var(--wb-mark2); border-radius: 50%; width: 8px;
  height: 8px; }
#dd-which-build .wb-swatch.wb-fam[data-fam-kind="score"] {
  border-color: var(--wb-mark1); }
#dd-which-build .wb-obj { font-size: 0.86rem; margin: 8px 0 0; }
/* A one-view plot box gets a caption where a one-button tab strip would
   have been (round 10). */
#dd-which-build .wb-tabcap { font-size: 0.84rem; font-weight: 600;
  margin: 0 0 6px; }
/* ---- round 9: the answer strip, the tabbed figure and the row expanders */
#dd-which-build .wb-answer { margin: 0 0 12px; padding: 10px 12px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; }
#dd-which-build .wb-criteria-label { font-size: 0.85rem; font-weight: 600;
  margin-right: 8px; }
#dd-which-build .wb-linestatus { font-size: 0.9rem; margin: 8px 0 0;
  font-weight: 600; }
#dd-which-build .wb-tabs { display: flex; flex-wrap: wrap; gap: 4px;
  margin: 0 0 6px; border-bottom: 1px solid var(--border); }
#dd-which-build .wb-tab { background: none; border: 1px solid transparent;
  border-bottom: 0; border-radius: 5px 5px 0 0; padding: 5px 12px;
  font: inherit; font-size: 0.84rem; color: var(--text-muted);
  cursor: pointer; }
#dd-which-build .wb-tab[aria-selected="true"] { color: var(--text);
  font-weight: 600; background: var(--surface-2);
  border-color: var(--border-2); }
#dd-which-build .wb-rowdet { margin: 0; }
#dd-which-build .wb-rowdet > summary { cursor: pointer; font-size: 0.8rem;
  color: var(--text-muted); }
#dd-which-build tr.wb-rowexp > td { border-bottom: 1px solid var(--border);
  padding-bottom: 8px; white-space: normal; }
#dd-which-build .wb-steps { font-size: 0.78rem; margin: 4px 0 8px; }
#dd-which-build .wb-steps td, #dd-which-build .wb-steps th {
  padding: 1px 14px 1px 0; border-bottom: 0; }
#dd-which-build .wb-approx { cursor: help; color: var(--text-muted);
  border-bottom: 1px dotted currentColor; text-decoration: none; }
#dd-which-build .wb-mine { margin: 12px 0; padding: 8px 12px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; }
#dd-which-build .wb-mine .wb-mem-head { margin-top: 0; }
/* "The mirror" (round 11, cut to two sentences 2026-09-22): a paragraph
   under the builds table, not an aside -- it is a reading OF that table and
   is now short enough to read as one. */
#dd-which-build .wb-mirror { margin: 10px 0 0; font-size: 0.86rem; }
#dd-which-build .wb-note-entry { margin: 0 0 10px;
  border-top: 1px solid var(--border); padding-top: 6px; }
#dd-which-build .wb-note-head { margin: 0; font-size: 0.9rem; }
#dd-which-build .wb-note-stat { margin: 1px 0 3px; font-size: 0.8rem;
  color: var(--text-muted); font-variant-numeric: tabular-nums; }
#dd-which-build .wb-note-facts { margin: 0 0 4px; padding-left: 18px;
  font-size: 0.84rem; }
#dd-which-build .wb-advice { margin: 8px 0 0; padding: 6px 10px;
  border-left: 3px solid var(--accent); font-size: 0.86rem; }
#dd-which-build .wb-line-exp, #dd-which-build .wb-regions-exp {
  margin-top: 14px; border-top: 1px solid var(--border); padding-top: 10px; }
#dd-which-build .wb-line-exp > summary,
#dd-which-build .wb-regions-exp > summary { cursor: pointer;
  font-size: .78rem; color: var(--text-muted); letter-spacing: .05em;
  text-transform: uppercase; font-weight: 600; }
#dd-which-build .wb-g-list { font-size: 0.82rem; margin: 6px 0;
  padding-left: 18px; }
#dd-which-build .wb-g-list ul { padding-left: 16px; margin: 2px 0 6px; }
#dd-which-build .wb-more, #dd-which-build .wb-free { color: var(--text-muted); }
#dd-which-build .wb-g-head { font-size: 0.8rem; color: var(--text-muted);
  margin: 6px 0 0; }
#dd-which-build .wb-upset-caption { font-size: 0.82rem;
  color: var(--text-muted); margin: 4px 0 0; }
/* The ONE 3x3 of per-scenario minis (round 9 item 4): this section's grid
   and the Matchup clusters section's grid merged, behind the figure's third
   tab. The [hidden] override is required: a bare `hidden` attribute loses to
   any display rule, so the grid would stay laid out on the other two tabs. */
#dd-which-build .wb-allscen-ctl { display: flex; flex-wrap: wrap; gap: 6px 18px;
  align-items: center; font-size: 0.85rem; }
#dd-which-build .wb-allscen-ctl[hidden] { display: none; }
#dd-which-build .wb-allscen-grid { display: grid;
  grid-template-columns: repeat(3, 1fr); gap: 6px; margin: 8px 0 0; }
#dd-which-build .wb-allscen-grid[hidden] { display: none; }
#dd-which-build .wb-allscen-mini { height: 200px; min-height: 200px; }
@media (max-width: 40rem) {
  #dd-which-build .wb-allscen-grid { grid-template-columns: repeat(2, 1fr); } }
#dd-which-build .wb-mem-head { font-size: .74rem; letter-spacing: .09em;
  text-transform: uppercase; color: var(--text-muted); margin: 10px 0 4px;
  font-weight: 600; }
#dd-which-build .wb-mem { font-size: 0.8rem; max-height: 260px;
  overflow-y: auto; background: var(--surface-2);
  border: 1px solid var(--border-2); border-radius: 6px; padding: 6px 10px; }
/* ---- v5: outside-rate emphasis, paragraphs, standouts ---- */
/* Three nested bands, strongest last, so the rarest guarantee on the page is
   also the loudest run of type on it. wb-o0 is the near-free tail: present,
   readable, and visibly not what the build is buying. */
#dd-which-build .wb-o1 { font-weight: 700; }
#dd-which-build .wb-o2 { font-weight: 700; text-decoration: underline; }
#dd-which-build .wb-o3 { font-weight: 700; text-decoration: underline;
  font-style: italic; }
#dd-which-build .wb-o0 { color: var(--text-muted); opacity: 0.75; }
#dd-which-build .wb-notable { margin: 14px 0 0; padding: 10px 12px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; }
#dd-which-build .wb-notable .wb-mem-head { margin-top: 0; }
#dd-which-build .wb-standout-note { font-size: 0.82rem;
  color: var(--text-muted); margin: 6px 0 0; }
#dd-which-build .wb-mem { font-size: 0.8rem; line-height: 1.5; }
/* ---- round 8 item 4: one plot per ROW, never side by side ----
   Through round 7 the UpSet panel and the section scatter shared a flex row
   (`flex: 1 1 320px` / `flex: 2 1 420px`), so between roughly 700px and
   1100px of section width the pair split into two columns and NEITHER was
   readable (Michael's 2026-09-17 screenshot). There is no viewport at which
   they share a row now: the UpSet is its own full-width block above the
   scatter, the scatter is its own full-width block below it, and the plot's
   legend sits under the plot rather than beside it. */
#dd-which-build .wb-yours { margin: 10px 0 0; padding: 8px 12px;
  background: var(--surface-2); border: 1px solid var(--border-2);
  border-radius: 6px; font-size: 0.82rem; }
#dd-which-build .wb-yours[hidden] { display: none; }
#dd-which-build .wb-yours .wb-mem-head { margin-top: 0; }
#dd-which-build .wb-yours-head { margin: 8px 0 2px; font-weight: 600;
  font-size: 0.82rem; }
#dd-which-build .wb-yours-dot { display: inline-block; width: 9px;
  height: 9px; border-radius: 50%; margin-right: 6px;
  vertical-align: middle; }
#dd-which-build .wb-yours-list { margin: 0 0 6px; padding-left: 20px;
  line-height: 1.5; }
/* 520px, not 400: the set panel's row axis is domain [0, 0.46] of the
   panel, so at 400px its eight rows got 23px each and every one of the
   two-line row labels ("A 0v1 Empoleon box / 665 spreads / 42 guaranteed")
   overlapped its neighbour by 3-4px. Measured in headless Chrome at 1400px
   on the 2026-09-19 shadow preview: seven overlapping pairs at 400px, zero
   at 520px. This is the round-9 reviewer's second unverified finding, and
   it was real. */
#dd-which-build .wb-upset { display: block; width: 100%;
  height: 520px; min-height: 520px; margin: 0 0 6px; }
#dd-which-build .wb-upset[hidden] { display: none; }
#dd-which-build .wb-panel { display: block; width: 100%;
  margin: 10px 0 0; }
"""


# ---------------------------------------------------------------------------
# BUILDS (v4). The section's primary object: 2-3 regions of the IV grid per
# moveset, selected under the reader's Build-criteria preset.
# ---------------------------------------------------------------------------
# Vocabulary added by this block (docs style rule, per document):
#
# - Build: a region of the IV grid a player can aim at -- an intersection of
#   the named sets, at least 50 spreads.
# - Fork: a build with no spread in common with the primary that also
#   guarantees a different set of matchups.
# - Decision cell / decision matchup: a (shield scenario, opponent) pair the
#   IV choice decides -- top-50 opponent, and the whole grid's win rate on it
#   strictly inside 2%-98%.
# - Guaranteed: every spread in the build wins it.
# - Outside rate: how often the spreads OUTSIDE the build win that same cell.
# - Material: a cell no single-stat threshold rule of 100+ spreads wins at
#   more than 95%.
# - Preset: one of the three Build-criteria weightings.

# Reader-facing name per selected role, in selection order.
ROLE_NAME = {'primary': 'Build 1 (primary)',
             'fork': 'Build 2 (fork)',
             'rank1': 'Build 3 (bulk)',
             # Not a build of its own: the region AROUND Build 1, printed
             # under it (2026-09-17 round 5, item 4).
             'wide': 'Build 1 wide'}
# The same names without their role parenthetical, for the paragraphs and
# the collapsed line -- one mapping, so the table and the prose can never
# call one build two things.
ROLE_SHORT = {'primary': 'Build 1', 'fork': 'Build 2', 'rank1': 'Build 3',
              'wide': 'Build 1 wide'}


def role_short(b, i=0):
    return ROLE_SHORT.get(b['role'], f"Build {i + 1}")
# Guarantee rows printed per shield scenario before the "+N more" control.
# Four, not more: three presets x up to three builds x up to nine shield
# scenarios means every extra row is emitted ~80 times on one file, and the
# counts a reader is actually comparing are in the table above the lists.
GUARANTEE_CAP = 4
# A cell the rest of the grid wins at more than this is near-free: the build
# is not what got it. Counted in a trailing sentence rather than listed.
NEAR_FREE = 0.90
# Outside-rate emphasis (2026-09-16 review, item 5). Every guarantee row on
# the page, in the cards and in the standouts block is weighted by how RARE
# the guarantee is -- a cell the rest of the grid wins 92% of the time and a
# cell it wins 10% of the time were one typeface apart, and the second is the
# only one the build is really buying. Bands are inclusive upper bounds,
# strongest first; anything above NEAR_FREE is dimmed instead.
EMPH_BANDS = ((0.10, 'wb-o3'), (0.25, 'wb-o2'), (0.50, 'wb-o1'))
# It sits directly under the lead, BEFORE the paragraphs: the paragraphs use
# the typefaces and print "(outside 10%)" on their own rarest cells, so a key
# under the table below them explained a notation the reader had already met
# (2026-09-16 round-3 review). It also defines both rates the page prints --
# the build's outside rate and the whole grid's rate, which the Standouts
# block and the card use -- because the same three typefaces carry both.
EMPH_KEY = ("Rates: outside N% is the share of the spreads NOT in that build "
            "that win the same matchup anyway; grid N% (the Notable spreads "
            "list and the cards at the top of the page) is the share of all the "
            "spreads on the grid. Weight follows the rate: bold = fewer than "
            "half of them win it; bold and underlined = fewer than a "
            "quarter; bold, underlined and italic = fewer than a tenth; "
            "dim = more than nine in ten win it anyway.")


# The one sentence that says how a build's guarantee list is ordered, and the
# section's first spelling of the term "outside rate" (the glossary marker
# reaches a term only where the page spells it). Round 9 moved it out of every
# build expander -- nine byte-identical copies per file -- to one printing
# under the builds table.
GUARANTEE_SORT_KEY = (
    "Each build's guarantee list is sorted by outside rate: how often the "
    "spreads NOT in that build win the same matchup anyway. The lower the "
    "rate, the rarer the guarantee.")


def emph_class(rate):
    """The emphasis class for one outside rate, or '' for the middle band."""
    if rate is None:
        return ''
    r = float(rate)
    for bar, cls in EMPH_BANDS:
        if r <= bar:
            return cls
    return 'wb-o0' if r > NEAR_FREE else ''


def _pct(x):
    return f"{round(float(x) * 100):.0f}%"


def _fidelity_pct(j):
    """``_pct`` for a rule that is NOT exact: never "100%".

    A fit is only called exact from 0.999 up, so 0.995 <= j < 0.999 used to
    round to "100%" beside nonzero extra / missed counts.
    """
    return f"{min(round(float(j) * 100), 99):.0f}%"


def _fidelity_clause(b):
    """How well the printed description reproduces the member list.

    A SENTENCE in every branch: it renders on a ``<p>`` of its own between
    the steps mini-table and the guarantee list, where round 9's fragments
    ("exactly these spreads") read as a stray caption (2026-09-19 round-10
    review).
    """
    d = b['description']
    what = 'region' if b.get('role') == 'wide' else 'build'
    if d is None:
        return (f"No two- or three-stat rule fits it; the list is the "
                f"{what}.")
    j = float(d['jaccard'])
    if j >= 0.999:
        return 'The rule fits exactly: these spreads and no others.'
    return (f"The rule covers {_fidelity_pct(j)} of the same spreads "
            f"({brief._n(d['n_extra'])} extra, "
            f"{brief._n(d['n_missing'])} missed); the member list is the "
            f"{what}.")


def build_desc(b, steps=True):
    """The build's rule, or the honest "list of N" when none fits.

    ``steps`` prints a staircase's actual steps. A staircase description is
    unusable without them -- that is the 2026-09-16 review's own finding --
    so the TABLE always prints them; the one-line summary prints the RANGE
    instead, because eight "HP 115 -> Def 103.16" pairs in the collapsed
    summary bury the sentence a reader opened the page for, and the bare
    "Def >= d(HP)" the summary used to carry is notation nothing on the page
    defines.
    """
    d = b['description']
    if d is None:
        return f"list of {brief._n(b['size'])} spreads"
    rule = builds.display_rule(d['rule'])
    if d.get('steps'):
        if not steps:
            head = rule.split(' and Def >= d(HP)')[0]
            hps = [h for h, _d, _n, _p in d['steps']]
            defs = [dd for _h, dd, _n, _p in d['steps']]
            # Floor the low end and ceil the high one, so the printed band
            # CONTAINS every step of the staircase. Rounding either end to
            # nearest would print a range that excludes a real step by up to
            # half a hundredth, and the summary is what a reader acts on
            # before opening the table.
            lo = math.floor(min(defs) * 100) / 100
            hi = math.ceil(max(defs) * 100) / 100
            return (f"{head} and Def >= {lo:.2f}-{hi:.2f} depending on HP "
                    f"({min(hps):g}-{max(hps):g}; "
                    f"{brief._n(len(d['steps']))} steps, in the table)")
        # The step's PRINTED decimal (the 4th field), not the raw float:
        # formatting the float rounds half-up, above the true floor, and a
        # reader applying the printed rule then excluded the boundary member
        # of every step (2026-09-16 round-3 review: the printed rule
        # reproduced 57 of the build's 61 spreads).
        pairs = '; '.join(f"HP {h:g} -> Def {builds.thr_text(pr)}"
                          for h, _dd, _n, pr in d['steps'])
        return f"{rule}: {pairs}"
    return rule


# The one set the header's own "Alternative" row is built from. Only a build
# whose region IS that set may call itself "the bulk box": the definite
# article was attached to any Def/HP rectangle, so one page called two
# different boxes "the bulk box" and printed a third number for the header's
# own (2026-09-16 round-3 review).
ALT_SET_NAME = 'S2 alternative rectangle'


def is_bulk_box(b):
    """A build whose rule is a defense floor AND an HP floor, nothing else.

    Item 8(a) of the 2026-09-16 review: "the bulk rectangle" was a name for
    a shape the page never drew, because the section plot's axes are
    stat-product rank and matchups won. It is called the bulk BOX in prose
    from here on, and the stats view draws it as an actual rectangle on the
    Def / HP axes -- the one plane where it is one.
    """
    d = b['description']
    if not d or not d.get('terms'):
        return False
    terms = {ax: op for ax, op, _t in d['terms']}
    return terms == {'def': '>=', 'hp': '>='}


def is_header_bulk_box(b, facts):
    """Is this build's region exactly the rectangle the header names?"""
    alt = (facts or {}).get('alternative') or {}
    return (bool(alt.get('n')) and is_bulk_box(b)
            and list(b.get('sets') or []) == [ALT_SET_NAME])


def header_bulk_rule(facts):
    """That rectangle's thresholds as the HEADER prints them.

    One box, one pair of numbers on the page: the describer's own decimals
    select the same spreads but print differently ("Def >= 120.00" under a
    header row that says "Def >= 120.03"), which reads as two boxes.
    """
    alt = facts['alternative']
    return ' and '.join(
        brief.stat_threshold_str(ax, alt[key_p], alt[key_dp])
        for key_p, key_dp, key_free, ax in (
            ('printed_a', 'dp_a', 'free_a', alt['axes'][0]),
            ('printed_b', 'dp_b', 'free_b', alt['axes'][1]))
        if not alt[key_free])


def rule_is_approx(b):
    """Does the printed rule fail to reproduce its own member list?

    The builds table already says so in its fidelity clause ("99% of the
    same spreads (1 extra, 1 missed)"), but the summary line, the paragraph
    and the card title printed the same rule as if it were exact -- a
    known-wrong number carried on three surfaces and flagged on one
    (2026-09-16 round-3 review).
    """
    d = b['description']
    return bool(d) and bool(d.get('n_extra') or d.get('n_missing'))


def _approx(b, rule):
    """A rule that does not reproduce its own build is printed as "roughly"."""
    return f"roughly {rule}" if rule_is_approx(b) else rule



def build_rule_phrase(b, facts=None):
    """One build's rule as a PARAGRAPH reads it, after "at ".

    The staircase prints its defense BAND and the HP range it spans rather
    than its four steps: the steps are in the table, and a paragraph that
    carries eight "HP 115 -> Def 103.16" pairs buries the sentence.
    """
    d = b['description']
    if d is None:
        return (f"no two- or three-stat rule -- one of {brief._n(b['size'])} "
                f"spreads whose IV box is in the table")
    if d.get('steps'):
        head = builds.stair_atk_head(d)
        hps = [h for h, _d, _n, _p in d['steps']]
        defs = [dd for _h, dd, _n, _p in d['steps']]
        lo = math.floor(min(defs) * 100) / 100
        hi = math.ceil(max(defs) * 100) / 100
        return _approx(b, f"{head} with Def >= {lo:.2f} to {hi:.2f} "
                          f"depending on HP ({min(hps):g}-{max(hps):g})")
    if is_header_bulk_box(b, facts):
        return f"the bulk box, {header_bulk_rule(facts)}"
    rule = _approx(b, builds.display_rule(d['rule']))
    if is_bulk_box(b):
        return f"a Def/HP box, {rule}"
    return rule


def build_summary_phrase(b, facts=None):
    """The same rule inside the collapsed one-line summary's parenthesis."""
    d = b['description']
    if d is None:
        # Not "its IV box is in the table": the box is in the row's own
        # expander, and on Melmetal UL it spans nearly the whole grid
        # (2026-09-19 round-10 review).
        return 'no rule fits it -- the list is the build'
    if is_header_bulk_box(b, facts):
        return f"the bulk box {header_bulk_rule(facts)}"
    if is_bulk_box(b):
        return f"a Def/HP box {_approx(b, builds.display_rule(d['rule']))}"
    return _approx(b, build_desc(b, steps=False))


def build_envelope(b):
    """The IV box a ruleless build lives in, and what else is in that box.

    A build the describers cannot fit is printed as "list of N spreads",
    which is honest and unusable. The envelope gives a reader something to
    aim at WITHOUT selling it as the region: its own sentence says how many
    spreads inside the box are not members.
    """
    env = b.get('iv_envelope')
    if not env:
        return ''
    return (f"all inside attack IV {env['atk'][0]}-{env['atk'][1]}, "
            f"defense IV {env['def'][0]}-{env['def'][1]}, "
            f"HP IV {env['hp'][0]}-{env['hp'][1]}; that box also holds "
            f"{brief._n(env['n_outside'])} "
            f"{brief._noun(env['n_outside'], 'spread')} that "
            f"{'is not a member' if env['n_outside'] == 1 else 'are not members'}")


def _scen_weighted(bl, scen_labels):
    """The scenarios this preset counts, as a printable clause."""
    live = [scen_labels[i] for i, w in enumerate(bl['weights']) if w > 0]
    if len(live) == len(scen_labels):
        return 'all ' + brief._n(len(live)) + ' shield scenarios'
    return ' / '.join(live) + ' shields'


def _flat(bl):
    """Does this preset count every shield scenario the dive baked?"""
    return all(w > 0 for w in bl['weights'])


def _guarantee_phrase(arm_builds, bl, b, article=True):
    """What one build guarantees, in the preset's own terms first.

    The RANKING counts only the scenarios the preset weights, so under a
    narrow preset that count leads and the all-nine count follows as the
    qualifier. Before the 2026-09-16 review the page printed the all-nine
    count in the summary and the table and the WEIGHTED gap in the sentence
    between them, so a reader subtracting the table's columns got a number
    the sentence did not contain. Under the default preset the two counts
    are the same number and only one is printed.
    """
    n_all = arm_builds['n_decision_cells']
    the = 'the ' if article else ''
    if _flat(bl):
        return (f"{brief._n(b['n_guaranteed'])} of {the}{brief._n(n_all)} "
                f"decision matchups")
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    return (f"{brief._n(b['n_guaranteed_weighted'])} of {the}"
            f"{brief._n(bl['n_decision_weighted'])} decision matchups in "
            f"{scens} ({brief._n(b['n_guaranteed'])} of all "
            f"{brief._n(n_all)})")


def _guarantee_short(arm_builds, bl, b, material=False):
    """The same two counts, for a table cell.

    ``material`` attaches the material count to the OVERALL number it is a
    count of: "53 of 87 overall (0 material)" left a reader guessing whether
    the 0 was out of 53 or out of the 29 printed beside it.
    """
    n_all = arm_builds['n_decision_cells']
    mat = (f", {b['n_guaranteed_material']} of them material" if material
           else '')
    if _flat(bl):
        return f"{b['n_guaranteed']} of {n_all}{mat}"
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    return (f"{b['n_guaranteed_weighted']} of {bl['n_decision_weighted']} in "
            f"{scens}; {b['n_guaranteed']} of {n_all} overall{mat}")


def _wins_phrase(bl, b):
    """A most-winning member's count, never without its denominator.

    The member is chosen -- and the section plot's y axis drawn -- on the
    preset's weighted win count, so "378 matchups" on a page whose axis
    reads "of 76" was two scales one paragraph apart.
    """
    mw = b['most_winning_member']
    return f"{mw['wins']} of {mw['denominator']} matchups"


def _wide_keeps(arm_builds, bl, wide, prim, material=False):
    """What the wide region KEEPS of the build it is wide around.

    Never a bare count. The wide region contains every member of the
    primary, so every cell it guarantees is one the primary guarantees too:
    a bare "guarantees 33" printed after a clause that said "guarantees 43"
    read as 33 MORE cells when it is in fact 33 OF those 43 (2026-09-17
    round 6 review). It is also on the preset's own scale, like every other
    count in the same sentence -- the clause used the all-nine number under
    every preset.
    """
    pname = role_short(prim, 0)
    mat = wide['n_guaranteed_material']
    # Attached to the ALL-NINE count it is a count of, inside that number's
    # own bracket -- the rule the builds' paragraphs use. Appended after the
    # bracket it gave a sentence two parentheticals in a row.
    tail = ('none of them material' if not mat
            else f"{brief._n(mat)} of them material")
    if _flat(bl):
        return (f"keeps {brief._n(wide['n_guaranteed'])} of {pname}'s "
                f"{brief._n(prim['n_guaranteed'])} guaranteed matchups"
                + (f" ({tail})" if material else ''))
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    return (f"keeps {brief._n(wide['n_guaranteed_weighted'])} of {pname}'s "
            f"{brief._n(prim['n_guaranteed_weighted'])} guaranteed matchups "
            f"in {scens} ({brief._n(wide['n_guaranteed'])} of its "
            f"{brief._n(prim['n_guaranteed'])} overall"
            + (f", {tail})" if material else ')'))


def _wide_clause(arm_builds, bl):
    """The collapsed line's clause for the wide region, or ''.

    A clause, not a build slot: the summary stays as many builds long as the
    section selected, and says the two things about the wide region a reader
    who never opens the section can act on -- how much of Build 1's
    guarantee survives out to it, and whether it reaches a standout no build
    holds. The standout half is printed only when it DOES reach one: "holds
    neither standout" is a non-finding, and it was the clause the headline
    ended on (2026-09-17 round 5 item 4, corrected by the round 6 reviews).
    """
    wide = (bl or {}).get('wide')
    if not wide or not (bl.get('builds') or []):
        return ''
    out = (f"; {role_short(wide)} ({brief._n(wide['size'])} spreads) "
           f"{_wide_keeps(arm_builds, bl, wide, bl['builds'][0])}")
    outside = [t for t in (bl.get('standouts') or []) if t['in_build'] is None]
    held = [t for t in outside if t.get('in_wide')]
    if held and len(held) == len(outside):
        out += (' and holds both standouts' if len(outside) > 1
                else ' and holds the standout')
    elif held:
        # NAMED, not counted. "holds 1 of the standouts" told a reader who
        # never opens the section that one of two spreads it has not met is
        # in there, and which one is the whole question -- the two standouts
        # are different offers. The IV plus the page's own canonical short
        # name for that standout (CARD_SHORT, the same words the card title,
        # the threat chips and the standouts block lead with), so this line
        # and the block below cannot spell it two ways (2026-09-17 round 7
        # item 4).
        out += ' and holds ' + brief._and_list(
            [standout_short_phrase(t) for t in held])
    return out


def standout_short_phrase(t):
    """'9/6/13 (the highest avg battle score)' -- one standout, named.

    The parenthetical is ``CARD_SHORT`` lower-cased, which is the page's one
    canonical short name per standout; nothing here composes new words.
    """
    kind = CARD_SHORT.get(t['kind'], t['kind'])
    return f"{t['iv'].split('@')[0]} (the {kind[0].lower() + kind[1:]})"


def _negative_bridge(arm_builds, bl, facts):
    """One clause joining a "zero matchups wide" summary to the builds table.

    The v3 negative sentence is about TOTAL wins and stays -- Michael's
    2026-09-16 call. Standing alone beside a builds table that guarantees 29
    of 51 decision matchups it read as a contradiction, so the summary now
    says in one clause that the OTHER question does move.
    """
    if not bl or not bl['builds']:
        return ''
    # Named, in the same voice as the paragraphs and the table below: the
    # clause used to call them "the 55-spread build" and "a disjoint
    # 64-spread build" while every other surface on the page called the same
    # two regions Build 1 and Build 2 (2026-09-16 round-3 review).
    p = bl['builds'][0]
    out = (f" Which matchups you win still moves: {role_short(p, 0)} "
           f"({brief._n(p['size'])} spreads, "
           f"{build_summary_phrase(p, facts)}) guarantees "
           f"{_guarantee_phrase(arm_builds, bl, p)}")
    rest = bl['builds'][1:]
    if rest:
        f = rest[0]
        n = (f['n_guaranteed_weighted'] if not _flat(bl) else f['n_guaranteed'])
        out += (f"; {role_short(f, 1)} ({brief._n(f['size'])} spreads, "
                f"disjoint from it) guarantees {brief._n(n)} others")
    return out + _wide_clause(arm_builds, bl) + '.'


TOP_CELLS = 3
# The block's own heads: the canonical short name first, its qualifier
# after, so the head, the card title and the chip all start with the same
# words (2026-09-17 round 6 review).
STANDOUT_KIND = {
    'wins': 'Most matchups won (all nine shield scenarios)',
    'score': "Highest avg battle score (the scatter's own y axis)",
    'both': ("Most matchups won (all nine shield scenarios) and highest avg "
             "battle score"),
}

# ---------------------------------------------------------------------------
# FAMILIES (round 8 item 1)
# ---------------------------------------------------------------------------
# Vocabulary added here (docs style rule, per document):
#
# - Family: the region grown AROUND a standout -- the spread's own decision
#   wins, minus its rarest ones, until at least MIN_BUILD spreads guarantee
#   every matchup that is left. It is NOT a build: it never enters the
#   lattice, takes no UpSet column, and gets no card. It exists because a
#   standout that sits in no build otherwise leaves the reader with one exact
#   spread and nothing to aim at near it.
#
# Every surface that shows a family carries the same three numbers -- its
# size, what it guarantees, and out of how many -- and the word "family"
# before them, so no surface can be read as offering a fourth build.
FAMILY_NOT_A_BUILD = 'family (not a build)'
# The table row's own tag. ``family_title`` already opens with the word
# "Family" (glossary-hovered at first use), so the row said "family"
# twice: "Family around 7/2/14 -- family (not a build)".
FAMILY_ROW_TAG = '(not a build)'


# ``build_desc`` and ``_fidelity_clause`` read only ``description`` and
# ``size``, both of which a family carries, so the table renders a family's
# staircase through the SAME renderer the builds use rather than a second
# copy of the rule grammar.
def family_title(f):
    """'Family around 7/2/14' -- the one name every surface uses."""
    return f"Family around {f['seed_iv'].split('@')[0]}"


def family_of(bl, t):
    """The family seeded by one standout, or None."""
    fi = t.get('family')
    if fi is None:
        return None
    fams = bl.get('families') or []
    return fams[fi] if fi < len(fams) else None


def family_sentence(bl, t):
    """The standout paragraph's one sentence about its own family.

    Names the family, its rule, its size and what it guarantees -- and
    measures it against the build the standout is nearest, because "54 of
    87" only means something beside the 55 a build guarantees. That
    comparison is the reason the sentence exists: without it a reader cannot
    tell whether the family is a near-miss or a different plan.
    """
    f = family_of(bl, t)
    if f is None:
        return ''
    out = (f"It sits in a family of {brief._n(f['size'])} spreads, "
           f"{f['rule']}, that guarantee "
           f"{brief._n(f['n_guaranteed'])} of the "
           f"{brief._n(f['n_decision_cells'])} decision matchups together")
    near = t['nearest_build']
    if near is not None and near < len(bl['builds']):
        nb = bl['builds'][near]
        gap = f['n_guaranteed'] - nb['n_guaranteed']
        nm = role_short(nb, near)
        if gap == 0:
            out += f" -- level with {nm}'s {brief._n(nb['n_guaranteed'])}"
        elif gap < 0:
            out += (f" -- {brief._n(-gap)} short of {nm}'s "
                    f"{brief._n(nb['n_guaranteed'])}")
        else:
            out += (f" -- {brief._n(gap)} more than {nm}'s "
                    f"{brief._n(nb['n_guaranteed'])}")
    return out + (f"; that is a {FAMILY_NOT_A_BUILD}, and it takes no "
                  f"column in the set panel under Why these regions, and no "
                  f"card.")


def _cell_phrase(r, rate_key='outside_wr', word='outside'):
    """One named cell with its rate, carrying the emphasis class."""
    rate = r[rate_key]
    cls = emph_class(rate)
    body = (f'{_esc(brief.cell_label_with_caveat(r["cell"]))} '
            f'({_esc(word)} {_esc(_pct(rate))})')
    return f'<span class="{cls}">{body}</span>' if cls else body


def _share_cell_phrase(r):
    """One cell this spread wins beyond its build, with BOTH rates.

    The emphasis band is the GRID rate (the page's one emphasis spelling, and
    the rate a single spread has); the member share is what the sentence is
    about, so both are printed -- an emphasis keyed to a number the reader
    cannot see is the failure the emphasis key exists to prevent.
    """
    cls = emph_class(r['grid_wr'])
    body = (f'{_esc(brief.cell_label_with_caveat(r["cell"]))} '
            f'(grid {_esc(_pct(r["grid_wr"]))}; '
            f'{_esc(_pct(r["share"]))} of members)')
    return f'<span class="{cls}">{body}</span>' if cls else body


def _short_cells(rows, n=TOP_CELLS):
    """" (A, B, C and 4 more)" -- plain text, for a card. '' when empty."""
    rows = list(rows or [])
    if not rows:
        return ''
    named = ', '.join(brief.cell_label_with_caveat(r['cell'])
                      for r in rows[:n])
    more = ('' if len(rows) <= n
            else f" and {brief._n(len(rows) - n)} more")
    return f" ({named}{more})"


def _top_cells_html(rows, rate_key='outside_wr', word='outside', n=TOP_CELLS):
    """The rarest few guaranteed cells, in the page's one emphasis spelling."""
    top = sorted(rows, key=lambda r: (r[rate_key], r['rank']))[:n]
    return brief._and_list([_cell_phrase(r, rate_key, word) for r in top])


def _wide_lost_rows(arm_builds, prim, wide):
    """The cells the primary guarantees and the wide region does not."""
    cells = arm_builds['frame']['cells']
    g, wg = prim.get('_g'), wide.get('_g')
    if g is None or wg is None:
        return []
    rows = [{'cell': c['label'], 'rank': c['rank'] or 0,
             'grid_wr': float(c['wr'])}
            for ci, c in enumerate(cells) if g[ci] and not wg[ci]]
    rows.sort(key=lambda r: (r['grid_wr'], r['rank']))
    return rows


def standout_rows(arm_builds, idx):
    """The decision cells ONE spread wins, with the whole grid's rate on each.

    A build's rows carry an OUTSIDE rate -- how often the spreads not in it
    win the same cell -- which is a property of a region and has no meaning
    for a single spread. The honest analogue is the grid's own win rate on
    that cell, which is already on the cell, and the page says which of the
    two it is printing every time it prints one.
    """
    ctx, frame = arm_builds['ctx'], arm_builds['frame']
    won = ctx['win2'][idx]
    return [dict(cell=c['label'], rank=c['rank'] or 0,
                 grid_wr=float(c['wr']))
            for c in frame['cells'] if won[c['k']]]


# The page's name for each reason a spread is on the notable list. The two
# standouts keep the exact headings the round-7 block used (the card titles
# lead with the same words); SP1 and a build's most-winning member are new to
# the list, and each is named by what it IS rather than by the ranking that
# found it.
NOTABLE_ROLE = dict(STANDOUT_KIND)
NOTABLE_ROLE['sp1'] = 'Stat-product rank-1 (SP1)'


def notable_role_name(bl, role):
    """One (kind, build index) pair, in the page's own words."""
    kind, bi = role
    if kind == 'build':
        b = bl['builds'][bi]
        return f"{role_short(b, bi)}'s most-winning member"
    return NOTABLE_ROLE.get(kind, kind)


def notable_role_short(bl, role):
    """The same role, in the page's canonical SHORT name.

    The heading form carries its scope in brackets ("Most matchups won (all
    nine shield scenarios)"), which cannot go inside the variants sentence's
    own parenthesis without nesting one bracket in another.
    """
    kind, bi = role
    if kind == 'build':
        b = bl['builds'][bi]
        return f"{role_short(b, bi)}'s most-winning member"
    if kind == 'sp1':
        return 'SP1'
    return CARD_SHORT.get(kind, NOTABLE_ROLE.get(kind, kind))


def notable_where(bl, t):
    """Which build, wide region, family or none holds this spread.

    One sentence, and it always says something: "in no build" alone was the
    round-7 answer, and the two objects the section has added since -- the
    wide region and the family -- are exactly what a reader who has just been
    told "no build" wants next.
    """
    if t['in_build'] is not None:
        nb = bl['builds'][t['in_build']]
        return (f"It is a member of {_esc(role_short(nb, t['in_build']))}, "
                f"which guarantees {t['n_from_nearest']} of the "
                f"{t['n_own_decision_wins']} decision matchups it wins.")
    where = 'It is in none of the builds'
    wide = bl.get('wide')
    if wide is not None and t.get('in_wide') is not None:
        where += (f", though {_esc(role_short(wide))} holds it"
                  if t['in_wide']
                  else f", and {_esc(role_short(wide))} does not hold it "
                       f"either")
    f = family_of(bl, t)
    if f is not None and f['seed_idx'] != t['idx']:
        where += f", and it sits in the {_esc(family_title(f).lower())}"
    near = t['nearest_build']
    if near is None:
        return where + ', and this moveset has no build to compare it against.'
    nb = bl['builds'][near]
    return (f"{where}. Of the {t['n_own_decision_wins']} decision matchups "
            f"it wins, {_esc(role_short(nb, near))} guarantees "
            f"{t['n_from_nearest']} to every one of its "
            f"{brief._n(nb['size'])} members.")


def notable_variants_sentence(bl, t):
    """The entries that merged into this one, and by how much they differ.

    "7/2/14; 9/6/13, 7/2/12, 10/5/15 and 9/0/14 differ from it by one to
    three matchups" -- the RANGE, not a per-spread list, because the number
    that matters is how small it is. A single variant prints its own count.
    """
    vs = t.get('variants') or []
    if not vs:
        return ''
    # Each variant carries the REASON it was on the list, because that is the
    # part the merge would otherwise delete: 9/6/13 merging into 7/2/14 must
    # not take "the highest avg battle score" off the page with it -- the
    # card set still headlines that spread under that name.
    def _label(v):
        iv = _esc(v['iv'].split('@')[0])
        roles = [notable_role_short(bl, r) for r in v['roles']]
        # The canonical short name VERBATIM. Lower-casing it to fit the
        # sentence turned the page's own term SP1 into "sp1", which is a
        # second spelling of a term the section is careful to have one of.
        return f"{iv} ({_esc(brief._and_list(roles))})" if roles else iv
    ivs = brief._and_list([_label(v) for v in vs])
    diffs = sorted({v['n_diff'] for v in vs})
    verb = 'differs' if len(vs) == 1 else 'differ'
    if diffs[-1] == 0:
        # Identical win sets. "differs from it by 0 decision matchups" is a
        # sentence about a difference that is not there.
        return (f"{ivs} {'wins' if len(vs) == 1 else 'win'} exactly the same "
                f"decision matchups, so this entry is the offer and they are "
                f"spellings of it.")
    if diffs[0] == 0:
        span = f"by up to {brief._n(diffs[-1])} decision matchups"
    elif len(diffs) == 1:
        span = (f"by {brief._n(diffs[0])} decision "
                f"{brief._noun(diffs[0], 'matchup')}")
    else:
        span = (f"by {brief._n(diffs[0])} to {brief._n(diffs[-1])} decision "
                f"matchups")
    return (f"{ivs} {verb} from it {span}, so this entry is the offer and "
            f"they are spellings of it.")


def _plus_cells_html(rows, rate_key='outside_wr', word='outside',
                     n=TOP_CELLS, phrase=None):
    """The rarest ``n`` cells, then a "+N" that reveals the rest in place.

    The page's one click-to-show idiom (``wb-val`` + ``wbMoreRows``), so a
    reader never meets a count of matchups they cannot then see.
    """
    fmt = phrase or (lambda r: _cell_phrase(r, rate_key, word))
    rows = sorted(rows, key=lambda r: (r[rate_key], r['rank']))
    top = rows[:n]
    rest = rows[n:]
    out = brief._and_list([fmt(r) for r in top])
    if not rest:
        return out
    hidden = ''.join(f'<span class="wb-hidcell" hidden>, {fmt(r)}</span>'
                     for r in rest)
    return (out + hidden
            + f', <button type="button" class="wb-val" '
              f'data-reveal="wb-hidcell" '
              f'onclick="if(window.wbMoreRows)wbMoreRows(this)">'
              f'+{len(rest)}</button>')


def notable_paragraph(facts, arm_builds, bl, t):
    """One notable spread in the compact format (proposal s.5 / item 5).

    A stat line and up to three labelled facts. Everything round 8 printed as
    a 330-word paragraph -- the member-share list for the matchups this
    spread wins beyond its nearest build, the "no other spread wins all N"
    sentence, the family it seeds and the merge rationale -- is in the
    entry's own expander, which is where a reader who wants the argument
    goes and a reader scanning the list does not.
    """
    head = _esc(' / '.join(notable_role_name(bl, r) for r in t['roles']))
    iv = _esc(t['iv'].split('@')[0])
    near = t['nearest_build']
    if _flat(bl):
        wins = (f'{t["wins_all"]} of {t["denominator_all"]} over all nine '
                f'shield scenarios')
    else:
        scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
        wins = f'{t["wins_weighted"]} of {t["denominator"]} in {_esc(scens)}'
    # ASCII separators: the module's prose all passes the brief's word gate,
    # which reads the UNESCAPED text, so an HTML entity for a middot reaches
    # it as a non-ASCII character.
    stat = (f'{t["atk"]:.2f} / {t["def"]:.2f} / {int(t["hp"])} | '
            f'CP {t["cp"]} | SP rank {t["sp_rank"]} | '
            f'avg score {t["avg_score"]:.1f} | wins {wins} | '
            f'{t["n_own_decision_wins"]} of '
            f'{arm_builds["n_decision_cells"]} decision matchups')
    if near is not None and t['in_build'] is None:
        # The edge, against the best a REGION can offer: without it the win
        # count is a number with nothing to compare it to.
        _nb = bl['builds'][near]
        stat += (f"; {_esc(role_short(_nb, near))}'s most-winning member "
                 f"wins {_nb['most_winning_member']['wins']}")
    facts_rows = [f'<li><b>in:</b> {notable_where(bl, t)}</li>']
    if t['in_build'] is None and near is not None:
        nb = bl['builds'][near]
        nm = _esc(role_short(nb, near))
        if t.get('beyond_cells'):
            facts_rows.append(
                f'<li><b>vs {nm}:</b> wins '
                f'{brief._n(len(t["beyond_cells"]))} it does not guarantee '
                f'-- ' + _plus_cells_html(t['beyond_cells'], 'grid_wr',
                                          'grid',
                                          phrase=_share_cell_phrase)
                + '</li>')
        if t.get('lost_cells'):
            facts_rows.append(
                f'<li><b>loses:</b> {brief._n(len(t["lost_cells"]))} of the '
                f'{brief._n(nb["n_guaranteed"])} {nm} guarantees -- '
                + _plus_cells_html(t['lost_cells'], 'grid_wr', 'grid')
                + '</li>')
        elif t['n_lost_from_nearest'] == 0:
            facts_rows.append(
                f'<li><b>loses:</b> none of the '
                f'{brief._n(nb["n_guaranteed"])} matchups {nm} '
                f'guarantees</li>')
    else:
        rows = standout_rows(arm_builds, t['idx'])
        if rows:
            # The top three only: this list is every decision matchup the
            # spread wins (60+ for a standout), and a reveal control that
            # unfolded all of them into one line item would be a paragraph
            # again. The count is already on the stat line above it.
            facts_rows.append('<li><b>rarest wins:</b> '
                              + _top_cells_html(rows, 'grid_wr', 'grid')
                              + '</li>')
    detail = []
    if t['in_build'] is None and near is not None:
        nb = bl['builds'][near]
        # (Round 8 printed the same cells a SECOND time here with the share
        # of the build's members that win each. The fact line above carries
        # both rates per cell now, so this block was 2.5 KB of the same list
        # twice -- DRY rule D1's argument applied inside one entry.)
        fam_line = family_sentence(bl, t)
        if fam_line:
            detail.append(f'<p>{fam_line}</p>')
        peers = t.get('n_profile_peers')
        own = t['n_own_decision_wins']
        if peers is not None and own:
            detail.append('<p>' + (
                f"No other spread on this grid wins all {own} of the decision "
                f"matchups it wins." if peers == 0 else
                f"Only {brief._n(peers)} other "
                f"{brief._noun(peers, 'spread')} on this grid "
                f"{'wins' if peers == 1 else 'win'} all {own} of the decision "
                f"matchups it wins.") + '</p>')
    var = notable_variants_sentence(bl, t)
    if var:
        detail.append(f'<p>{var}</p>')
    body = ''
    if detail:
        body = ('<details class="wb-rowdet"><summary>What else is true of '
                f'{iv}</summary>' + ''.join(detail) + '</details>')
    return ('<div class="wb-note-entry">'
            f'<p class="wb-note-head"><b>{iv}</b> -- {head}</p>'
            f'<p class="wb-note-stat">{stat}</p>'
            '<ul class="wb-note-facts">' + ''.join(facts_rows) + '</ul>'
            + body + '</div>')


def _rarity_sentence(facts, arm_builds):
    """How rare ONE exact spread is, from the brief's own encounter model.

    Block-level, not per standout: the count is a property of the grid and
    the acquisition class, so it is the same sentence under every standout
    and printing it twice is two paragraphs of the same caveat.
    """
    ctx = arm_builds['ctx']
    meta = ctx['meta']
    n = ctx['n_iv']
    mask = np.zeros(n, dtype=bool)
    mask[0] = True
    acq = brief.acquisition_class(facts['header']['species'],
                                  facts['header']['shadow'])
    model = brief.catch_model(mask, meta, acq)
    rows = [r for r in model['rows'] if r['n'] is not None]
    if not rows:
        return ''
    counts = ', '.join(f"{brief._n(r['n'])} for a {_pct(r['target'])} chance"
                       for r in rows)
    if acq == 'grunt':
        source = ('Rocket-grunt encounters (this is a shadow, so it cannot '
                  'be traded)')
        caveat = ('the grunt IV floor is not verified here, and the count '
                  'assumes uniform-random IVs over the whole grid')
    elif acq == 'none':
        source = 'Encounters, whatever the source (this species has no wild spawn)'
        caveat = ('the count assumes uniform-random IVs, and the IV floor on '
                  'those sources is not modelled here')
    else:
        source = 'Wild catches'
        caveat = ('the count assumes uniform-random IVs over the whole grid, '
                  'which is a model of a wild encounter and is not verified '
                  'for any other source')
    return (f"{source} needed to meet one named spread out of the "
            f"{brief._n(n)} on this grid: {counts}. Model: {caveat}.")


NOTABLE_HEAD = 'Notable spreads'
NOTABLE_LEAD = (
    "Every single spread this page names, on one list: the spread that wins "
    "the most matchups, the one with the highest avg battle score, SP1, "
    "and each build's most-winning member. Entries whose decision-matchup "
    "wins overlap by {j} or more are merged, because two spreads that win "
    "the same matchups are one offer.").format(j=_pct(builds.NOTABLE_DEDUP_J))


NOTABLE_ADVICE = (
    "If you already have one of these spreads, build it: each is the top of "
    "this grid on the measure that named it. If you are hunting, hunt a "
    "build instead -- see the single-stat line for what changes the score.")
# The same call-out on a page with NO line pointed a reader at a single-stat
# line the strip four inches above had just said does not exist -- and on
# Melmetal GL it said "hunt a build" on the one page whose own verdict is
# "your SP1 already wins the most matchups" (2026-09-19 round-10 review,
# major 4). Three statuses, three call-outs, chosen by the same predicate
# the collapsed summary uses.
NOTABLE_ADVICE_SP1 = (
    "Build stat-product rank-1 (SP1): it already wins the most matchups on "
    "this grid. The builds above change which matchups you win, not how "
    "many of them.")
NOTABLE_ADVICE_NO_LINE = (
    "If you already have one of these spreads, build it: each is the top of "
    "this grid on the measure that named it. If you are hunting, hunt a "
    "build instead.")


def sp1_wins_most(facts):
    """Does stat-product rank-1 win at least as much as anything else?

    ONE predicate: the collapsed summary of a no-line page and the advice
    call-out under the notable list are the same claim about the same page,
    and round 9 had them disagree because only the summary asked.
    """
    gb = facts.get('grid_best') or {}
    r1 = facts.get('rank1') or {}
    if 'total' not in gb or 'total_won' not in r1:
        return False
    return (gb['total'] <= r1['total_won']
            and int(gb.get('n_tied') or 1) == 1)


def notable_advice(facts):
    """The call-out under the notable list, for this page's line status."""
    if facts.get('floor') is not None:
        return NOTABLE_ADVICE
    return NOTABLE_ADVICE_SP1 if sp1_wins_most(facts) else NOTABLE_ADVICE_NO_LINE


def notable_html(facts, arm_builds, preset, all_facts=None):
    """One preset's notable ENTRIES. The list's fixed text is rendered once.

    Round 8 item 2 replaced two blocks with this one -- the section's own
    Standouts block and the dive's composite-score "Top Picks" cards, which
    ranked single spreads by a rule no other surface used and routinely
    disagreed with the section two inches above it. Round 9 (DRY rule D1)
    moved the intro, the advice call-out and the encounter-model sentence
    out of the per-preset block: they are the same bytes under all three
    settings.
    """
    bl = arm_builds['presets'].get(preset)
    if not bl or not bl.get('notable'):
        return ''
    return ''.join(notable_paragraph(facts, arm_builds, bl, t)
                   for t in bl['notable'])


def notable_fixed_html(facts, arm_builds):
    """The notable list's preset-invariant text: the intro, the advice
    call-out and the encounter-model sentence under it."""
    rarity = _rarity_sentence(facts, arm_builds)
    return (f'<p class="wb-mem-head">{_esc(NOTABLE_HEAD)}</p>'
            f'<p class="wb-standout-note">{_esc(NOTABLE_LEAD)}</p>')


def notable_tail_html(facts, arm_builds):
    """The call-out under the list, and the rarity sentence under that."""
    rarity = _rarity_sentence(facts, arm_builds)
    return (f'<p class="wb-advice"><b>What to do with this:</b> '
            f'{_esc(notable_advice(facts))}</p>'
            + (f'<p class="wb-standout-note">{_esc(rarity)}</p>'
               if rarity else ''))


def builds_summary(facts, arm_builds, preset, all_facts=None):
    """THE VERDICT, in one sentence, for one Build criteria setting.

    "[all shields, equal] Build 1 (61 spreads: Atk >= 150.24 + Def/HP
    staircase (4 steps)) guarantees 55 of 87 decision matchups, 38 of them
    under every opponent-IV mode; Build 2 (114: Def >= 101.40 and HP >= 125
    (bulk box)) guarantees 41 and holds stat-product rank-1 (SP1)."

    Printed in exactly two places, from this one string: the collapsed
    ``<summary>`` line and the verdict strip's own second sentence (via the
    payload's per-preset ``summary``, which the browser writes into the
    collapsed line when the setting changes). Round 9 had the strip carry a
    PREAMBLE instead -- how many builds were ranked on what, and where SP1
    sat -- so the only prose statement of the answer was the collapsed line,
    which was 71 words with parentheses inside parentheses (2026-09-19
    round-10 review, major 1).

    The rule is ``rule_cell``'s, the table's own one-clause form; round 9's
    summary spelled a staircase out as a range ("Def >= 97.15-99.63
    depending on HP (119-122; 4 steps, in the table)"). The lead build
    carries BOTH guarantee numbers, which is the one place the two-number
    rule had not reached. The wide region's clause is gone from here: it is
    the wide row of the table, which now prints what it gives up too.

    A page with no line keeps the v3 negative summary, with the setting tag
    in front of it and one bridging clause after it.
    """
    bl = arm_builds['presets'].get(preset)
    if not bl or not bl['builds'] or facts['floor'] is None:
        # A page with no line keeps the v3 negative summary -- Michael's
        # 2026-09-16 call. Its two sentences say what a reader who reads only
        # the summary can do ("your rank-1 already wins more than anything
        # else"), which a builds sentence would displace rather than improve.
        base = summary_sentence(facts, all_facts)
        if not bl:
            return base
        return (f"[{builds.PRESET_TAG[preset]}] " + base
                + _negative_bridge(arm_builds, bl, facts))
    clauses = []
    holder = None
    n_all = arm_builds['n_decision_cells']
    for i, b in enumerate(bl['builds']):
        if b['rank1_in']:
            holder = i
        if i == 0:
            # The first clause carries the denominator (and, under a narrow
            # preset, both scales); the rest carry the count alone. Printing
            # "of 87 decision matchups" three times is the sentence a reader
            # gives up on halfway through.
            got = _guarantee_phrase(arm_builds, bl, b, article=False)
            hon = b['honesty']
            if hon['n_modes'] > 1:
                got += (f", {brief._n(hon['n_guaranteed_all_modes'])} of "
                        f"them under every opponent-IV mode")
        elif _flat(bl):
            got = brief._n(b['n_guaranteed'])
        else:
            got = (f"{brief._n(b['n_guaranteed_weighted'])} of those "
                   f"({brief._n(b['n_guaranteed'])} of all "
                   f"{brief._n(n_all)})")
        size = (f"{brief._n(b['size'])} spreads" if i == 0
                else brief._n(b['size']))
        clauses.append(f"{role_short(b, i)} ({size}: "
                       f"{rule_cell(b, facts)}) guarantees {got}")
    if holder is not None:
        clauses[holder] += ' and holds stat-product rank-1 (SP1)'
    out = f"[{builds.PRESET_TAG[preset]}] " + '; '.join(clauses)
    if holder is None:
        out += '; stat-product rank-1 (SP1) is in none of them'
    return out + '.'


# Titled by what the card SHOWS. "Highest battle score" printed no score
# and "Most wins" printed no win count, so the two standout cards carried
# the same "wins 62 of 87 decision matchups" line and nothing told them
# apart (2026-09-16 round-3 review).
# One canonical short name per standout, and every surface leads with it:
# the section head, the card title, the threat chips, the scatter overlay and
# the stealable bullets. Round 5 shipped three spellings each ("Highest Avg
# Battle Score (the scatter's own y axis)" / "Highest average battle score" /
# "Highest battle score"), the shortest of which dropped the word that says
# it is an AVERAGE (2026-09-17 round 6 review).
CARD_TITLE_SCORE = 'Highest avg battle score'
CARD_TITLE_WINS = 'Most matchups won (outside the builds)'
CARD_TITLE_BOTH = 'Most matchups won and highest avg battle score'
# What a build's card adds to its title when that build's most-winning
# member is ALSO a standout: the dedup dropped the standout card silently,
# so the card set lost a role the page had named.
# The SHORT form of each standout's card title, for surfaces that name a
# spread beside its IVs rather than above a block of prose: the scatter's
# chips in "Threats where your build choice matters". A build's short form is
# ``role_short`` ("Build 1"); these are the two that are not builds.
CARD_SHORT = {
    'score': 'Highest avg battle score',
    'wins': 'Most matchups won',
    'both': 'Most matchups won and highest avg battle score',
}
CARD_ALSO = {
    'both': 'also the highest avg battle score and the most matchups won',
    'score': 'also the highest avg battle score',
    'wins': 'also the most matchups won',
}


def card_title_rule(b, facts=None):
    """The build's rule, short enough to sit beside its name on a card."""
    d = b['description']
    if d is None:
        return f"{brief._n(b['size'])} spreads, no rule fits"
    if d.get('steps'):
        return _approx(b, f"{builds.stair_atk_head(d)} + Def/HP steps")
    if is_header_bulk_box(b, facts):
        return header_bulk_rule(facts)
    return _approx(b, builds.display_rule(d['rule']))


def card_specs(facts, arm_builds, preset=None):
    """The dive card's spreads, taken from the builds.

    One card per named build, showing that build's most-winning member;
    then the spread with the highest Avg Battle Score (the scatter's own y
    axis at its maximum); then, only when it belongs to no build, the
    spread that wins the most matchups. This retires the three POLES the
    card used to headline ("MATCHUP HUNTER", "MAX BULK") -- they were
    selected by a stat-extreme rule that no other surface on the page uses,
    so the card and the section named different spreads for different
    reasons (2026-09-16 review item 6).

    Computed under the page's DEFAULT Build criteria preset: the card is
    static HTML at the top of the page and does not follow the knob, and a
    card that silently meant a different preset than the one the section is
    showing would be worse than one that says which preset it is.

    Every spec carries a ``short`` name as well as its ``title``: the title
    heads a card, the short form labels one chip beside an IV spread in the
    dive's threat rows, where the rule would not fit.

    Returns ``[]`` when the arm has no builds, which is the signal to the
    renderer to fall back to the composite-score top picks.
    """
    if not arm_builds or not arm_builds.get('presets'):
        return []
    key = preset or (builds.PRESET_FLAT
                     if builds.PRESET_FLAT in arm_builds['presets']
                     else next(iter(arm_builds['presets'])))
    bl = arm_builds['presets'].get(key)
    if not bl or not bl['builds']:
        return []
    n_all = arm_builds['n_decision_cells']
    out, seen = [], {}

    def _add(spec):
        iv = tuple(spec['iv'])
        if iv in seen:
            return
        seen[iv] = spec
        out.append(spec)

    def _also(iv, kind):
        """Name the standout role on the card that already holds its spread."""
        spec = seen.get(tuple(iv))
        if spec and CARD_ALSO.get(kind):
            spec['title'] = f"{spec['title']} ({CARD_ALSO[kind]})"

    for i, b in enumerate(bl['builds']):
        mw = b['most_winning_member']
        _add({
            'iv': [int(x) for x in mw['iv'].split('@')[0].split('/')],
            'title': f"{role_short(b, i)}: {card_title_rule(b, facts)}",
            'short': role_short(b, i),
            'guarantee': (
                f"guarantees "
                f"{_guarantee_phrase(arm_builds, bl, b, article=False)} "
                f"({role_short(b, i)}); this is that build's most-winning "
                f"member, {mw['wins']} of {mw['denominator']}"),
            'cells': [{'text': brief.cell_label_with_caveat(
                           f"{r['cell']} (rank {r['rank']})"),
                       'rate': float(r['outside_wr']), 'word': 'outside'}
                      for r in b['guaranteed'][:TOP_CELLS]],
        })
    # Highest battle score first among the standouts, which is the order
    # Michael's card set names them in; the standouts BLOCK leads with the
    # most-winning spread, which is the order that block's own sentence
    # ("a single exceptional spread can out-win every build") argues in.
    order = {'both': 0, 'score': 1, 'wins': 2}
    for t in sorted(bl.get('standouts') or [],
                    key=lambda x: order.get(x['kind'], 9)):
        rows = sorted(standout_rows(arm_builds, t['idx']),
                      key=lambda r: (r['grid_wr'], r['rank']))
        near = t['nearest_build']
        own, got = t['n_own_decision_wins'], t['n_from_nearest']
        iv = [int(x) for x in t['iv'].split('@')[0].split('/')]
        if t['in_build'] is not None:
            nb = bl['builds'][t['in_build']]
            where = (f"it is in {role_short(nb, t['in_build'])}, which "
                     f"guarantees {got} of them")
        elif near is not None:
            nb = bl['builds'][near]
            nm = role_short(nb, near)
            # The same two lists the standouts block prints, in the short
            # form a card has room for: the first three of each (rarest
            # first) and a count for the rest (2026-09-17 round 5, item 3).
            wide = bl.get('wide')
            wide_clause = ''
            if wide is not None and t.get('in_wide') is not None:
                wide_clause = (f" ({role_short(wide)} "
                               f"{'holds' if t['in_wide'] else 'does not hold'}"
                               f" it)")
            where = (f"it is in none of the builds{wide_clause}; {nm} "
                     f"guarantees {got} of "
                     f"those to all {brief._n(nb['size'])} of its members. "
                     f"It wins {own - got} {nm} does not guarantee"
                     f"{_short_cells(t.get('beyond_cells'))} and loses "
                     f"{t['n_lost_from_nearest']} {nm} guarantees"
                     f"{_short_cells(t.get('lost_cells'))}")
        else:
            where = 'it is in none of the builds'
        if t['kind'] == 'wins' and t['in_build'] is not None:
            # A most-winning spread INSIDE a build is already on that
            # build's card, or is one of its members; it does not need a
            # card of its own titled "outside the builds". It does need its
            # role named on the card that holds it.
            _also(iv, t['kind'])
            continue
        title = {'score': CARD_TITLE_SCORE, 'wins': CARD_TITLE_WINS,
                 'both': CARD_TITLE_BOTH}[t['kind']]
        _also(iv, t['kind'])
        score = (f"Avg Battle Score {t['avg_score']:.1f} (the main "
                 f"scatter's y axis); " if t['kind'] != 'wins' else '')
        wins = f"wins {t['wins_all']} of {t['denominator_all']} matchups"
        if t['kind'] != 'score':
            wins += ', the most of any spread on this grid'
        _add({
            'iv': iv,
            'title': title,
            'short': CARD_SHORT.get(t['kind'], title),
            'guarantee': (f"{score}{wins}, and {own} of {n_all} decision "
                          f"matchups; {where}"),
            'cells': [{'text': brief.cell_label_with_caveat(
                           f"{r['cell']} (rank {r['rank']})"),
                       'rate': float(r['grid_wr']), 'word': 'grid'}
                      for r in rows[:TOP_CELLS]],
        })
    return out


# RETIRED 2026-09-17 (round 8 item 2): ``card_build_membership``, the
# {iv string: build name} map over every member of every build. Its one
# reader was the composite-score "Top Picks" cards' membership label, and
# those cards are gone -- the Notable spreads block prints where each spread
# it names sits, straight off the same masks, for the spreads the section
# itself chose. The measurements the map's test pinned (61 + 114 members and
# 583 wide-only spreads on Shadow Sableye arm 0) are pinned by the wide
# region's own tests.

def builds_lead(facts, arm_builds, preset, all_facts=None):
    """The sentence under the section's own lead: which preset, what it does."""
    bl = arm_builds['presets'].get(preset)
    if not bl:
        return ''
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    n = len(bl['builds'])
    n_all = arm_builds['n_decision_cells']
    out = ''
    if facts['floor'] is None:
        # The negative page's headline and summary are about TOTAL wins,
        # which the IV choice barely moves here. The builds table answers a
        # different question and moves a lot; without this the two sit on one
        # screen contradicting each other (2026-09-16 review).
        out += ("This moveset has no single-stat line: the summary and "
                "headline above are about how many matchups a spread wins "
                "in total, which the IV choice barely moves here. The "
                "builds below answer the other question -- which matchups "
                "every spread in a region is guaranteed to win -- and that "
                "one does move. A build is chosen for that guarantee, so "
                "its box need not be the rectangle the headline names. ")
    out += (f"Build criteria setting: {builds.PRESET_LABEL[preset]} -- the builds "
            f"below are selected and ranked by what they guarantee in "
            f"{scens}. {brief._n(n)} "
            f"{brief._noun(n, 'build')} for this moveset, out of "
            f"{brief._n(n_all)} decision matchups "
            f"({brief._n(arm_builds['n_material_cells'])} of them material)")
    if not _flat(bl):
        out += (f"; {brief._n(bl['n_decision_weighted'])} of those sit in "
                f"{scens}, and that is the count the ranking uses")
    out += '.'
    tie = bl.get('top_tie')
    if tie:
        if tie['by'] == 'material':
            how = ('Build 1 is the one of them that guarantees the most '
                   'material matchups')
        else:
            how = (f"Build 1 is the largest of them "
                   f"({brief._n(tie['size'])} spreads)")
        out += (f" {brief._n(tie['n'])} candidate regions tie at "
                f"{brief._n(tie['weighted'])} guaranteed "
                f"{brief._noun(tie['weighted'], 'matchup')} in {scens}; "
                f"{how}.")
    if arm_builds.get('presets_identical'):
        out += (' The Build criteria setting does not change which builds '
                'this moveset gets.')
    # The one place the section spells the term out. Everything below -- the
    # paragraphs, the table's own column, the standouts -- writes SP1, which
    # is a name a reader meets a dozen times in one block (2026-09-17 round 5,
    # item 2). The collapsed summary line above the section defines it again,
    # because a reader who never opens the section sees only that line.
    out += (' Stat-product rank-1 (SP1) is the spread with the largest '
            'attack x defense x HP on this grid; it is written SP1 below.')
    return out


def objectives_line(arm_builds, preset):
    """The two objectives, printed only when they disagree.

    Both numbers carry their scope. The win gap is over the preset's
    weighted win count (the section plot's y axis, and the count the
    most-winning members were picked on); the cell gap is over the
    preset-weighted guaranteed-cell count, with the all-nine pair in
    brackets so it reconciles with the table above.
    """
    bl = arm_builds['presets'].get(preset)
    if not bl or not bl['builds']:
        return ''
    obj = bl['objectives'] or {}
    if not obj.get('split'):
        return ''
    by_cells = next(b for b in bl['builds']
                    if b['combo'] == obj['best_cells_build'])
    by_wins = next(b for b in bl['builds']
                   if b['combo'] == obj['best_wins_build'])
    win_gap = int(obj['win_gap'])
    cell_gap = int(obj['cell_gap'] if not _flat(bl) else obj['cell_gap_all'])
    if win_gap <= 0 or cell_gap <= 0:
        # The two objectives name different builds but neither gap is
        # positive: a tie broken on material or size. "Wins 0 more matchups"
        # is a sentence about nothing.
        return ''
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    scope = 'overall' if _flat(bl) else f"in {scens}"
    out = (f"The two objectives disagree here: "
           f"{ROLE_NAME.get(by_wins['role'], by_wins['role'])}'s "
           f"most-winning spread "
           f"{by_wins['most_winning_member']['iv']} wins "
           f"{brief._n(win_gap)} more "
           f"{brief._noun(win_gap, 'matchup')} {scope} "
           f"({by_wins['most_winning_member']['wins']} against "
           f"{by_cells['most_winning_member']['wins']}, of "
           f"{by_wins['most_winning_member']['denominator']}), while "
           f"{ROLE_NAME.get(by_cells['role'], by_cells['role'])} guarantees "
           f"{brief._n(cell_gap)} more")
    if _flat(bl):
        out += (f" of the {brief._n(arm_builds['n_decision_cells'])} decision "
                f"matchups ({by_cells['n_guaranteed']} against "
                f"{by_wins['n_guaranteed']}).")
    else:
        out += (f" of the {brief._n(bl['n_decision_weighted'])} decision "
                f"matchups in {scens} "
                f"({by_cells['n_guaranteed_weighted']} against "
                f"{by_wins['n_guaranteed_weighted']}; "
                f"{by_cells['n_guaranteed']} against "
                f"{by_wins['n_guaranteed']} over all "
                f"{arm_builds['n_decision_cells']}).")
    return out


WEIGHTING_NOTE = (
    "The shield weighting above is the page's Build criteria setting. The "
    "tables list cells per shield scenario whatever the setting is; the "
    "setting changes which of them the ranking counts, so under a setting "
    "that counts fewer than all nine every count is printed twice -- in the "
    "counted scenarios first, then over all nine.")


_TAGS = re.compile(r'<[^>]+>')


def gate_text(html_fragment):
    """The reader-visible text of a fragment this module authored.

    The paragraphs and the standouts block carry markup (the build name is
    bold; a guaranteed cell carries its outside-rate emphasis class), and
    the brief's word gates read STRINGS. They are gated on exactly what a
    reader sees, so no banned word can enter the page inside an attribute-
    free run of prose just because it sat next to a tag.
    """
    txt = _TAGS.sub('', html_fragment)
    return _html.unescape(txt)


def builds_prose(facts, arm_builds, all_facts=None):
    """Every preset's authored sentences, for the payload.

    Authored HERE, not in the browser: these are the section's reader-facing
    prose, and the whole module's rule is that prose passes the brief's word
    gates before it reaches a page. :func:`prepare` gates exactly this dict.
    """
    out = {}
    for key in arm_builds['presets']:
        out[key] = {
            'summary': builds_summary(facts, arm_builds, key, all_facts),
            'lead': builds_lead(facts, arm_builds, key, all_facts),
            'objectives_line': objectives_line(arm_builds, key),
        }
    return out


def _g_row_html(r, n_modes, hidden=False, free=False):
    """One guaranteed cell. Visible and revealed rows share this spelling.

    ``free`` marks a near-free row -- one the spreads outside the build win
    over NEAR_FREE of the time anyway. Those ship hidden behind their own
    control (item 4) and under their own class, so the two reveals in one
    scenario group do not fire each other.
    """
    flags = []
    if r['material']:
        flags.append('material')
    # Only the SHORTFALL is printed: "holds in 3 of 3 opponent-IV modes" on
    # every one of a few hundred rows is the page's single biggest run of
    # bytes and its least informative words. The count of rows that hold
    # everywhere is in the table above.
    if r['modes_ok'] < n_modes:
        flags.append(f"holds in {r['modes_ok']} of {n_modes} "
                     f"opponent-IV modes")
    tail = ('; ' + '; '.join(flags)) if flags else ''
    cls = [emph_class(r['outside_wr'])]
    if hidden:
        cls.append('wb-hidfree' if free else 'wb-hid')
    cls = ' '.join(c for c in cls if c)
    attrs = (f' class="{cls}"' if cls else '') + (' hidden' if hidden else '')
    return (f'<li{attrs}>{_esc(brief.cell_label_with_caveat(r["cell"]))} '
            f'(rank {r["rank"]}) -- outside '
            f'{_esc(_pct(r["outside_wr"]))}{_esc(tail)}</li>')


def _guarantee_rows_html(arm_builds, b):
    """One build's guaranteed cells, grouped by shield scenario.

    Sorted by OUTSIDE RATE ascending inside each group -- the guarantee the
    rest of the grid is least likely to hand a reader anyway reads first --
    capped, with the near-free tail counted rather than listed.
    """
    n_modes = b['honesty']['n_modes']
    parts = []
    by_scen = b['guaranteed_by_scenario']
    # Round 9 (DRY rule D1): the "sorted by outside rate" key used to be
    # printed here, once per build per preset -- up to nine byte-identical
    # copies on one file. It is GUARANTEE_SORT_KEY now, printed once under
    # the table, where it also carries the section's first use of the term.
    for scen in arm_builds['ctx']['scen_labels']:
        rows = by_scen.get(scen)
        if not rows:
            continue
        listed = [r for r in rows if r['outside_wr'] <= NEAR_FREE]
        free = len(rows) - len(listed)
        items = [_g_row_html(r, n_modes) for r in listed[:GUARANTEE_CAP]]
        rest = listed[len(items):]
        if rest:
            # A dead "+N more" leaves the full guarantee list unreachable,
            # which is the affordance half of the pre-dive grid. The rows are
            # already computed, so they ship HIDDEN and the control reveals
            # them rather than promising rows that do not exist.
            items.append(f'<li class="wb-more"><button type="button" '
                         f'class="wb-val" data-reveal="wb-hid" '
                         f'onclick="if(window.wbMoreRows)'
                         f'wbMoreRows(this)">Show {len(rest)} more in '
                         f'{_esc(scen)}</button></li>')
            for r in rest:
                items.append(_g_row_html(r, n_modes, hidden=True))
        tail = ''
        if free:
            # Click-to-show, not a bare count (2026-09-16 review, item 4).
            # The rows exist either way; a sentence that names them and then
            # does not let a reader see them is the affordance half of the
            # pre-dive grid all over again. They stay dim when revealed --
            # the emphasis class says what they are.
            hidden_free = [_g_row_html(r, n_modes, hidden=True, free=True)
                           for r in rows if r['outside_wr'] > NEAR_FREE]
            tail = (f'<li class="wb-free"><button type="button" '
                    f'class="wb-val" data-reveal="wb-hidfree" '
                    f'onclick="if(window.wbMoreRows)wbMoreRows(this)">'
                    f'{brief._n(free)} more near-free (outside over '
                    f'{_esc(_pct(NEAR_FREE))}): show '
                    f'{"it" if free == 1 else "them"}</button></li>'
                    + ''.join(hidden_free))
        parts.append(f'<li class="wb-sgroup"><b>{_esc(scen)}</b> '
                     f'({len(rows)})<ul>' + ''.join(items) + tail + '</ul></li>')
    if not parts:
        return '<p>No decision matchup is guaranteed by every member.</p>'
    return '<ul class="wb-g-list">' + ''.join(parts) + '</ul>'


def _gives_up_text(b):
    if not b['gives_up']:
        # Only ever true when it IS true: the wide region's ``others``
        # used to be [], so this positive claim printed for a region
        # whose guarantees are a strict subset of Build 1's
        # (deep_dive_builds.run_preset; round-10 review, major 1).
        return 'nothing the other builds guarantee'
    # Two named, no ranks: the column leads with the COUNT, which is the
    # number a reader compares between rows, and the whole list with its
    # ranks is one row expander away. Round 9 printed three names each with
    # "(rank N)", which wrapped to 13 lines at 900 px and made this the
    # tallest column in the table (2026-09-19 round-10 review).
    names = [brief.cell_label_with_caveat(r['cell'])
             for r in b['gives_up'][:2]]
    tail = ('' if len(b['gives_up']) <= 2
            else f", +{len(b['gives_up']) - 2} more")
    return f"{len(b['gives_up'])}: " + ', '.join(names) + tail


# ---------------------------------------------------------------------------
# Round 9: the verdict strip, the table, the collection block and the figure
# ---------------------------------------------------------------------------
# The 2026-09-19 communication review (reports/gopvpsim-wotb-scicomm-2026-09-19)
# found that the two controls re-keying this section -- Build criteria and
# Check my collection -- both live BELOW it, so a reader inside the section
# cannot see the knob every number here follows. Michael's decision: the main
# control strip keeps both, and the section gets a MIRROR of the knob and an
# entry point to the collection panel. One setter (``wbSetPreset``), one
# loader (``loadCollection``), two handles.

MIRROR_LABEL = 'Build criteria'
MIRROR_NOTE = ('the same control as the one in the scatter strip below; '
               'either handle moves both')


def criteria_mirror_html(live_presets):
    """The section's own Build criteria handle.

    Same ``onchange`` as the strip's (``scripts/deep_dive._build_criteria_select``)
    and the same option list, so the two are one control with two handles; the
    URL hash stays the single source of truth and ``wbSetPreset`` writes both.
    """
    if not live_presets:
        return ''
    opts = ''.join(
        f'<option value="{_esc(key)}">{_esc(label)}</option>'
        for key, label, _scens, _tag in builds.PRESETS if key in live_presets)
    return ('<label class="wb-criteria-label">'
            f'{_esc(MIRROR_LABEL)}: '
            '<select class="wb-criteria" '
            'onchange="wbSetPreset(this.value)">' + opts + '</select></label>'
            f'<span class="wb-fid">{_esc(MIRROR_NOTE)}</span>')


def verdict_who(facts):
    """Sentence 1 of the strip: which Pokemon, on which moveset.

    Species + moveset cannot vary with the Build criteria setting, so it is
    emitted ONCE, outside the per-setting loop (DRY rule D1). Round 9 shipped
    it inside the loop, three byte-identical times per file (2026-09-19
    round-10 review, major 3).
    """
    who = brief.focal_name(facts['header'])
    return f"{who} running {display_moveset(facts['header']['arm_label'])}."


NO_LINE_STATUS = 'No single-stat line on this moveset.'


def line_status_sentence(facts):
    """The single-stat line, in ONE sentence.

    The v3 five-row strip and the headline paragraphs it summarises are in the
    "The single-stat line" expander at the foot of the section; this is what a
    reader who never opens it gets.

    Nothing in it varies with the Build criteria setting -- the line is a
    property of the moveset, not of which shield scenarios the ranking counts
    -- so it renders ONCE (DRY rule D1). Round 9 took a ``preset`` it looked
    up and never used, and printed the sentence three times (2026-09-19
    round-10 review, major 3).
    """
    fl = facts.get('floor')
    if fl is None:
        return NO_LINE_STATUS
    axis = brief.AXIS_WORD[fl['axis']]
    axis = axis if axis == 'HP' else axis.capitalize()
    cell = brief.cell_label_with_caveat((fl.get('cell') or '').strip())
    # ``_axis_value``, not ``printed_value``: the latter adds the proven
    # selector in parentheses ("123.42 (123.419)"), which is the headline's
    # own precision note and reads as a typo in a one-sentence verdict
    # (2026-09-19 round-10 review).
    out = f"Single-stat line: {axis} >= {_axis_value(fl)}"
    if cell:
        out += f" decides {cell}"
    out += '.'
    gap = _sp1_gap(facts)
    if gap is not None:
        out += (f" SP1 is {brief.fmt(gap)} short." if gap > 0
                else ' SP1 clears it.')
    return out


def _sp1_gap(facts):
    """How far stat-product rank-1 sits below the line, or None.

    THE SAME NUMBER the v3 five-row strip and the headline print, because it
    is the same computation: ``stage11_rank1`` subtracts SP1's stat from the
    line's full-precision ``T`` once, and both sentences format that. Round 9
    re-derived it here from ``fl['printed']``, the 2-dp value the headline
    SPEAKS, so the one-sentence strip said "6.34 short" one click above a
    strip row saying "6.35 attack short" (2026-09-19 round-10 review,
    major 2).
    """
    if facts.get('floor') is None:
        return None
    r1 = facts.get('rank1') or {}
    gap = r1.get('shortfall')
    return None if gap is None else float(gap)


# ---- the builds table (proposal s.3) --------------------------------------
# Seven columns, one clause per cell, and ONE expander per row carrying
# everything the round-8 table printed inline: the staircase steps as a
# two-column mini-table, the IV envelope, the fidelity sentence, the
# scenario-grouped guarantee list, the member list and "Compare these".
# Round 8's "What it is" column was 32-53 words per row and made the table
# 2,180 px tall at 900 px; the rule alone is one line at every width.

RULE_APPROX_GLYPH = '~'
GIVES_UP_HOVER = ('guaranteed by another build on this table, not by this '
                  'one')
# "outside N%" is first used in this column, and the key that defines it
# is printed BELOW the table (2026-09-19 round-10 review). The sentence is
# the registry's, not a second one typed here (DRY rule D2).
RAREST_HOVER = glossary.definition('outside rate')
# Why a region that guarantees MORE than Build 1 is not Build 1. The
# round-9 hover explained only the missing robustness count, which left
# the reader's own question ("57 beats 55 -- why isn't this the answer?")
# unanswered beside the two numbers that raise it (2026-09-19 round-10
# review, major 3).
FAMILY_GUARANTEE_HOVER = (
    'not comparable with a build\'s count: this region was grown greedily '
    'around its own seed spread rather than cut from the named thresholds '
    'the builds come from, and it is counted at PvPoke-default opponent '
    'IVs only, with no robustness count of its own')
STEPS_HEAD = 'Defense floor at that HP and above'


def rule_cell(b, facts=None):
    """Column 2: the rule, one clause, no steps and never ``d(HP)``.

    A staircase reads "Atk >= 150.24 + Def/HP staircase (4 steps)"; the steps
    themselves are the mini-table in the row expander. An approximate rule
    carries a ``~`` whose hover says how approximate.
    """
    d = b['description']
    if d is None:
        return (f"no two- or three-stat rule fits; "
                f"{brief._n(b['size'])} spreads by list")
    if d.get('steps'):
        rule = (f"{builds.stair_atk_head(d)} + Def/HP staircase "
                f"({brief._n(len(d['steps']))} "
                f"{brief._noun(len(d['steps']), 'step')})")
    elif is_header_bulk_box(b, facts):
        rule = f"{header_bulk_rule(facts)} (bulk box)"
    elif is_bulk_box(b):
        rule = f"{builds.display_rule(d['rule'])} (bulk box)"
    else:
        rule = builds.display_rule(d['rule'])
    return rule


def rule_cell_html(b, facts=None):
    rule = _esc(rule_cell(b, facts))
    if not rule_is_approx(b):
        return rule
    d = b['description']
    title = (f"{_fidelity_pct(d['jaccard'])} of the same spreads "
             f"({brief._n(d['n_extra'])} extra, "
             f"{brief._n(d['n_missing'])} missed)")
    return (f'<abbr class="wb-approx" title="{_esc(title)}">'
            f'{RULE_APPROX_GLYPH}</abbr> {rule}')


def guarantee_cell(arm_builds, bl, b):
    """Column 4, with BOTH confidence levels in the same cell.

    The round-8 table printed "guarantees 55" in one place and "38 holding in
    all 4 opponent-IV modes" in the fine print of another -- the same fact at
    two confidence levels, a screen apart (2026-09-19 review, s.6).
    """
    out = _guarantee_short(arm_builds, bl, b, material=True)
    hon = b['honesty']
    if hon['n_modes'] > 1:
        out += (f"; {hon['n_guaranteed_all_modes']} hold under every "
                f"opponent-IV mode")
    return out


def rarest_win_cell(b):
    """Column 5: the single rarest guarantee, with its outside rate."""
    rows = []
    for scen_rows in (b.get('guaranteed_by_scenario') or {}).values():
        rows.extend(scen_rows)
    if not rows:
        return '--'
    r = min(rows, key=lambda r: (r['outside_wr'], r['rank']))
    return _cell_phrase(r)


def _steps_table_html(b):
    """A staircase's steps as a two-column mini-table (HP -> Def floor)."""
    d = b['description']
    if not d or not d.get('steps'):
        return ''
    rows = ''.join(f'<tr><td>{h:g}</td><td>{builds.thr_text(pr)}</td></tr>'
                   for h, _dd, _n, pr in d['steps'])
    return ('<table class="wb-steps"><tr><th>HP</th>'
            f'<th>{_esc(STEPS_HEAD)}</th></tr>' + rows + '</table>')


def build_row_expander(arm_builds, bl, b, i, preset, facts=None, wide=False,
                       family=None):
    """ONE per table row: everything the round-8 table and its separate
    per-build ``<details>`` carried, in the row it belongs to.

    This is the only expander builder in the module (DRY rule D2): the wide
    region and the families come through it too, with the parts they do not
    have left out rather than a second renderer written for them.
    """
    parts = []
    if family is not None:
        parts.append(_steps_table_html(family))
        parts.append(f'<p class="wb-fid">{_esc(_fidelity_clause(family))}</p>')
        seed = family['seed_iv'].split('@')[0]
        parts.append(
            f'<p>The region grown around {_esc(seed)} until '
            f'{brief._n(builds.MIN_BUILD)} spreads guarantee every matchup '
            f'left in it. It takes no column in the set panel under Why '
            f'these regions, and no card.</p>')
        return ('<tr class="wb-rowexp"><td colspan="7">'
                '<details class="wb-rowdet"><summary>Steps and fidelity'
                '</summary>' + ''.join(parts) + '</details></td></tr>')
    parts.append(_steps_table_html(b))
    env = build_envelope(b) if b['description'] is None else ''
    if env:
        parts.append(f'<p class="wb-fid">{_esc(env)}</p>')
    parts.append(f'<p class="wb-fid">{_esc(_fidelity_clause(b))}</p>')
    # No approx_clause here: the Rule cell's "~" hover already says how many
    # spreads the rule takes in and misses, and _fidelity_clause above says
    # it a third time (2026-09-19 round-10 review).
    if wide:
        prim = bl['builds'][0]
        pname = _esc(role_short(prim, 0))
        parts.append(
            f'<p>The looser target around {pname}, for a reader who cannot '
            f'hit {pname} exactly. It holds every one of {pname}\'s '
            f'{brief._n(b["_primary_size"])} spreads in '
            f'{brief._n(b["size"])} of its own, and '
            f'{_wide_keeps(arm_builds, bl, b, prim, material=True)}.</p>')
        lost = _wide_lost_rows(arm_builds, prim, b)
        if lost:
            parts.append(
                f'<p>The {brief._n(len(lost))} it gives up out here: '
                + _top_cells_html(lost, 'grid_wr', 'grid')
                + ('' if len(lost) <= TOP_CELLS
                   else f", and {brief._n(len(lost) - TOP_CELLS)} more")
                + '.</p>')
        # Which standouts it holds. A wider rule that reaches a spread no
        # build reaches is a different offer from one that does not, and a
        # reader who is here BECAUSE of a standout needs to be told when
        # this is not a route to it.
        outside = [t for t in (bl.get('standouts') or [])
                   if t['in_build'] is None]
        if outside:
            held = [t for t in outside if t.get('in_wide')]
            if not held:
                parts.append('<p>It holds neither standout below, so it is '
                             'not a route to them.</p>' if len(outside) > 1
                             else '<p>It does not hold the standout below, '
                                  'so it is not a route to it.</p>')
            elif len(held) == len(outside):
                parts.append('<p>It holds both standouts below.</p>'
                             if len(outside) > 1
                             else '<p>It holds the standout below.</p>')
            else:
                # By IV, not "N of the standouts": the notable list names
                # them by IV and a reader who is here for one of them needs
                # to see WHICH.
                parts.append(
                    '<p>It holds ' + brief._and_list(
                        [_esc(t['iv'].split('@')[0]) for t in held])
                    + ' below, and not ' + brief._and_list(
                        [_esc(t['iv'].split('@')[0]) for t in outside
                         if not t.get('in_wide')]) + '.</p>')
        return ('<tr class="wb-rowexp"><td colspan="7">'
                '<details class="wb-rowdet"><summary>What the wider rule '
                'keeps and gives up</summary>' + ''.join(parts)
                + '</details></td></tr>')
    parts.append(_guarantee_rows_html(arm_builds, b))
    parts.append(f'<p class="wb-mem-head">Members ({brief._n(b["size"])}), '
                 f'highest stat product first</p>')
    parts.append(f'<div class="wb-mem" data-preset="{_esc(preset)}" '
                 f'data-build="{i}"></div>')
    parts.append('<p><button type="button" class="wb-btn" '
                 'onclick="if(window.wbCompareBuilds)wbCompareBuilds(this)">'
                 'Compare these</button>'
                 '<span class="wb-spreads"></span></p>')
    return ('<tr class="wb-rowexp"><td colspan="7">'
            f'<details class="wb-rowdet" data-build="{i}"><summary>'
            f'What {_esc(role_short(b, i))} guarantees '
            f'({_esc(_guarantee_short(arm_builds, bl, b))}),'
            f'{" its steps and" if (b["description"] or {}).get("steps") else ""}'
            f' its {brief._n(b["size"])} members</summary>'
            + ''.join(parts) + '</details></td></tr>')


def builds_table_html(arm_builds, preset, facts=None):
    """The builds table for one preset, each row expandable in place."""
    bl = arm_builds['presets'].get(preset)
    if not bl or not bl['builds']:
        return ''
    scens = _scen_weighted(bl, arm_builds['ctx']['scen_labels'])
    g_head = ('Guarantees' if _flat(bl)
              else 'Guarantees (in the counted shields / overall)')
    mw_head = ('Best member / SP1' if _flat(bl)
               else f'Best member (in {scens}) / SP1')
    # The weighting note is the hover on the header it is about, under the
    # settings it applies to. Round 9 printed it as a 60-word paragraph under
    # the table on EVERY setting, including the one where the clause it
    # explains never fires (2026-09-19 round-10 review).
    g_hover = '' if _flat(bl) else f' title="{_esc(WEIGHTING_NOTE)}"'
    g_th = (f'<th>{_esc(g_head)}</th>' if _flat(bl)
            else f'<th><abbr{g_hover}>{_esc(g_head)}</abbr></th>')
    head = (f'<tr><th>Build</th><th>Rule</th><th>Spreads</th>'
            f'{g_th}'
            f'<th><abbr title="{_esc(RAREST_HOVER)}">Rarest win</abbr></th>'
            f'<th><abbr title="{_esc(GIVES_UP_HOVER)}">Gives up</abbr></th>'
            f'<th>{_esc(mw_head)}</th></tr>')
    rows = []

    def _row(b, i, cls='', wide=False):
        mw = b['most_winning_member']
        if wide:
            best = '--'
        else:
            best = (f"{_esc(mw['iv'].split('@')[0])} "
                    f"({_esc(_wins_phrase(bl, b))})"
                    + ('; SP1 in' if b['rank1_in'] else ''))
        name = ROLE_NAME.get(b['role'], b['role'])
        return (
            f'<tr data-build="{i}">'
            f'<td><span class="wb-swatch{cls}" data-build="{i}"></span>'
            f'{_esc(name)}</td>'
            f'<td>{rule_cell_html(b, facts)}</td>'
            f'<td>{brief._n(b["size"])}</td>'
            f'<td>{_esc(guarantee_cell(arm_builds, bl, b))}</td>'
            f'<td>{rarest_win_cell(b) if not wide else "--"}</td>'
            f'<td>{_esc(_gives_up_text(b))}</td>'
            f'<td>{best}</td>'
            f'</tr>')

    for i, b in enumerate(bl['builds']):
        rows.append(_row(b, i))
        rows.append(build_row_expander(arm_builds, bl, b, i, preset, facts))
        # The wide region sits directly under the build it is wide around.
        # Its data-build index is its position in the PAYLOAD's builds array
        # (last), where the browser looks its mask up; the row's place in the
        # table is a reading order, not an index (2026-09-17 round 5).
        if b['role'] == 'primary' and bl.get('wide'):
            wi = len(bl['builds'])
            rows.append(_row(bl['wide'], wi, cls=' wb-wide', wide=True))
            rows.append(build_row_expander(arm_builds, bl, bl['wide'], wi,
                                           preset, facts, wide=True))
    # One row per FAMILY, after every build and after the wide region. The
    # role tag says "family (not a build)" ONCE -- round 8 printed it three
    # times per row -- and the Guarantees cell carries the same robustness
    # parenthetical shape the builds' do, or says in a hover why it cannot.
    for j, f in enumerate(bl.get('families') or []):
        rows.append(
            f'<tr data-family="{j}">'
            f'<td><span class="wb-swatch wb-fam" '
            f'data-fam-kind="{_esc(f["seed_kind"])}"></span>'
            f'{_esc(family_title(f))} '
            f'<span class="wb-fid">{_esc(FAMILY_ROW_TAG)}</span></td>'
            f'<td>{rule_cell_html(f)}</td>'
            f'<td>{brief._n(f["size"])}</td>'
            f'<td>{brief._n(f["n_guaranteed"])} of '
            f'{brief._n(f["n_decision_cells"])} '
            f'<abbr title="{_esc(FAMILY_GUARANTEE_HOVER)}">(--)</abbr></td>'
            f'<td>--</td><td>--</td>'
            f'<td>seeded by {_esc(f["seed_iv"].split("@")[0])}</td>'
            '</tr>')
        rows.append(build_row_expander(arm_builds, bl, None, j, preset, facts,
                                       family=f))
    out = ['<table class="wb-builds-table">', head] + rows + ['</table>']
    obj = objectives_line(arm_builds, preset)
    if obj:
        out.append(f'<p class="wb-obj">{_esc(obj)}</p>')
    return ''.join(out)


# ---- "The mirror" (2026-09-22) --------------------------------------------
# TWO SENTENCES between the builds table and "Is mine in one of these?": what
# attack buys against the mirror-slayer cohort, and the within-build rule that
# follows from it.
#
# It was a block -- a heading, the cohort sentence, a table of the mirror
# decision cells, the CMP line, and the cohort-rate surface with its Spearman
# -- until Michael read the four previews (userdata/analysis/
# 2026-09-22_mirror_line_preview/, branch mirror-line). Against THIS cohort
# the whole block reduces to "pick the highest attack you have inside the
# build you already chose" plus what that attack buys, and a block over-sells
# a one-line rule. docs/expert_verdict_plan.md "Mirror population: decision
# of record" carries the decision.
#
# COMPUTED AND DELIBERATELY NOT RENDERED: ``deep_dive_builds.mirror_facts``
# still returns the per-scenario decision cells (``cells``), the per-build and
# whole-grid cohort-rate medians (``rate_med``, ``rate_med_grid``), the grid
# ceiling (``rate_max_grid``) and the Spearman against the mirror cells
# (``spearman``), and tests/test_deep_dive_builds.py still pins all of them.
# They are facts about the blob, they cost nothing to keep, and they are the
# inputs the population version renders: that one compares ACROSS builds
# ("Build 2 beats 83% of common Melmetals, Build 3 40%"), which is a reading
# the cohort cannot support and which earns a block.
#
# CONDITIONAL by design (``deep_dive_builds.mirror_facts``): no mirror in the
# pool, no mirror DECISION cell, or no baked cohort and nothing renders at
# all. The set GENERATOR the 2026-09-21 prototype measured over the same
# surface is deliberately not here -- see the comment above
# ``deep_dive_builds.mirror_surface``.

# Sentence two's lead. The whole finding against this cohort, once a reader
# has picked a build: inside it, charge-move priority is decided by raw
# attack alone, so take the most of it the build holds. (A build's RULE may
# carry an attack floor of its own -- the stats plane's legend key prints one
# -- but no floor picks between the members above it, and that is the choice
# this sentence is about.)
MIRROR_RULE_LEAD = 'Inside a build, take the highest attack you have'
MIRROR_TILT = {'atk': 'attack-first here', 'bulk': 'bulk-first here',
               None: 'neither attack-first nor bulk-first here'}

_ORD_SUFFIX = {1: 'st', 2: 'nd', 3: 'rd'}


def _ordinal(n):
    n = int(n)
    if 10 <= n % 100 <= 20:
        return f'{n}th'
    return f"{n}{_ORD_SUFFIX.get(n % 10, 'th')}"


def _atk2(x):
    """An attack value printed as a LABEL, not as a selector.

    Two dp, the page's convention everywhere a stat is named. The selectors
    in this paragraph are the ``line_printed`` values, which come off
    ``brief.printed_cut`` and carry however many places it takes to select
    the same spreads.
    """
    return f'{float(x):.2f}'


def _cut(row):
    """The printable ``>=`` form of one CMP threshold, or None.

    ``line_printed`` is what ``brief.printed_cut`` proved, which FLOORS --
    rounding to nearest would cut off the spreads sitting exactly on the
    value. Formatted here only to hold the trailing zero ("125.70", not
    "125.7"); the rounding itself is not repeated.

    None when NO spread on the grid is above the threshold, which happens
    whenever the cohort's own quantile is the grid's top attack. Real: the
    Mimikyu Ultra League cohort's median attack IS its grid maximum, so
    nothing a reader could build out-prioritises half of it.
    """
    if row.get('line_printed') is None:
        return None
    return f"{float(row['line_printed']):.{int(row['line_dp'])}f}"


def mirror_tilt_label(mf):
    """How the cohort tilts, as sentence one's parenthetical.

    A split cohort is named as SPLIT rather than by the lobe its median sits
    in: Shadow Sableye's median attack is above 99.6% of the grid while 12
    of its 30 members are 13 points below it, and "attack-first" describes
    18 of them.
    """
    if mf.get('split'):
        return 'split in two here'
    return MIRROR_TILT[mf.get('tilt')]


def mirror_cut_clause(mf):
    """Sentence one's second half: what attack buys against the cohort.

    ``_cut`` is a ``>=`` selector, so it is printed as "156.87 and up" and
    never as "above 156.87": ``brief.printed_cut`` FLOORS precisely so that
    the spread sitting exactly on the printed number is one of the spreads
    that beat the threshold, and "above" would read it out of the set it was
    computed to select. For the same reason the number is the lowest GRID
    attack above the cohort quantile rather than the quantile itself -- this
    grid's attack values sit about 0.002 apart, so "125.17 and up" holds 87
    spreads where "125.174318 and up" holds 46.
    """
    c50, c75 = mf['cmp'][0], mf['cmp'][1]
    lo, hi = _cut(c50), _cut(c75)
    if lo is None:
        # Mimikyu Ultra: the cohort's median attack IS the grid's top attack,
        # so there is no spread to name and the sentence says so instead of
        # naming one that does not exist.
        return ("no attack on this grid wins charge-move priority against "
                "even half of them")
    lead = (f"attack of {lo} and up wins charge-move priority against "
            f"{brief._n(c50['n_beaten'])} of them")
    if c50['T'] == c75['T']:
        return lead
    if hi is None:
        return (f"{lead}, and nothing on this grid is above their "
                f"{_ordinal(round(c75['q'] * 100))} attack percentile")
    return f"{lead}, and {hi} and up against {brief._n(c75['n_beaten'])}"


def mirror_build_clause(mf, bl):
    """Sentence two's second half: the measured consequence per build.

    Builds that land in the same place are named together ("Build 1 and
    Build 3 clear neither with any") and the ones that clear lead, because
    the reader is choosing between them and what is reachable is the half
    that decides it.

    Counts are strict, matching ``battle.BattlePokemon.cmp_atk``: equal
    attack gives neither side the first throw, so a member sitting exactly
    on a cut clears nothing. (The tie-inclusive count the slayer tables
    report is still in ``mf['cmp'][i]['n_grid_ties']``; it was printed
    beside this in the block and is not printed now.)
    """
    same = mf['cmp'][0]['T'] == mf['cmp'][1]['T']
    both = 'it' if same else 'both cuts'
    rows = mf['builds']
    if not any(r['n_clear'][0] for r in rows):
        # Nothing on the page reaches even the first cut. One clause, naming
        # the closest -- "how far off" is the only number left that a reader
        # picking a build can act on.
        best = max(rows, key=lambda r: (r['atk_max'] or 0.0))
        bi = rows.index(best)
        return (f"no build on this page holds a spread that clears "
                f"{'it' if same else 'the first cut'}; the closest is "
                f"{role_short(bl['builds'][bi], bi)} at "
                f"{_atk2(best['atk_max'])}")
    # A build whose members SPLIT on a cut carries its own counts, so it is
    # keyed by index and never grouped; the other two outcomes are the same
    # words whoever lands in them.
    order = {'all': 0, 'mixed': 1, 'none': 2}
    groups = {}
    for i, r in enumerate(rows):
        n0, n1 = r['n_clear'][0], r['n_clear'][1]
        if n0 == r['size'] and n1 == r['size']:
            key = ('all', -1)
        elif not n0 and not n1:
            key = ('none', -1)
        else:
            key = ('mixed', i)
        groups.setdefault(key, []).append((role_short(bl['builds'][i], i), r))
    parts = []
    for key in sorted(groups, key=lambda k: (order[k[0]], k[1])):
        members = groups[key]
        who = brief._and_list([nm for nm, _ in members])
        one = len(members) == 1
        r = members[0][1]
        size = brief._n(r['size'])
        if key[0] == 'all':
            parts.append(f"{who} clear{'s' if one else ''} {both} with "
                         + (f"every one of its {size} members" if one
                            else 'every one of their members'))
        elif key[0] == 'none':
            if same:
                parts.append(f"{who} clear{'s' if one else ''} it with "
                             + (f"none of its {size}" if one
                                else 'none of theirs'))
            else:
                parts.append(f"{who} clear{'s' if one else ''} neither with "
                             + (f"any of its {size}" if one else 'any'))
        elif same:
            parts.append(f"{who} clears it with "
                         f"{brief._n(r['n_clear'][0])} of {size}")
        else:
            parts.append(f"{who} clears the first cut with "
                         f"{brief._n(r['n_clear'][0])} of {size} and the "
                         f"second with {brief._n(r['n_clear'][1])}")
    return '; '.join(parts)


def mirror_sentences(mf, bl, facts):
    """The paragraph, as one or two sentences.

    Sentence two is dropped -- not softened -- where the grid cannot clear
    the first cut at all: "take the highest attack you have" followed by a
    clause saying it buys nothing would be a rule with no consequence, and
    sentence one has already said so (Mimikyu Ultra).
    """
    name = brief.focal_name(facts['header'])
    out = [f"Against the {brief._n(mf['n_final'])} spreads the mirror-slayer "
           f"protocol converges on for {name} ({mirror_tilt_label(mf)}), "
           f"{mirror_cut_clause(mf)}."]
    if mf['cmp'][0]['line'] is not None:
        out.append(f"{MIRROR_RULE_LEAD}: {mirror_build_clause(mf, bl)}.")
    return out


def _mirror_preset_html(mf, bl, facts):
    if not mf or not bl or not bl['builds']:
        return ''
    return ('<p class="wb-mirror">'
            + _esc(' '.join(mirror_sentences(mf, bl, facts))) + '</p>')


# ---- "The mirror", population version (docs/expert_verdict_plan.md
# "Mirror population: decision of record") --------------------------------
# Where the blob carries ``state['mirror_population']``, the block reads it
# INSTEAD of the cohort: per build, how the mirrors a reader will meet go in
# one shield scenario -- wins, ties (a score of exactly 500) and losses of
# the build's typical member -- and how many of them it out-prioritises.
# The population is labelled in two parts, as the decision record asks --
# PvPoke's IV rank list (the common builds) and this page's own picks (what
# readers build once the page exists) -- and every number is a count off the
# stored per-(spread, scenario, member) scores
# (``deep_dive_builds.population_facts``). Blobs without the key render the
# cohort paragraph above, unchanged.
#
# Shape (Michael, 2026-09-28, from the wording mockups in ~/coding/reports:
# "V4 lead + V2 table"): one lead sentence chosen by a mechanical trigger
# (:func:`population_lead`), a table with one row per build
# (:func:`population_table_html`), a caption naming the moveset the mirror
# columns run, then the CMP-cut sentence. Every sentence is template text:
# the fixed words below plus counts, names and move names.

POP_LEAD_MOVESET = "The mirrors you will meet run {pool}; with {moves} "
POP_ALL_LOSE = ("every build on this page loses the 1v1 to all {n} of the "
                "top-{n} rank list.")
POP_BULK = ("Priority does not win the {name} mirror, bulk does: no build on "
            "this page beats {more}the top-{n} rank list in the 1v1.")
POP_BEATS = "{build} beats {k} of the top-{n} rank list in the 1v1."
POP_CAP_SAME = "The mirrors run this page's moveset."
POP_CAP_OTHER = "The mirrors run PvPoke's default {pool}, not {moves}."
POP_CAP_COUNTS = ("Counts are each build's typical member in the {scen}: its "
                  "middle member by wins (then ties) for W / T / L, by CMP "
                  "wins for wins CMP.")


def _pop_moveset_text(fast, charged):
    return display_moveset(f"{fast} / {', '.join(charged)}")


def population_moves_differ(pf, group):
    """The arm's moves the group's mirrors do NOT run, as display names
    joined with "and"; None when the two movesets are the same.

    Where the arm's moves are a subset of the column's (a one-charged-move
    arm), there is no single differing move to name, so the arm's whole
    moveset is named instead.
    """
    fast, charged = analysis.parse_moveset_label(pf['arm_label'])
    pfast, pcharged = group['moveset']
    if fast == pfast and sorted(charged) == sorted(pcharged):
        return None
    diff = (([fast] if fast != pfast else [])
            + [c for c in charged if c not in pcharged])
    if not diff:
        return display_moveset(pf['arm_label'])
    return ' and '.join(analysis.pretty_name(m) for m in diff)


def _pop_typical(pf, r):
    """(wins, ties, losses, CMP wins) of a build row, in the paragraph's
    scenario."""
    si = pf['si']
    return r['beat'][si][0], r['tie'][si][0], r['loss'][si][0], r['cmp'][0]


def population_lead(pf, bl, facts):
    """The lead sentence, or None. The first trigger that fires wins:

    (a) the rank-list mirrors run a moveset other than the arm's: name it,
        then "every build ... loses ... to all N" when EVERY build's typical
        member loses all N, else each build's counts;
    (b) same moveset, no build's typical member beats more than 2 of N, and
        some build's out-prioritises at least half of N: priority does not
        win the mirror, bulk does;
    (c) same moveset, some build's typical member beats at least half of N:
        name the one that beats the most (the first on a tie);
    (d) otherwise no lead; the table stands alone.
    """
    rank = next((g for g in pf['groups'] if g['key'] == 'rank'), None)
    if rank is None or not rank['builds']:
        return None
    n = rank['n']
    rows = [_pop_typical(pf, r) for r in rank['builds']]
    names = [role_short(bl['builds'][i], i)
             for i in range(len(rank['builds']))]
    moves = population_moves_differ(pf, rank)
    if moves is not None:
        (fast, charged) = rank['moveset']
        lead = POP_LEAD_MOVESET.format(
            pool=_pop_moveset_text(fast, charged), moves=moves)
        if all(l == n for _w, _t, l, _c in rows):
            return lead + POP_ALL_LOSE.format(n=brief._n(n))
        counts = '; '.join(
            f"{nm} wins {brief._n(w)}, ties {brief._n(t)} and loses "
            f"{brief._n(l)}" for nm, (w, t, l, _c) in zip(names, rows))
        return (lead.rstrip() + ', ' + counts
                + f" of the top-{brief._n(n)} rank list in the 1v1.")
    wins = [w for w, _t, _l, _c in rows]
    k = max(wins)
    if k <= 2 and any(2 * c >= n for _w, _t, _l, c in rows):
        return POP_BULK.format(
            name=brief.focal_name(facts['header']), n=brief._n(n),
            more='' if k == 0 else f"more than {brief._n(k)} of ")
    if 2 * k >= n:
        return POP_BEATS.format(build=names[wins.index(k)], k=brief._n(k),
                                n=brief._n(n))
    return None


def population_table_html(pf, bl, group, page=None, head=None):
    """One row per build: spreads, the typical member's W / T / L and CMP
    wins against ``group``, and the same against this page's picks when
    ``page`` is given."""
    n = group['n']
    cols = ['Build', 'spreads', head or 'vs rank list W / T / L',
            'wins CMP']
    if page is not None:
        cols += [f"vs page picks ({brief._n(page['n'])}) W / T / L",
                 'wins CMP']
    rows = []
    for i, r in enumerate(group['builds']):
        w, t, l, c = _pop_typical(pf, r)
        cells = [role_short(bl['builds'][i], i), brief._n(r['size']),
                 f"{w} / {t} / {l}", f"{brief._n(c)} of {brief._n(n)}"]
        if page is not None:
            pw, pt, pl, pc = _pop_typical(pf, page['builds'][i])
            cells += [f"{pw} / {pt} / {pl}",
                      f"{brief._n(pc)} of {brief._n(page['n'])}"]
        rows.append('<tr>' + ''.join(f'<td>{_esc(x)}</td>' for x in cells)
                    + '</tr>')
    return ('<div class="tw"><table><tr>'
            + ''.join(f'<th>{_esc(x)}</th>' for x in cols) + '</tr>'
            + ''.join(rows) + '</table></div>')


def population_caption(pf, group):
    """The column moveset, then what the counts are."""
    moves = population_moves_differ(pf, group)
    if moves is None:
        first = POP_CAP_SAME
    else:
        fast, charged = group['moveset']
        first = POP_CAP_OTHER.format(pool=_pop_moveset_text(fast, charged),
                                     moves=moves)
    return first + ' ' + POP_CAP_COUNTS.format(scen=pf['scenario'])


def population_cut_sentence(group):
    """The a_50 / a_75 CMP cuts off the rank list, strict engine rule."""
    clause = mirror_cut_clause({'cmp': group['cmp']})
    if clause.startswith('attack'):
        return f"An {clause}."
    return clause[0].upper() + clause[1:] + '.'


def population_texts(pf, bl, facts):
    """Every reader-visible string the block prints, in order (for the word
    gates and the tests): lead, captions, cut sentence."""
    out = []
    lead = population_lead(pf, bl, facts)
    if lead:
        out.append(lead)
    for g in pf['groups']:
        if g['key'] in ('rank', 'rank_other'):
            out.append(population_caption(pf, g))
            if g['key'] == 'rank':
                out.append(population_cut_sentence(g))
    return out


def _population_preset_html(pf, bl, facts):
    if not pf or not bl or not bl['builds']:
        return ''
    groups = {g['key']: g for g in pf['groups']}
    parts = []
    lead = population_lead(pf, bl, facts)
    if lead:
        parts.append(f'<p class="wb-mirror">{_esc(lead)}</p>')
    rank = groups.get('rank')
    if rank is not None:
        page = groups.get('page') if pf['page_ok'] else None
        parts.append(population_table_html(pf, bl, rank, page=page))
        parts.append(f'<p class="wb-caption">'
                     f'{_esc(population_caption(pf, rank))}</p>')
        parts.append(f'<p class="wb-mirror">'
                     f'{_esc(population_cut_sentence(rank))}</p>')
    other = groups.get('rank_other')
    if other is not None:
        name = (pf['species'] if pf['shadow']
                else f"{pf['species']} (Shadow)")
        parts.append(population_table_html(
            pf, bl, other, head=f"vs {name} rank list W / T / L"))
        parts.append(f'<p class="wb-caption">'
                     f'{_esc(population_caption(pf, other))}</p>')
    return ''.join(parts)


# RENDER GATE, opened 2026-09-28. The wording was decided that day (Michael,
# from the mockups in ~/coding/reports: the V4 lead sentence plus the V2
# table), after the as-built "Build 1 beats 0%" sentence hid two things the
# new block states outright: ties (a score of exactly 500 is neither a win
# nor a loss, and on the Melmetal mirror most of the rank list ties) and the
# column moveset (every population column runs the pool's moveset, so on an
# off-meta arm the fight is a cross-moveset one; the lead and the caption
# name it). Kept as a switch so the cohort paragraph can be restored without
# a re-dive.
RENDER_MIRROR_POPULATION = True


def mirror_block_html(facts, arm_builds):
    """The mirror paragraph, or '' when this arm has no mirror.

    One paragraph per Build criteria setting, inside the same ``.wb-preset``
    divs the builds table uses: sentence two names builds, and the builds are
    per setting. Sentence one does not vary with the setting, but it is the
    premise of sentence two -- splitting the pair to print it once would put
    the cohort and what to do about it in two different boxes.

    The population paragraph wins where the blob carries a population
    (``arm_builds['population']``, empty on every older blob) AND
    ``RENDER_MIRROR_POPULATION`` is on; the cohort paragraph is the fallback.
    """
    pops = ((arm_builds or {}).get('population')) or {}
    if pops and RENDER_MIRROR_POPULATION:
        return _preset_blocks(
            arm_builds,
            lambda key: _population_preset_html(
                pops.get(key), arm_builds['presets'].get(key), facts))
    mirrors = ((arm_builds or {}).get('mirror')) or {}
    if not mirrors:
        return ''
    return _preset_blocks(
        arm_builds,
        lambda key: _mirror_preset_html(mirrors.get(key),
                                        arm_builds['presets'].get(key),
                                        facts))


# ---- "Is mine in one of these?" (proposal s.3 / item 3) --------------------
# The entry point, not a second loader: the button opens the page's own
# "Check my collection" panel and scrolls to it, so ONE CSV loader
# (``loadCollection``) and ONE manual-entry parser serve both handles. The
# result -- the reader's own spreads grouped by build -- renders HERE, under
# the table, instead of 2,750 px up from the control that produced it.
MINE_HEAD = 'Is mine in one of these?'
MINE_LEAD = ("Paste your Poke Genie CSV, or add one spread by hand, in Check "
             "my collection below; the answer comes back here, grouped by "
             "build, and your collection stays in your browser.")
MINE_BTN = 'Open Check my collection'


def collection_block_html():
    """The entry point and the slot the grouped answer renders into."""
    return ('<div class="wb-mine">'
            f'<p class="wb-mem-head">{_esc(MINE_HEAD)}</p>'
            f'<p class="wb-fid">{_esc(MINE_LEAD)}</p>'
            '<p><button type="button" class="wb-btn" '
            'onclick="if(window.wbOpenCollection)wbOpenCollection(this)">'
            f'{_esc(MINE_BTN)}</button></p>'
            '<div class="wb-yours" hidden></div></div>')


# ---- the one tabbed figure (proposal s.4 / item 4) ------------------------
# Three tabs over ONE panel, replacing the round-8 six-entry Show select plus
# a separate "Show all shield scenarios" checkbox. The third tab is the
# MERGED nine-mini grid: the section's own grid and the Matchup clusters
# section's grid drew the same nine scenarios on the same x axis, one
# directly above the other, and are now one grid with two toggles.
TAB_LABELS = (('builds', 'Builds on the grid'),
              ('stats', 'Builds on Def x HP'),
              ('allscen', 'Per shield scenario'))
ALLSCEN_Y_LABELS = (('wins', 'wins in that scenario'), ('score', 'avg score'))
ALLSCEN_COLOR_LABELS = (('build', 'build'), ('cluster', 'matchup cluster'))


def tabs_html(views, group='main'):
    """One tab strip. ``views`` is (id, label) pairs; the first is selected.

    Every tab strip on the section -- this one and the small sets inside the
    two expanders -- goes through ``wbSelectView``, the section's one view
    dispatcher (DRY rule D2).
    """
    if not views:
        return ''
    if len(views) == 1:
        # A tab set with one tab reads as leftover chrome. The box's view is
        # already set from ``views[0]`` on the .wb-plotbox itself, and
        # ``wbSelectView`` keys on that attribute, so nothing needs the
        # button (2026-09-19 round-10 review).
        return (f'<p class="wb-tabcap" data-group="{_esc(group)}">'
                f'{_esc(views[0][1])}</p>')
    out = [f'<div class="wb-tabs" role="tablist" data-group="{_esc(group)}">']
    for i, (vid, label) in enumerate(views):
        sel = 'true' if i == 0 else 'false'
        out.append(f'<button type="button" class="wb-tab" role="tab" '
                   f'data-view="{_esc(vid)}" aria-selected="{sel}" '
                   f'onclick="if(window.wbSelectView)wbSelectView(this)">'
                   f'{_esc(label)}</button>')
    out.append('</div>')
    return ''.join(out)


def scen_select_html(scen_labels):
    """The section's own Shield-scenario control, one per plot box."""
    opts = ''.join(
        [f'<option value="{ALL_SCEN}" selected>{_esc(ALL_SCEN_LABEL)}'
         f'</option>']
        + [f'<option value="{_esc(s)}">{_esc(s)}</option>'
           for s in scen_labels])
    return ('<label class="wb-scen-label">Shield scenario: '
            '<select class="wb-scen" onchange="if(window.wbSelectView)'
            f'wbSelectView(this)">{opts}</select></label>')


def allscen_toggles_html():
    """The merged grid's two toggles: what is on Y, and what the colour is."""
    def _sel(cls, pairs, label):
        opts = ''.join(
            f'<option value="{_esc(v)}"'
            f'{" selected" if i == 0 else ""}>{_esc(t)}</option>'
            for i, (v, t) in enumerate(pairs))
        return (f'<label class="wb-scen-label">{_esc(label)}: '
                f'<select class="{cls}" onchange="if(window.wbSelectView)'
                f'wbSelectView(this)">{opts}</select></label>')
    return ('<div class="wb-allscen-ctl">'
            + _sel('wb-allscen-y', ALLSCEN_Y_LABELS, 'Y')
            + _sel('wb-allscen-color', ALLSCEN_COLOR_LABELS, 'Color')
            + '</div>')


def plotbox_html(views, scen_labels, group='main', allscen=False):
    """One tab strip + its panel + its caption, as one ``.wb-plotbox``.

    Every box has the same parts in the same order, so the renderer that
    draws one draws all of them (``wbRenderBox``): tabs, the controls that
    apply to the selected tab, the panel, the caption.
    """
    out = [f'<div class="wb-plotbox" data-group="{_esc(group)}" '
           f'data-wb-view="{_esc(views[0][0])}">',
           tabs_html(views, group)]
    if scen_labels:
        out.append('<div class="wb-controls">'
                   + scen_select_html(scen_labels)
                   + (allscen_toggles_html() if allscen else '')
                   + '</div>')
    out.append('<div class="wb-panel"></div>')
    if allscen:
        # No caption of its own: the box's one caption (filled from
        # ``pay.views[].caption``) is the grid's caption while the grid is
        # the tab on screen, which is also why it sits BELOW the grid.
        out.append('<div class="wb-allscen-grid" hidden></div>')
    # The caption is EMPTY in the HTML and filled by the renderer from
    # ``pay.views[].caption``, which already carries every view's sentence:
    # printing it here too put the same 1.5 KB on the page twice per box,
    # and the browser overwrote it on the first draw anyway. The panel above
    # it is blank until the section is opened, so an empty caption beside a
    # blank panel is the state a reader already sees.
    out.append('<p class="wb-caption"></p>')
    out.append('</div>')
    return ''.join(out)


def _preset_blocks(arm_builds, render):
    """One hidden ``.wb-preset`` div per Build criteria setting.

    ``render(key)`` returns that setting's HTML. Used twice -- the verdict
    sentence and the builds table -- because the ONE sentence between them
    (the single-stat line) is setting-invariant and therefore renders once,
    between the two groups (DRY rule D1).
    """
    if not arm_builds or not arm_builds['presets']:
        return ''
    default = (builds.PRESET_FLAT if builds.PRESET_FLAT in arm_builds['presets']
               else next(iter(arm_builds['presets'])))
    parts = []
    for key in arm_builds['presets']:
        hide = '' if key == default else ' hidden'
        parts.append(f'<div class="wb-preset" data-preset="{_esc(key)}"{hide}>'
                     + render(key) + '</div>')
    return ''.join(parts)


def verdict_block_html(facts, arm_builds, all_facts):
    """The verdict sentence, one per Build criteria setting.

    The SAME string the collapsed ``<summary>`` carries and the payload's
    per-preset ``summary`` re-writes it to: :func:`builds_summary`.
    """
    return ('<div class="wb-builds">' + _preset_blocks(
        arm_builds,
        lambda key: '<p class="wb-answer-line">'
                    + _esc(builds_summary(facts, arm_builds, key, all_facts))
                    + '</p>') + '</div>')


def tables_block_html(facts, arm_builds):
    """The builds table, one per Build criteria setting.

    Round 8 rendered ~5.5 KB of byte-identical text inside each of the three
    hidden preset blocks -- the emphasis key, the notable-list intro, the
    guarantee-sort key, the rocket-grunt sentence and the fixed note's
    definition. They are all outside the loop now, and so (round 10) are the
    species/moveset sentence and the single-stat-line sentence.
    """
    return ('<div class="wb-tables">' + _preset_blocks(
        arm_builds,
        lambda key: builds_table_html(arm_builds, key, facts)) + '</div>')


def notable_block_html(facts, arm_builds, all_facts):
    """Every preset's notable ENTRIES; the list's fixed text is invariant."""
    if not arm_builds or not arm_builds['presets']:
        return ''
    parts = ['<div class="wb-notable-blocks">']
    default = (builds.PRESET_FLAT if builds.PRESET_FLAT in arm_builds['presets']
               else next(iter(arm_builds['presets'])))
    for key in arm_builds['presets']:
        hide = '' if key == default else ' hidden'
        parts.append(f'<div class="wb-preset" data-preset="{_esc(key)}"{hide}>')
        parts.append(notable_html(facts, arm_builds, key, all_facts))
        parts.append('</div>')
    parts.append('</div>')
    return ''.join(parts)


# ---------------------------------------------------------------------------
# The section
# ---------------------------------------------------------------------------

def _guards_html(evidence):
    out = ['<details class="wb-guards"><summary>How the line was selected '
           '(gates and guards)</summary>']
    for line in evidence['lines']:
        out.append(f'<p>{_esc(line)}</p>')
    out.append(brief._table_html(evidence['head'], evidence['rows']))
    out.append('</details>')
    return ''.join(out)


# The lead of the "Why these regions" expander: what the Matchup clusters
# content inside it is doing there, in one sentence. Round 9 moved that
# section from a sibling <details> to a subsection of this one (Michael's
# 2026-09-19 decision (b)): it is the evidence for the per-scenario structure
# the builds were cut from, and its neighbour is the set panel.
WHY_REGIONS_LEAD = (
    "Why these regions and not others. The set panel below is every "
    "candidate region the builds were cut from. Under it, the same grid "
    "grouped by which contested matchups a spread wins -- its win/loss "
    "fingerprint, not its score -- drawn on the stat planes where a region "
    "is a shape; crossing a breakpoint or bulkpoint moves a spread to the "
    "next cluster.")

EXPANDER_LINE = 'The single-stat line'
EXPANDER_REGIONS = 'Why these regions'
EXPANDER_EVIDENCE = 'Evidence'
TERMS_HEAD = 'Terms used here'
# The slot deep_dive.generate_interactive_html fills with the Matchup
# clusters body. A marker rather than a call: the clusters section is
# computed from the score grid, which this module never sees.
CLUSTERS_SLOT = '<!-- MATCHUP_CLUSTERS_SLOT -->'


def section_html(all_facts, arm, moveset_idx=0, mode='pvpoke',
                 page_movesets=1):
    """The whole ``<details>`` block for ONE moveset of one page.

    Reading order (round 9, proposal s.2): verdict strip -> builds table with
    per-row expanders -> "Is mine in one of these?" -> one tabbed figure ->
    notable spreads -> the single-stat line -> why these regions -> evidence
    -> terms. Nothing a reader has to scroll PAST to reach an answer is
    anything but an answer.

    ``all_facts`` is every arm of the blob, in blob order, each already
    carrying its rendered parts under the ``_headline`` / ``_strip`` /
    ``_fields`` / ``_evidence`` keys that :func:`prepare` attaches.
    ``moveset_idx`` is this arm's index in the page's OWN ``DATA.movesets``
    (0 in every split file, since each file embeds only its moveset).
    ``page_movesets`` is how many movesets THIS file embeds: more than one
    means the page carries a Moveset dropdown that this section does not
    follow, and the note under the panel has to say which moveset it is
    about. Split files always pass 1 and their note is unchanged.
    """
    facts = all_facts[arm]
    marker = TermMarker()
    arm_builds = facts.get('_builds')
    pay = build_payload(facts, facts['_fields'], moveset_idx, mode=mode,
                        all_facts=all_facts, arm_builds=arm_builds)
    has_builds = 'bp' in pay
    default_preset = pay['bp']['default'] if has_builds else None
    live_presets = list(arm_builds['presets']) if has_builds else []
    scen_labels = pay['scenLabels'] if len(pay['scenLabels']) > 1 else []

    # A literal space after the title, not the 6px CSS margin alone: copy /
    # paste, a screen reader and the stripped-text tests all read the two
    # runs with nothing between them ("build?Most Sableye").
    parts = [f'<style>{CSS}{ramp_css(len(pay["rungs"]))}'
             f'{ramp_css(pay.get("nScenRamp", 0), "s")}</style>',
             f'<details class="wb-root" id="{SECTION_ID}">',
             f'<summary class="wb-summary"><b>{_esc(SECTION_TITLE)}</b> '
             f'<span class="wb-head">'
             f'{_esc(builds_summary(facts, arm_builds, default_preset, all_facts) if has_builds else summary_sentence(facts, all_facts))}</span>'
             f'</summary>',
             '<div class="wb-body">']

    # ---- A. the verdict strip --------------------------------------------
    if has_builds:
        # who (invariant) -> the verdict for THIS setting -> the line
        # (invariant). Three sentences, each rendered exactly as many times
        # as it can differ (DRY rule D1).
        parts.append(marker.mark(
            '<div class="wb-answer">'
            + criteria_mirror_html(live_presets)
            + f'<p class="wb-who">{_esc(verdict_who(facts))}</p>'
            + verdict_block_html(facts, arm_builds, all_facts)
            + f'<p class="wb-linestatus">{_esc(line_status_sentence(facts))}'
            '</p>'
            + '</div>'))
        parts.append(marker.mark(tables_block_html(facts, arm_builds)))
        # The two keys that explain the table's typefaces and the ordering of
        # every guarantee list on the page, printed ONCE (DRY rule D1).
        parts.append(marker.mark(
            f'<p class="wb-g-head">{_esc(EMPH_KEY)}</p>'
            f'<p class="wb-g-head">{_esc(GUARANTEE_SORT_KEY)}</p>'))
        # ---- B2. the mirror ----------------------------------------------
        # Two sentences between the builds table and "Is mine in one of
        # these?": it is a reading OF that table (what a build's members do
        # on charge-move priority against the cohort), so it belongs with it
        # rather than after the reader has been sent off to paste a
        # collection. Empty on any page with no mirror, no mirror decision
        # cell or no baked cohort -- see deep_dive_builds.mirror_facts.
        parts.append(marker.mark(mirror_block_html(facts, arm_builds)))
        # ---- C. "Is mine in one of these?" --------------------------------
        parts.append(marker.mark(collection_block_html()))
    else:
        lead = ' '.join(lead_sentences(all_facts, arm))
        parts.append(marker.mark(f'<p class="wb-lead">{_esc(lead)}</p>'))

    # ---- D. the one tabbed figure ----------------------------------------
    if has_builds:
        main_views = [(vid, lbl) for vid, lbl in TAB_LABELS]
        parts.append(plotbox_html(main_views, scen_labels, group='main',
                                  allscen=True))
    else:
        v = pay['views']
        parts.append(plotbox_html([(x['id'], x['label']) for x in v],
                                  scen_labels, group='main'))
    parts.append(f'<p class="wb-fixed">{_esc(fixed_note(facts, page_movesets))}'
                 '</p>')

    # ---- compare button ---------------------------------------------------
    spreads = compare_spreads(facts, arm_builds, default_preset)
    listed = ', '.join(
        f"{'SP1 ' if rule == 'rank-1' else ''}"
        f"{iv[0]}/{iv[1]}/{iv[2]}" for rule, iv in spreads)
    if len(spreads) == 1:
        # A no-line page whose most-winning spread IS SP1 names exactly
        # one spread, and a "compare these spreads" button that fills in one
        # candidate looks broken rather than settled.
        listed += ' -- the only spread this page names'
    parts.append(
        '<p><button type="button" class="wb-btn" '
        'onclick="if(window.wbCompare)wbCompare(this)">'
        'Compare these spreads</button>'
        f'<span class="wb-spreads">{_esc(listed)}</span></p>')

    # ---- E. notable spreads ----------------------------------------------
    if has_builds:
        parts.append(marker.mark(
            '<div class="wb-notable">'
            + notable_fixed_html(facts, arm_builds)
            + notable_block_html(facts, arm_builds, all_facts)
            + notable_tail_html(facts, arm_builds)
            + '</div>'))

    # ---- F. the single-stat line -----------------------------------------
    # The v3 strip, the v3 headline paragraphs and the three threshold views,
    # behind one click. A reader who wants "do I do better or worse, score
    # only" comes here; a reader who wants "which one do I build" never has
    # to scroll past it (2026-09-19 review, s.1).
    line_parts = []
    if has_builds:
        line_parts.append(f'<p class="wb-lead">'
                          f'{_esc(" ".join(lead_sentences(all_facts, arm)))}'
                          f'</p>')
    line_parts.append(brief.strip_html(facts['_strip']))
    head = [sp1_prose(relabel(x, all_facts)) for x in facts['_headline']]
    first_para = sentences(head[0])
    opening = _esc(sp1_prose(relabel(extended_first_sentence(facts),
                                     all_facts)))
    fl = facts['floor']
    expander = False
    if fl is not None:
        printed = _esc(printed_value(fl))
        m = re.search(re.escape(printed), opening)
        if m:
            expander = True
            # Says what the control DOES. An earlier draft promised "hover
            # for the top few", which is a hover tooltip promising a hover
            # behaviour it does not have.
            title = (f"Click to list the "
                     f"{brief._n(int(fl['n_above']))} spreads that reach "
                     f"this line, by stat product.")
            btn = (f'<button type="button" class="wb-val" '
                   f'onclick="wbToggleClearers(this)" '
                   f'title="{_esc(title)}">{printed}</button>')
            opening = opening[:m.start()] + btn + opening[m.end():]
    rest = ' '.join(_esc(s) for s in first_para[1:])
    paras = [f'<p>{opening}{" " + rest if rest else ""}</p>']
    if expander:
        paras.append('<div class="wb-clearers" hidden></div>')
    for para in head[1:]:
        paras.append(f'<p>{_esc(para)}</p>')
    line_parts.append('<div class="wb-headline">' + ''.join(paras) + '</div>')
    line_views = [(v['id'], v['label']) for v in pay['views']
                  if v['id'] in ('line', 'rungs', 'trade', 'rank1')]
    if line_views and has_builds:
        line_parts.append(plotbox_html(line_views, scen_labels,
                                       group='line'))
    parts.append(marker.mark(
        f'<details class="wb-line-exp"><summary>{_esc(EXPANDER_LINE)}'
        f'</summary>' + ''.join(line_parts) + '</details>'))

    # ---- G. why these regions --------------------------------------------
    if has_builds:
        region_parts = [f'<p class="wb-lead">{_esc(WHY_REGIONS_LEAD)}</p>',
                        '<div class="wb-upset"></div>',
                        f'<p class="wb-upset-caption">{_esc(UPSET_CAPTION)}'
                        '</p>']
        cl_views = [(v['id'], v['label']) for v in pay['views']
                    if v['id'] == 'clusters']
        if cl_views:
            region_parts.append(plotbox_html(cl_views, scen_labels,
                                             group='clusters'))
        region_parts.append(CLUSTERS_SLOT)
        parts.append(marker.mark(
            f'<details class="wb-regions-exp"><summary>'
            f'{_esc(EXPANDER_REGIONS)}</summary>'
            + ''.join(region_parts) + '</details>'))

    # ---- H. evidence ------------------------------------------------------
    fields = facts['_fields']
    ev = ['<details class="wb-evidence">'
          f'<summary>{_esc(EXPANDER_EVIDENCE)}</summary>']
    for field in fields:
        ev.append(brief.field_html(field))
    ev.append(_guards_html(facts['_evidence']))
    ev.append('</details>')
    parts.append(marker.mark(''.join(ev)))

    # ---- I. the terms this section marked ---------------------------------
    # Built last, because it lists what the marker actually used. The hover
    # definitions are title= text: no hover on a phone, <abbr> takes no
    # focus, and the four terms that carry a guide link navigate AWAY rather
    # than define. This prints the same registry sentences once, in the order
    # a reader met them.
    terms = glossary.terms_html(marker.ordered())
    if terms:
        parts.append(f'<p class="wb-terms-head">{_esc(TERMS_HEAD)}</p>'
                     + terms)

    # sort_keys so two renders of one blob are byte-identical; '<' escaped so
    # nothing inside the payload can close the <script> element early.
    blob = json.dumps(pay, sort_keys=True, separators=(',', ':'))
    parts.append('<script type="application/json" class="wb-data">'
                 + blob.replace('<', '\\u003c') + '</script>')
    parts.append('</div></details>\n')
    return ''.join(parts)


# ---------------------------------------------------------------------------
# Compute + prepare
# ---------------------------------------------------------------------------

def _guard_warning(arm, n_arms, guard):
    deep_dive_logging.get_logger().warning(
        f"  Which one to build?: omitted for moveset {arm + 1} of "
        f"{n_arms}, the other movesets keep theirs ({guard})")


def _builds_warning(arm, err):
    deep_dive_logging.get_logger().warning(
        f"  Which one to build?: builds for moveset {arm} omitted ({err})")


def _arm_rest(state, arm, blob_path, facts, mode, level, same):
    """One arm after its brief: render_parts, the masks and the builds, in
    the serial loop's order. Returns ``(facts, None, builds error)`` or
    ``(None, (exception name, message), None)`` on a guard failure."""
    try:
        headline, strip, fields, evidence = brief.render_parts(
            state, arm, blob_path, facts, mode, level, same_as=same)
        facts['_masks'] = compute_masks(state, arm, facts, mode, level)
    except brief.GuardError as exc:
        return None, (type(exc).__name__, str(exc)), None
    facts['_headline'] = headline
    facts['_strip'] = strip
    facts['_fields'] = fields
    facts['_evidence'] = evidence
    # v4: the builds. Computed per arm from the same blob the brief read
    # (1-2 s on a 4096 x 9 x 76 grid), and NOT fatal on its own: a page
    # whose builds fail to compute still ships the v3 section, with its
    # line, its rungs and its trade, rather than losing the whole block.
    err = None
    try:
        facts['_builds'] = builds.compute_builds(
            state, arm, mode=mode, level=level, facts=facts)
    except Exception as exc:                       # noqa: BLE001
        facts['_builds'] = None
        err = f"{type(exc).__name__}: {exc}"
    return facts, None, err


def _arm_brief(state, arm, blob_path, mode, level):
    """``(facts, None)``, or ``(None, (exception name, message))`` when the
    brief fails a guard. A brief the mirror-population selection already
    computed for this state, mode and level is reused, not recomputed."""
    from deep_dive_lib import mirror_population as mp
    facts = mp.take_brief(state, arm, blob_path, mode, level)
    if facts is not None:
        return facts, None
    try:
        return brief.compute_brief(state, arm, blob_path, mode=mode,
                                   level=level), None
    except brief.GuardError as exc:
        return None, (type(exc).__name__, str(exc))


def _prepare_arm(state, arm, blob_path, mode, level, n_arms, earlier,
                 facts=None):
    """The serial loop's body for one arm: its fact dict, or its
    ``failed_arm_facts`` placeholder after logging the guard failure.
    ``facts``, when given, is the arm's already-computed brief."""
    # PER ARM (2026-09-22). A guard failure is a statement about ONE
    # arm's numbers, and letting it escape cost
    # shadow-alolan-ninetales-ultra-league the section on all SEVEN of
    # its files for one bad sentence on arm 6. The arm that failed loses
    # its section and is named where the other arms' prose would
    # otherwise have spoken for it; the rest keep theirs. Only GuardError
    # degrades -- a code bug still stops the dive (see
    # deep_dive._which_build_sections).
    guard = None
    if facts is None:
        facts, guard = _arm_brief(state, arm, blob_path, mode, level)
    if guard is None:
        same = brief.shared_line_with(facts, earlier)
        facts, guard, err = _arm_rest(state, arm, blob_path, facts, mode,
                                      level, same)
    if guard is not None:
        _guard_warning(arm, n_arms, f"{guard[0]}: {guard[1]}")
        return failed_arm_facts(state, arm, guard[1])
    if err is not None:
        _builds_warning(arm, err)
    return facts


def _pickled(fn, *args):
    import pickle
    return pickle.dumps(fn(*args), protocol=pickle.HIGHEST_PROTOCOL)


def _brief_job(shared, own, arm, blob_path, mode, level):
    """Worker side of :func:`_prepare_parallel`, first half: one arm's
    brief on the trimmed state, pickled; None when it read a trimmed key."""
    from deep_dive_lib import mirror_population as mp
    st, registry = mp.trimmed_state(shared, own, arm)
    return mp.run_on_trimmed(registry, _pickled, _arm_brief, st, arm,
                             blob_path, mode, level)


def _rest_job(shared, own, arm, blob_path, mode, level, facts, same):
    """Second half: :func:`_arm_rest` on the arm's pickled brief, with the
    builds' context detached from the trimmed state (the parent puts its
    own state back). None when the code read a trimmed key."""
    import pickle
    from deep_dive_lib import mirror_population as mp
    st, registry = mp.trimmed_state(shared, own, arm)

    def rest():
        out = _arm_rest(st, arm, blob_path, pickle.loads(facts), mode,
                        level, same)
        ab = out[0] and out[0].get('_builds')
        if ab:
            ab['ctx']['state'] = None
        return out
    return mp.run_on_trimmed(registry, _pickled, rest)


def _prepare_parallel(state, blob_path, mode, level, pool):
    """``prepare``'s per-arm loop with arms 1.. on the worker pool, in two
    halves: the briefs, then -- once the parent has each arm's
    ``shared_line_with`` in arm order -- render_parts, masks and builds.
    Same fact dicts and the same warnings in arm order as the serial loop:
    an arm whose earlier arms ended differently than the briefs alone
    predicted (a guard failure after the brief changes ``same_as``), or
    whose task read a key the trimmed state left out, is redone in the
    parent exactly as the serial loop would."""
    import pickle
    from deep_dive_lib import mirror_population as mp
    n_arms = len(state['moveset_data'])
    # The arm's own other-level scores and energy too: a brief with a
    # floor prints the level-51 cut and the energy note beside it.
    skey, other = (('scores', 'scores_l51') if level == 'l50'
                   else ('scores_l51', 'scores'))
    shared, own = mp.trim_state(state, mode, skey,
                                ('label', 'meta', 'meta_l51'),
                                (other, 'energy'))
    # Briefs the mirror-population selection kept need no task.
    kept = {arm: mp.take_brief(state, arm, blob_path, mode, level)
            for arm in range(n_arms)}
    jobs = {arm: pool.apply_async(_brief_job, (shared, own[arm], arm,
                                               blob_path, mode, level))
            for arm in range(1, n_arms) if kept[arm] is None}
    briefs = []
    for arm in range(n_arms):
        if kept[arm] is not None:
            briefs.append((kept[arm], None))
            continue
        got = jobs[arm].get() if arm in jobs else None
        briefs.append(_arm_brief(state, arm, blob_path, mode, level)
                      if got is None else pickle.loads(got))
    # The same_as each arm would get if every brief that passed also
    # passes the rest; checked below against what the arms really did.
    spec, earlier = [], []
    for facts, guard in briefs:
        if guard is not None:
            spec.append(None)
            continue
        spec.append(brief.shared_line_with(facts, earlier))
        earlier.append(facts)
    rest = {}
    for arm in range(1, n_arms):
        facts, guard = briefs[arm]
        if guard is None:
            rest[arm] = pool.apply_async(
                _rest_job, (shared, own[arm], arm, blob_path, mode, level,
                            pickle.dumps(facts,
                                         protocol=pickle.HIGHEST_PROTOCOL),
                            spec[arm]))
    all_facts = []
    for arm in range(n_arms):
        done = [f for f in all_facts if not f.get('_failed')]
        facts, guard = briefs[arm]
        if guard is not None:
            _guard_warning(arm, n_arms, f"{guard[0]}: {guard[1]}")
            all_facts.append(failed_arm_facts(state, arm, guard[1]))
            continue
        if arm == 0:
            all_facts.append(_prepare_arm(state, arm, blob_path, mode, level,
                                          n_arms, done, facts=facts))
            continue
        got = rest[arm].get()
        if (got is None
                or brief.shared_line_with(facts, done) != spec[arm]):
            all_facts.append(_prepare_arm(state, arm, blob_path, mode, level,
                                          n_arms, done, facts=facts))
            continue
        out, guard, err = pickle.loads(got)
        if guard is not None:
            _guard_warning(arm, n_arms, f"{guard[0]}: {guard[1]}")
            all_facts.append(failed_arm_facts(state, arm, guard[1]))
            continue
        if err is not None:
            _builds_warning(arm, err)
        if out.get('_builds'):
            out['_builds']['ctx']['state'] = state
        all_facts.append(out)
    return all_facts


def prepare(state, blob_path, mode=None, level='l50'):
    """Compute + gate every arm of a blob, ready for :func:`section_html`.

    Returns the list of fact dicts in blob order, each with its four rendered
    parts attached under ``_headline`` / ``_strip`` / ``_fields`` /
    ``_evidence``. The gates run here, once per arm, exactly as the
    standalone brief runs them. Arms after the first run on the dive's
    long-lived worker pool when one is alive and idle (spawn/forkserver
    dives), with the same results. ``mode`` None is the blob's analysis
    grid (deep_dive_rendering.analysis_page_mode: 'pvpoke' for a blob
    without a recorded analysis mode).
    """
    from deep_dive_lib import sweep
    if mode is None:
        mode = brief.analysis_page_mode(state)
    n_arms = len(state['moveset_data'])
    pool = sweep._shared_pool[1] if sweep._shared_pool is not None else None
    # The pool path ships each arm's score planes at this level and mode;
    # a state without them (a stub) takes the serial loop.
    skey = 'scores' if level == 'l50' else 'scores_l51'
    planes = all(mode in (d.get(skey) or {}) for d in state['moveset_data'])
    if (n_arms >= 2 and planes and pool is not None
            and sweep._background is None):
        all_facts = _prepare_parallel(state, blob_path, mode, level, pool)
    else:
        all_facts = []
        for arm in range(n_arms):
            all_facts.append(_prepare_arm(
                state, arm, blob_path, mode, level, n_arms,
                [f for f in all_facts if not f.get('_failed')]))
    # Every reader-facing string this module AUTHORS -- the lead, the note
    # under the panel, the clusters caption that stands in when the brief
    # has no corroboration sentence to quote, and the two no-line summaries
    # -- goes through the brief's word gates, so a banned adjective cannot
    # enter the page through the one block the brief module did not write.
    # The clusters fallback is gated whether or not this page uses it: it is
    # a constant, and a gate that fires only on the pages that happen to hit
    # the branch is a gate that ships the bad string.
    #
    # The DIRECTIVE summary is not in this list. It says 'Most X should have
    # at least Y', which the word gate allows at most once per call, and the
    # headline's own opening sentence (gated per arm above) is the other
    # instance of that fixed phrase. Gating a restatement of an already-
    # gated sentence would fail on the duplicate, not on a defect.
    computed = [f for f in all_facts if not f.get('_failed')]
    if not computed:
        return all_facts
    ctx = {'blob': os.path.basename(blob_path), 'arm': '-', 'mode': mode,
           'focal': brief.focal_name(computed[0]['header'])}
    own = [CLUSTERS_FALLBACK_CAPTION, BUILDS_CAPTION.format(fam=''),
           BUILDS_CAPTION.format(fam=BUILDS_CAPTION_FAMILY),
           WEIGHTING_NOTE,
           EMPH_KEY, STATS_CAPTION, GUARANTEE_SORT_KEY, NOTABLE_ADVICE,
           NOTABLE_ADVICE_SP1, NOTABLE_ADVICE_NO_LINE,
           MINE_LEAD, NO_LINE_STATUS, ALLSCEN_CAPTION,
           WHY_REGIONS_LEAD, MIRROR_NOTE, STEPS_HEAD, NOTABLE_LEAD,
           WEIGHTING_NOTE]
    # UPSET_CAPTION is deliberately NOT here: it is round-8 prose that
    # shipped ungated, and adding it to the gate now would fail on a word
    # ("a dot means the region sits inside...") this change did not write.
    own.extend(STANDOUT_KIND.values())
    for arm, facts in enumerate(all_facts):
        if facts.get('_failed'):
            continue           # no prose of its own; the others name it
        ab = facts.get('_builds')
        if ab:
            # Every preset's sentences, for every preset -- gated whether or
            # not the reader ever selects that preset, for the same reason
            # the clusters fallback is: a gate that fires only on the branch
            # a page happens to take is a gate that ships the bad string.
            for key, block in builds_prose(facts, ab, all_facts).items():
                own.extend(v for v in block.values() if v)
            for key in ab['presets']:
                # The verdict sentence -- the collapsed line AND the strip's
                # own second sentence, one string -- the builds table and the
                # notable list, stripped of markup: the longest runs of
                # authored prose the section adds, none of which goes through
                # render_parts.
                own.append(builds_summary(facts, ab, key, all_facts))
                own.append(builds_lead(facts, ab, key, all_facts))
                own.append(gate_text(builds_table_html(ab, key, facts)))
                own.append(gate_text(
                    notable_html(facts, ab, key, all_facts)))
            # The mirror paragraph, one per setting. Gated on every setting
            # for the same reason the tables are -- a gate that fires only on
            # the setting a reader happens to pick is a gate that ships the
            # bad string.
            own.append(gate_text(mirror_block_html(facts, ab)))
            own.append(mirror_trace_caption(ab))
            # Setting-invariant, so gated once -- the same count the page
            # prints them (DRY rule D1).
            own.append(verdict_who(facts))
            own.append(line_status_sentence(facts))
        own.extend(lead_sentences(all_facts, arm))
        own.append(fixed_note(facts, page_movesets=2))
        if facts['floor'] is None:
            own.append(summary_sentence(facts, all_facts))
        # Every caption the Shield scenario control can put under the panel,
        # for every scenario and every view -- gated whether or not this page
        # reaches the branch, for the same reason the clusters fallback is:
        # a gate that fires only on the pages that happen to hit a branch is
        # a gate that ships the bad string. The trade caption is the brief's
        # own sentence plus a tag, so only the tag is new; it is cheaper to
        # gate the whole set than to special-case it.
        for scen, entry in (facts.get('scenario_lines') or {}).items():
            for view in ('builds', 'stats', 'allscen', 'line', 'rungs',
                         'clusters', 'rank1'):
                own.append(scenario_caption(view, scen, entry, facts))
    brief.gate_words(own, ctx)
    brief.gate_caveat(own, ctx)
    return all_facts
