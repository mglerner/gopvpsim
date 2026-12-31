"""Rendering helpers for IV deep dive HTML output.

Functions that produce HTML fragments (hover text, tier badges, matchup
bullets, etc.) for injection into the interactive deep dive page.  Pure
HTML generation -- no simulation or analysis logic.
"""
import hashlib
import html as _html
import json
import re

from dataclasses import dataclass, field
from typing import Optional

import deep_dive_analysis as analysis
from gopvpsim.anchors import derive_short_name
from gopvpsim.battle import WIN_RATING
from render_article import format_block_attribution, format_body
from auto_gen_narrative import classify_atk_weight, atk_weight_tip


# ---------------------------------------------------------------------------
# Shared data types and utilities
# ---------------------------------------------------------------------------


@dataclass
class AnalysisContext:
    """Read-only bundle of pre-computed data for analysis section renderers.

    Built once by ``generate_analysis_sections`` in deep_dive.py, then
    passed to each ``render_*`` function in this module.  No renderer
    mutates the context (``anchor_passing_sink`` is populated as a
    documented side-effect by the results renderer).
    """
    data_obj: dict
    scores_flat: list
    nIvs: int
    nS: int
    nO: int
    scenarios: list
    opponents: list
    opp_iv_mode: str
    opp_label: str
    moveset_idx: int
    moveset_label: str
    ref_iv: int
    ref_atk: float
    ref_def: float
    score_arrays: dict
    scene_ranks: list
    avg_ranks: list
    avg_scores: list
    ranked: list
    flips: dict
    flip_summary: list
    flip_map: dict
    hp_list: list
    anchor_flip_records: list
    all_matchup_boundaries: list
    effective_tiers: list
    has_toml_tiers: bool
    slayer_iter_result: Optional[dict]
    resolved_anchors_top: list
    opp_info_cache: dict
    focal_types: list
    focal_moves: list
    anchor_passing_sink: Optional[dict]


# ---------------------------------------------------------------------------
# Tooltip registry (deduplicate title= attribute values)
# ---------------------------------------------------------------------------
# A single Oinkologne GL dive emits ~87k title= attributes but only
# ~1.6k unique values (every anchor-tag badge carries the same tooltip
# across hundreds of IV cells). Rather than interpolate the full text
# inline, the renderer registers each tooltip here and emits
# data-t="<short-id>". At page load a DOMContentLoaded pass looks up
# DATA.tooltips[id] and sets the .title attribute on each tagged node.
#
# Saves ~18 MB on an Oinkologne-shape dive, ~300 KB on a Tinkaton-shape
# dive. See docs/s11_html_size_audit.md for full budget.


class _TooltipRegistry:
    # Base-62 alphabet starting with letters; 62^2=3844 so the common
    # case (~1.6k unique tooltips) is covered by 2-char ids.
    _ALPHA = (
        'abcdefghijklmnopqrstuvwxyz'
        'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
        '0123456789'
    )

    def __init__(self):
        self._by_text: dict[str, str] = {}
        self._ordered: list[str] = []

    def reset(self) -> None:
        self._by_text.clear()
        self._ordered.clear()

    def register(self, text: str) -> str:
        if not text:
            return ''
        cached = self._by_text.get(text)
        if cached is not None:
            return cached
        sid = self._encode(len(self._ordered))
        self._ordered.append(text)
        self._by_text[text] = sid
        return sid

    @classmethod
    def _encode(cls, n: int) -> str:
        a = cls._ALPHA
        if n < len(a):
            return a[n]
        out = []
        while n:
            out.append(a[n % len(a)])
            n //= len(a)
        return ''.join(reversed(out))

    def dump(self) -> dict[str, str]:
        return {self._encode(i): t for i, t in enumerate(self._ordered)}


_TOOLTIPS = _TooltipRegistry()


def reset_tooltip_registry() -> None:
    _TOOLTIPS.reset()


def dump_tooltip_registry() -> dict[str, str]:
    return _TOOLTIPS.dump()


def tooltip_attr(text: str) -> str:
    """Return ' data-t="<sid>"' for interpolation into an open HTML tag.

    Registers `text` in the module-global registry; deep_dive.py dumps
    the registry into DATA.tooltips at emit time, and runtime JS maps
    data-t back to el.title on DOMContentLoaded.

    Returns '' if text is falsy, so callers can interpolate
    unconditionally without guard logic.
    """
    if not text:
        return ''
    return f' data-t="{_TOOLTIPS.register(text)}"'


# ---------------------------------------------------------------------------
# Opponent color-coding
# ---------------------------------------------------------------------------

_OPP_COLORS = [
    'var(--opp-1)', 'var(--opp-2)', 'var(--opp-3)', 'var(--opp-4)',
    'var(--opp-5)', 'var(--opp-6)', 'var(--opp-7)', 'var(--opp-8)',
    'var(--opp-9)', 'var(--opp-10)', 'var(--opp-11)', 'var(--opp-12)',
]


def _opp_color(name):
    """Deterministic color for an opponent name (case-insensitive).

    Hashes the *gamemaster* name (not the prettified display name) so
    the colour stays stable across the 2026-05-17 shadow/regional
    renaming convention. ``Forretress (Shadow)`` and
    ``Shadow Forretress`` always read the same colour because both
    map to the same gamemaster ``speciesName`` upstream.
    """
    h = int(hashlib.md5(name.lower().encode()).hexdigest(), 16)
    return _OPP_COLORS[h % len(_OPP_COLORS)]


def _opp_b(name):
    """Wrap an opponent name in a colored <b> tag.

    Display text is run through ``pretty_species`` so the rendered
    name follows the modifier-first convention (`Shadow Forretress`,
    `Galarian Corsola`, etc.). The color hash still uses the
    gamemaster name for stability across the rename.
    """
    from gopvpsim.display import pretty_species
    return f'<b style="color:{_opp_color(name)}">{pretty_species(name)}</b>'


def _opp_link(name):
    """Opponent name as a colored deep link to its ``#opp-<slug>`` anchor.

    Same color + pretty-name treatment as ``_opp_b``, wrapped in an
    ``<a href="#opp-<slug>">``. ``opp_slug`` is canonical across naming
    variants so the href matches the id emitted by the opponent-threats
    rows/hoists. Embedded-dive only: those anchors only exist in the dive
    page, so shared/article renderers must not use this.
    """
    return (f'<a class="dd-opp-link" href="#opp-{opp_slug(name)}">'
            f'{_opp_b(name)}</a>')


def _opp_strong(color_key, display_text=None):
    """Wrap text in a colored <strong> tag using the opponent's color.

    If ``display_text`` isn't supplied, the prettified form of
    ``color_key`` is used as the visible text. The color hash always
    uses the raw ``color_key`` for stability.
    """
    from gopvpsim.display import pretty_species
    if display_text is None:
        display_text = pretty_species(color_key)
    return f'<strong style="color:{_opp_color(color_key)}">{display_text}</strong>'


# ---------------------------------------------------------------------------
# Deep dive CSS
# ---------------------------------------------------------------------------

# Checkbox-hack "+N more"/"less" inline expander, shared by the dive card's
# coverage lists and the flip summaries (prose_flip_summary). Page-global so the
# flip toggles work even on a dive page that renders no card. Single source: the
# standalone card (deep_dive_card.render_card_html) imports this same constant,
# and the dive-page card injection (CARD_CSS) deliberately omits these rules so
# they appear exactly once per page. ASCII only.
COVER_TOGGLE_CSS = """
.cover-toggle { position:absolute; opacity:0; width:0; height:0; }
.cover-rest { display:none; }
.cover-toggle:checked ~ .cover-rest { display:inline; }
.cover-more { color:var(--accent); cursor:pointer; white-space:nowrap;
  text-decoration:underline; text-decoration-style:dotted; }
.cover-more .cm-hide { display:none; }
.cover-toggle:checked ~ .cover-more .cm-show { display:none; }
.cover-toggle:checked ~ .cover-more .cm-hide { display:inline; }
"""


def cover_toggle_html(head, rest_text, n_more, cid):
    """Inline no-JS "+N more"/"less" expander (checkbox-hack), styled by
    COVER_TOGGLE_CSS. Single markup source shared by the dive card's coverage
    lists (deep_dive_card: _cover_html / _bar_cover_html) and the flip summaries
    (prose_flip_summary). ``head`` is always visible; ``rest_text`` (including
    its own leading ", ") is revealed when toggled; ``cid`` must be page-unique.
    """
    return (f'{head}<input type="checkbox" class="cover-toggle" id="{cid}">'
            f'<span class="cover-rest">{rest_text}</span>'
            f'<label class="cover-more" for="{cid}">'
            f'<span class="cm-show"> +{n_more} more</span>'
            f'<span class="cm-hide"> less</span></label>')


DEEP_DIVE_CSS = """
.dd-section { background: var(--surface); padding: 16px 20px; border-radius: 8px; margin: 20px 0; }
.dd-h2 { color: var(--title); font-size: 1.3rem; margin: 0 0 12px 0; border-bottom: 1px solid var(--border); padding-bottom: 6px; }
.dd-h3 { color: var(--accent); font-size: 1rem; margin: 14px 0 8px 0; }
.dd-table { border-collapse: collapse; margin: 8px 0 12px; font-size: 0.82rem; width: 100%; }
.dd-table.dd-narrow { width: auto; }
/* The three clusters tables are wider than the column they sit in --
   2,034 px inside 1,140 px on the shadow page -- and since round 9 put
   that body inside "Which one to build?" their overflow made the whole
   section scroll sideways. Each scrolls in its own box instead
   (CLAUDE.md's table convention; 2026-09-19 round-10 review). */
.dd-mc-wide { overflow-x: auto; max-width: 100%; }
.dd-table th, .dd-table td { padding: 4px 8px; border: 1px solid var(--border); text-align: left; }
.dd-table th { background: var(--surface-2); color: var(--accent); font-weight: 600; }
.dd-table td { background: var(--surface-2); }
.dd-table tr:hover td { background: var(--surface); }
.dd-gain { color: var(--win); }
.dd-loss { color: var(--loss); }
.dd-strong { font-weight: 700; color: var(--notable); }
.dd-rank-good { color: var(--win); font-weight: 600; }
.dd-rank-bad { color: var(--loss); }
.dd-small { font-size: 0.82rem; color: var(--text-muted); margin: 4px 0; }
.dd-callout { --sidebar-color: var(--accent); --sidebar-width: 3px;
  background: var(--surface-2); padding: 8px 12px 8px 16px; margin: 10px 0;
  border-radius: 0 4px 4px 0; font-size: 0.85rem; }
.dd-badge { display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 0.75rem; font-weight: 600; }
.dd-methods-dl { margin: 8px 0; }
.dd-methods-dl dt { color: var(--accent); font-weight: 600; margin-top: 8px; }
.dd-methods-dl dd { margin-left: 16px; font-size: 0.88rem; color: var(--text-muted); }
.dd-flip-detail { margin: 6px 0; }
.dd-flip-detail summary { cursor: pointer; padding: 4px 0; font-size: 0.9rem; }
.dd-flip-detail summary:hover { color: var(--accent); }
.dd-rec-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(480px, 100%), 1fr)); gap: 12px; margin: 12px 0; }
/* Phone widths: a table wider than the screen scrolls inside its own box
   instead of widening the page (the page carries a viewport tag). */
@media (max-width: 700px) {
  .dd-table { display: block; overflow-x: auto; max-width: 100%; }
}
.dd-rec-card { background: var(--surface-2); border: 1px solid var(--border-2); border-radius: 6px; padding: 12px; }
.dd-rec-card h4 { color: var(--title); margin: 0 0 6px; font-size: 1rem; }
.dd-rec-card p { margin: 3px 0; font-size: 0.88rem; }
.dd-prose { font-size: 0.88rem; color: var(--text-muted); margin: 4px 0 8px 0; font-style: italic; }
.dd-threshold-list { list-style: none; padding: 0; margin: 8px 0; }
.dd-threshold-list li { --sidebar-color: var(--border); --sidebar-width: 2px;
  padding: 4px 0 4px 14px; margin: 4px 0; font-size: 0.88rem; }
.dd-threshold-list .dd-loss-item { --sidebar-color: var(--loss); }
/* Opponent-centric "Threats where your IV matters" view */
.dd-shield-grid { display:inline-table; border-collapse:collapse; margin:0 0 0 10px;
  vertical-align:middle; font-size:0.72rem; }
.dd-shield-grid th, .dd-shield-grid td { width:1.4em; height:1.4em; text-align:center;
  border:1px solid var(--border); padding:1px 3px; }
.dd-shield-grid th { color:var(--text-muted); background:var(--surface-2); font-weight:600; }
.dd-sg-win { color:var(--win); background:var(--cell-win-bg); }
.dd-sg-loss { color:var(--loss); background:var(--cell-loss-bg); }
.dd-sg-na { color:var(--text-muted); }
.dd-sg-row { color:var(--text-muted); }
.dd-spread-grid td, .dd-spread-grid th:not(:first-child) { text-align:center; }
.dd-opp-row { border-bottom:1px solid var(--border); padding:4px 0; }
.dd-opp-detail { padding:4px 0 8px 14px; }
.dd-opp-name { font-weight:600; min-width:150px; display:inline-block; }
.dd-opp-chip { display:inline-block; font-size:0.78rem; padding:1px 8px;
  border-radius:10px; margin:1px 4px 1px 0; background:var(--surface-2); }
.dd-opp-chip-win { color:var(--win); }
.dd-opp-chip-lose { color:var(--text-muted); }
.dd-opp-build { color:var(--notable); font-size:0.78rem; font-weight:600;
  margin-left:6px; }
.dd-opp-label { color: var(--text-muted); font-size: 0.75rem; }
.dd-slayer-top td { background: var(--surface-2); }
.dd-slayer-top td:first-child { border-left: 3px solid var(--accent); }
.dd-slayer-hidden { display: none; }
.dd-slayer-hidden.dd-slayer-shown { display: table-row; }
.dd-slayer-toggle { background:var(--surface-2); color:var(--accent); border:1px solid var(--border-2);
  padding:4px 10px; border-radius:4px; cursor:pointer; font-size:0.8rem;
  margin-top:4px; }
.dd-slayer-toggle:hover { background:var(--border-2); color:var(--text); }
.dd-anchor-tag { display:inline-block; background:var(--surface-2); color:var(--rarity-common);
  padding:1px 6px; border-radius:3px; font-size:0.72rem; margin:1px 2px 1px 0;
  font-family:monospace; cursor:help; }
.dd-anchor-tag:hover { background:var(--border-2); color:var(--text); }
.dd-anchor-tag.dd-tag-rare { background:var(--surface-2); color:var(--rarity-rare); }
.dd-anchor-tag.dd-tag-rare:hover { background:var(--border-2); color:var(--text); }
.dd-anchor-tag.dd-tag-uncommon { background:var(--surface-2); color:var(--rarity-uncommon); }
.dd-anchor-tag.dd-tag-uncommon:hover { background:var(--border-2); color:var(--text); }
.dd-anchor-tag-count { color:var(--notable); font-weight:600; }
.dd-anchor-tags-cell { max-width: 480px; }
.dd-anchor-tags-cell .dd-anchor-tag { vertical-align: baseline; }
/* The badges live inside an inner <div> rather than directly in the <td>
   because <td> uses display: table-cell, which silently ignores max-height
   in every major browser. Capping the cell to ~2 lines requires a real
   block-level wrapper. The wrapper itself is click-toggleable: clicking
   anywhere on the cell whitespace flips that one cell between compact
   and expanded; clicking a specific badge triggers its hover tooltip
   instead (badges keep cursor:help to signal hover-only). */
.dd-anchor-tags-inner { white-space: normal; line-height: 1.5;
  cursor: pointer; }
/* Compact mode: cap tag cells at ~2 lines so survivor rows stay readable.
   The "Expand all tags" toggle in the slayer section header removes this
   class from every inner div to reveal the full badge wall. */
.dd-anchor-tags-inner.dd-tags-compact { max-height: 3em; overflow: hidden;
  position: relative; }
.dd-anchor-tags-inner.dd-tags-compact::after { content: ""; position: absolute;
  bottom: 0; left: 0; right: 0; height: 1.5em; pointer-events: none;
  background: linear-gradient(transparent, var(--surface)); }
.dd-tags-toggle { background:var(--surface-2); color:var(--accent); border:1px solid var(--border-2);
  padding:4px 10px; border-radius:4px; cursor:pointer; font-size:0.8rem;
  margin:6px 0; }
.dd-tags-toggle:hover { background:var(--border-2); color:var(--text); }
/* Notable IVs section: dd-notable-only is a section-level class that
   hides every dd-not-notable card. The header checkbox toggles the
   class via ddNotableToggle(); default state is "only notable". */
.dd-notable-only .dd-not-notable { display: none; }
.dd-rec-card.dd-notable { border-color: var(--notable); }
/* Per-card "Show all N" expand: overflow members render with
   dd-iv-hidden and become visible when ddNotableExpand() adds
   dd-iv-shown. Same pattern as the slayer-card row expand. */
.dd-rec-card .dd-iv-hidden { display: none; }
.dd-rec-card .dd-iv-hidden.dd-iv-shown { display: block; }
.dd-iv-toggle { background:var(--surface-2); color:var(--accent); border:1px solid var(--border-2);
  padding:4px 10px; border-radius:4px; cursor:pointer; font-size:0.8rem;
  margin-top:6px; }
.dd-iv-toggle:hover { background:var(--border-2); color:var(--text); }
/* Atk-weight badges on Notable IV member rows. Classifies each spread
   as rank-1 / no-atk / slight / heavy / bulk-max / atk-tilt relative
   to the stat-product-max IV (RyanSwag T2 vocabulary). Muted colors
   so badges read as annotation, not emphasis. */
.dd-atk-weight { display:inline-block; padding:1px 7px; border-radius:3px;
  font-size:0.72rem; font-weight:500; text-transform:lowercase;
  margin-left:6px; letter-spacing:0.02em; cursor:help; }
.dd-atk-weight-rank-1 { background:var(--surface-2); color:var(--catw-rank1); }
.dd-atk-weight-no-atk-weight { background:var(--surface-2); color:var(--catw-none); }
.dd-atk-weight-slight-atk-weight { background:var(--surface-2); color:var(--catw-slight); }
.dd-atk-weight-heavy-atk-weight { background:var(--surface-2); color:var(--catw-heavy); }
.dd-atk-weight-bulk-max { background:var(--surface-2); color:var(--catw-bulk); }
.dd-atk-weight-atk-tilt { background:var(--surface-2); color:var(--catw-tilt); }
/* Envelope-position tag (category-level, sits right after the card
   subtitle). Colored by shape: rider-top/elev = above band (green
   family), rider-bottom/dep = below band (red family). The numeric
   detail lives in the title= tooltip. */
.dd-env-tag { font-size:0.82rem; margin:2px 0 4px; padding:3px 8px;
  border-radius:3px; border-left:3px solid transparent; cursor:help;
  display:inline-block; }
.dd-env-rider-top    { background:var(--surface-2); color:var(--env-top); border-left-color:var(--env-top); }
.dd-env-elev-crosser { background:var(--surface-2); color:var(--env-elev); border-left-color:var(--env-elev); }
.dd-env-dep-crosser  { background:var(--surface-2); color:var(--env-dep); border-left-color:var(--env-dep); }
.dd-env-rider-bottom { background:var(--surface-2); color:var(--env-bottom); border-left-color:var(--env-bottom); }
/* B1: the auto-gen Flavor Guide prose, folded in as the IV
   Recommendations section intro (italic lead-in). When the narrative
   zone div lands inside it, drop its heavy sidebar so it reads as inline
   intro prose, not a sub-zone. */
.dd-iv-rec-intro { font-size: 0.92rem; font-style: italic; color: var(--text-muted);
  margin: 8px 0 16px; line-height: 1.55; }
.dd-iv-rec-intro .dd-narrative-zone { padding-left: 0; margin: 6px 0; }
.dd-iv-rec-intro .dd-narrative-zone::before { display: none; }
/* Opponent-name deep links (tier-card coverage + stealable bucket). */
.dd-opp-link { text-decoration: none; border-bottom: 1px dotted currentColor; }
.dd-opp-link:hover { border-bottom-style: solid; }
.dd-eff-crown { cursor: help; position: relative; }
.dd-eff-crown:hover::after { content: "Efficient IV: no other spread beats it on attack, defense and HP at once"; position: absolute; left: 1.1em; top: -0.3em; z-index: 30; white-space: nowrap; background: var(--surface); color: var(--text); border: 1px solid var(--border); border-radius: 4px; padding: 3px 7px; font-size: 11px; font-style: normal; font-weight: normal; pointer-events: none; }
.dd-steal-block { margin: 6px 0; }
.dd-collapsible { margin: 4px 0; }
.dd-collapsible > summary { list-style: none; }
.dd-collapsible > summary::-webkit-details-marker { display: none; }
.dd-collapsible > summary::before { content: "\\25b6"; display: inline-block;
  margin-right: 6px; font-size: 0.7em; transition: transform 0.15s; color: var(--accent); }
.dd-collapsible[open] > summary::before { transform: rotate(90deg); }
.dd-expert-zone { --sidebar-color: var(--callout-expert);
  padding: 10px 0 10px 20px; margin: 16px 0; }
.dd-expert-zone h3 { color: var(--notable); margin: 0 0 10px 0; }
.dd-expert-source { color: var(--text-muted); font-size: 0.82rem; font-style: italic; margin: 0 0 12px 0; }
.dd-expert-anchors { margin: 10px 0; }
.dd-expert-anchors li { margin: 4px 0; }
.dd-narrative-zone { --sidebar-color: var(--zone-narrative);
  padding: 12px 0 12px 20px; margin: 20px 0; }
.dd-narrative-prose { font-size: 0.9rem; color: var(--text); line-height: 1.6; margin: 6px 0; }
.dd-narrative-rec { color: var(--win); font-weight: 600; }
.dd-narrative-loss { color: var(--loss); font-size: 0.88rem; font-style: italic; margin: 8px 0 4px 0; }
.dd-sim-zone { --sidebar-color: var(--callout-auto);
  padding: 10px 0 10px 20px; margin: 16px 0; }
.dd-sim-zone > h3 { color: var(--accent); margin: 0 0 10px 0; }
.dd-species-narrative { margin: 20px 0; }
/* Collapsed-by-default narrative wrapper so the Plotly scatter (the
 * dive's centerpiece) lands at the top of the page; readers expand
 * for prose. The summary line sits where the old H2/H3 headers
 * would have been and inherits the same gold accent. */
.dd-species-narrative-details > summary {
  cursor: pointer;
  color: var(--notable);
  font-weight: 600;
  font-size: 1.0rem;
  padding: 6px 0 6px 20px;
  list-style: none;
}
.dd-species-narrative-details > summary::-webkit-details-marker { display: none; }
.dd-species-narrative-details > summary::before {
  content: "▸ ";
  display: inline-block;
  transition: transform 0.15s ease-out;
}
.dd-species-narrative-details[open] > summary::before {
  content: "▾ ";
}
.dd-species-narrative-details > summary:hover { color: var(--notable); }
.dd-species-narrative .dd-narrative-block {
  --sidebar-color: var(--callout-expert);
  padding: 10px 0 10px 20px;
  margin: 8px 0;
}
.dd-species-narrative .dd-narrative-block.authored-ai {
  --sidebar-color: var(--callout-ai);
}
.dd-species-narrative .dd-narrative-block.authored-auto {
  --sidebar-color: var(--callout-auto);
}
.dd-species-narrative .dd-narrative-block > h2,
.dd-species-narrative .dd-narrative-block > h3 {
  color: var(--sidebar-color);
  margin: 0 0 8px 0;
}
.dd-species-narrative .dd-narrative-block > h2 { font-size: 1.15rem; }
.dd-species-narrative .dd-narrative-block > h3 { font-size: 1.0rem; }
.dd-species-narrative p { margin: 8px 0; }
.dd-species-narrative .narrative-attribution { color: var(--text-muted);
  font-size: 0.82rem; margin: 6px 0 0 0; font-style: italic; }

/* ==== Shared sidebar pattern (2026-04-19 refactor) ====
 * Any element in the selector list below gets a rounded-cap
 * pseudo-element sidebar on its left edge instead of a hand-written
 * border-left. The bar is drawn by ::before as an absolutely-
 * positioned rectangle with border-radius, inset 4px from the top
 * and bottom of the element's padding box so adjacent elements
 * with the same colour still read as distinct blocks.
 *
 * Adding a new zone class: add the class name to all three selector
 * lists (base, ::before, none for colour - use --sidebar-color
 * directly in the class's own rule), then set --sidebar-color in
 * that class's own definition. Optional: --sidebar-width override
 * (defaults to 4px) for narrower nested bars.
 *
 * Kept here as a grouped block, adjacent to each zone's
 * semantic/padding rules above, so a single grep for a zone name
 * lands on both the class definition and the shared pattern. */
.dd-expert-zone,
.dd-narrative-zone,
.dd-sim-zone,
.dd-callout,
.dd-species-narrative .dd-narrative-block,
.dd-threshold-list li {
  position: relative;
  border-left: none;
}
.dd-expert-zone::before,
.dd-narrative-zone::before,
.dd-sim-zone::before,
.dd-callout::before,
.dd-species-narrative .dd-narrative-block::before,
.dd-threshold-list li::before {
  content: "";
  position: absolute;
  left: 0;
  top: 4px;
  bottom: 4px;
  width: var(--sidebar-width, 4px);
  border-radius: calc(var(--sidebar-width, 4px) / 2);
  background: var(--sidebar-color, var(--text-muted));
}
""" + COVER_TOGGLE_CSS

# Shared compare-panel stylesheet (DRY review 2026-08-05 entry 15,
# js-py-cmp-css). ONE source for the .cmp-* classes that the shared
# scripts/cmp_panels.js emits, spliced verbatim into BOTH hosts:
#
#   * the deep dive        -- scripts/deep_dive.py (page <style>)
#   * the ML / IV guide    -- scripts/render_iv_envelope_article.py style()
#
# It used to be two hand-maintained copies ("ported from the deep-dive's
# .cmp-* rules"), which is exactly the arrangement that lets one page's
# panels drift after a JS change lands. Edit HERE, never per host.
#
# Hosts may append their OWN overrides after this block (same specificity,
# later wins) for genuinely page-local concerns -- the guide re-sizes in em
# and cancels its article stylesheet's generic table borders/backgrounds.
# tests/test_cmp_panel_css.py pins that every class cmp_panels.js emits is
# styled here, that both hosts emit this text verbatim and keep no second
# copy, and that the guide's overrides only restyle classes defined here.
# Leading brace-free (no f-string): the dive splices it as {rendering
# .CMP_PANEL_CSS} inside an f-string, so it must carry single braces. ASCII
# only.
CMP_PANEL_CSS = """\
  /* Shared compare panels (scripts/cmp_panels.js), single-sourced from
     CMP_PANEL_CSS in scripts/deep_dive_rendering.py -- the deep dive and the
     ML IV guide emit this same block, so edit it there, not per page. */
  .cmp-panel { background:var(--surface-2); border:1px solid var(--border-2); border-radius:2px;
    padding:11px 14px; margin:0 0 14px; }
  .cmp-panel h4 { margin:0 0 3px; font-size:0.86rem; }
  .cmp-flip-h { color:var(--flip); } .cmp-marg-h { color:var(--accent-2); }
  .cmp-psub { font-size:0.74rem; color:var(--text-muted); margin:0 0 9px; }
  .cmp-tbl { border-collapse:collapse; width:100%; font-size:0.82rem; }
  .cmp-tbl th, .cmp-tbl td { text-align:left; padding:5px 9px;
    border-bottom:1px solid var(--bar-track); white-space:nowrap; }
  .cmp-tbl th { color:var(--text-muted); font-weight:600; font-size:0.74rem; }
  .cmp-m { color:var(--text); }
  /* Per-build result cells link to their pvpoke battle; inherit the win/loss
     color so the cell still reads as a result, with a hover underline cue. */
  a.cmp-cell-a { color:inherit; text-decoration:none; }
  a.cmp-cell-a:hover { text-decoration:underline; }
  .cmp-win { color:var(--win); font-weight:700; }
  .cmp-lose { color:var(--loss); font-weight:700; }
  .cmp-tie { color:var(--tie); font-weight:700; }
  /* Unified compare table: scrolling box, sticky header, tier dividers. The
     bottom-fade gradient is host-specific and NOT part of this block -- the
     guide wires .at-bottom and adds it locally; the dive has no scroll-fade
     wiring, so its scroll region stays plain. */
  .cmp-count { font-size:.72em; font-weight:600; color:var(--text-muted);
               text-transform:none; letter-spacing:0; }
  .cmp-bbhint { font-size:.72em; font-weight:600; color:var(--flip);
                text-transform:none; letter-spacing:0; cursor:help; }
  .cmp-scroll-wrap { position:relative; }
  .cmp-scroll { max-height:62vh; overflow-y:auto; border:1px solid var(--border-2);
                border-radius:2px; }
  .cmp-scroll thead th { position:sticky; top:0; z-index:2; background:var(--surface-2); }
  .cmp-case { color:var(--text-muted); }
  .cmp-celltext { display:block; margin-bottom:3px; }
  /* tier divider pins just below the column header. top is in EM of the td's
     own .74em font, so the header height (~28px ~= 2.75 of those em) maps to
     ~2.75em; the header's higher z-index covers any sub-px overlap cleanly. */
  .tier-row td { position:sticky; top:2.75em; z-index:1; background:var(--callout-bg);
                 color:var(--callout-strong); font-weight:700; font-size:.74em;
                 text-transform:uppercase; letter-spacing:.05em; padding:4px 9px; }
  .cmp-flip { color:var(--flip); }
  .cmp-altmark { opacity:0.5; font-weight:400; }
  .cmp-more { color:var(--text-muted); font-size:0.76rem; font-style:italic;
    cursor:pointer; text-decoration:underline dotted; }
  .cmp-more:hover { color:var(--text); }
  .cmp-tbl tr.cmp-xtra { display:none; }
  .cmp-tbl.cmp-all tr.cmp-xtra { display:table-row; }
  .cmp-bar { display:inline-block; vertical-align:middle; width:64px; height:9px;
    background:var(--bar-track); border-radius:2px; overflow:hidden; margin-right:6px; }
  .cmp-bar > span { display:block; height:100%; background:var(--win); }
  .cmp-bar.lo > span { background:var(--tie); }
  .cmp-bar.loss { display:flex; justify-content:flex-end; }
  .cmp-bar.loss > span { flex:none; background:var(--loss); }
  .cmp-hpv { font-size:0.76rem; color:var(--text-muted); }
  .cmp-env { font-size:0.72rem; color:var(--energy); }
  .cmp-leg { font-size:0.72rem; color:var(--text-muted); margin-top:5px; }"""


def parse_mode(composite_mode):
    """Decompose a composite mode string into (opp_iv_mode, bait_mode).

    Accepted forms:
      'pvpoke'           -> ('pvpoke', 'bait')     # bait-on default
      'rank1'            -> ('rank1',  'bait')
      'pvpoke:bait'      -> ('pvpoke', 'bait')
      'pvpoke:nobait'    -> ('pvpoke', 'nobait')
      'rank1:nobait'     -> ('rank1',  'nobait')
      'pvpoke:nobait:e1' -> ('pvpoke', 'nobait')   # energy tag ignored here

    Legacy callers that only know the opp-iv axis can pass
    ``'pvpoke'``/``'rank1'`` and get the bait-on default. The energy-lead
    tag (``:eN``) is parsed separately via ``parse_energy`` so the
    many existing 2-tuple call sites stay unchanged.
    """
    parts = composite_mode.split(':')
    bait = 'nobait' if 'nobait' in parts[1:] else 'bait'
    return parts[0], bait


def parse_energy(composite_mode):
    """Energy-lead axis value from a composite mode string, in FAST-MOVE
    MULTIPLES (not raw energy): 'pvpoke:e1' -> 1 means "one fast move of
    stored energy". 0 (no tag) is the cold-start default. Fast-move
    multiples keep mode keys uniform across movesets whose fast moves
    generate different energy; the sweep converts to raw energy."""
    for p in composite_mode.split(':')[1:]:
        if len(p) > 1 and p[0] == 'e' and p[1:].isdigit():
            return int(p[1:])
    return 0


def parse_policy(composite_mode):
    """Strategy-tier axis from a composite mode string: ':pogodives' ->
    'pogodives' (the tier-3 overlay, docs/cramorant_policy_plan.md),
    else 'pvpoke' (the default tier). Parsed separately like
    ``parse_energy`` so the existing 2-tuple ``parse_mode`` call sites
    stay unchanged."""
    return ('pogodives' if 'pogodives' in composite_mode.split(':')[1:]
            else 'pvpoke')


def compose_mode(opp_iv_mode, bait_mode='bait', energy_lead=0,
                 policy='pvpoke'):
    """Inverse of ``parse_mode``/``parse_energy``/``parse_policy``.
    Bait-on, energy-0 and the pvpoke tier collapse to the bare opp-iv
    form so existing keys (e.g. ``f'{mi}_pvpoke'``) stay unchanged when
    those axes aren't swept."""
    mode = opp_iv_mode
    if bait_mode == 'nobait':
        mode += ':nobait'
    if energy_lead:
        mode += f':e{energy_lead}'
    if policy != 'pvpoke':
        mode += f':{policy}'
    return mode


def analysis_mode(state):
    """The composite mode a dive's analysis was computed from (Phase 2,
    thresholds, slayer floor): ``state['analysis_mode']``, or for a blob
    baked before that field, ``state['opp_iv_modes'][0]``. That fallback is
    the mode those dives analysed only for a ``--bait on/both --policy
    pvpoke/both`` dive; an old ``--bait off`` or ``--policy pogodives`` blob
    analysed ``'pvpoke'`` (or its rank1 twin), which is not in its
    opp_iv_modes. A new blob of those configurations records an
    analysis_mode that is not in opp_iv_modes either."""
    return state.get('analysis_mode') or state['opp_iv_modes'][0]


def _recorded_analysis(obj, default_modes=None):
    """``(page modes, recorded analysis mode or None)`` of a replay state
    (``opp_iv_modes`` / ``analysis_mode``) or a page data object
    (``oppIvModes`` / ``analysisMode``, which generate_interactive_html
    sets from the state while it renders and drops before writing DATA)."""
    if 'opp_iv_modes' in obj:
        return list(obj['opp_iv_modes']), obj.get('analysis_mode')
    modes = obj.get('oppIvModes') or default_modes or ['pvpoke']
    return list(modes), obj.get('analysisMode')


def analysis_modes(obj, default_modes=None):
    """The page modes the analysis reads: those of the analysis tier.

    ``obj`` is a replay state or a page data object. Every analysis loop
    over modes (flip lines, census boundaries, anchor-flip records, the
    brief's other-mode holds, ...) iterates this and not the page's whole
    mode list, so a both-tier page's analysis never merges PvPoke-tier and
    strat-tier grids (PLAN2 A4; CRITIQUE2 F1). The order is the page's.

    Without a recorded analysis mode (a blob baked before the field) it is
    every page mode, as those dives rendered. When no page mode is of the
    recorded tier (a ``--policy pogodives`` dive analysed on the default
    PvPoke tier) it is every page mode too, as such a dive rendered before
    the field existed. ``default_modes`` stands in for a data object that
    has no ``oppIvModes``."""
    modes, rec = _recorded_analysis(obj, default_modes)
    if not rec:
        return modes
    tier = parse_policy(rec)
    return [m for m in modes if parse_policy(m) == tier] or modes


def analysis_page_mode(obj, default='pvpoke'):
    """The ONE page mode the analysis renders from (the grid of the
    sections, the brief, the which-build section, the mirror population):
    the recorded analysis mode when the page has that grid, else the first
    page mode of its tier (``--bait off`` dives analyse bait-on in Phase 2
    but bake no bait-on grid). Without a recorded mode it is ``default``,
    the mode the caller used before the field existed, so an old blob
    renders as it did."""
    modes, rec = _recorded_analysis(obj)
    if not rec:
        return default
    own = analysis_modes(obj)
    return rec if rec in own else own[0]


# The two plays a two-tier page can show (PLAN2 4.1 / P2), as the page names
# them. Never "PvPoke default": on these pages that means opponent IVs.
PLAY_LABELS = {'pogodives': 'PoGoDives strategy',
               'pvpoke': 'PvPoke strategy'}
# The play's short name, for "Strategy: PoGoDives (both sides)" lines.
PLAY_NAMES = {'pogodives': 'PoGoDives', 'pvpoke': 'PvPoke'}
# The play the analysis was computed on, in the header's "computed on" line.
PLAY_COMPUTED_ON = {'pogodives': 'the PoGoDives strategy',
                    'pvpoke': 'the PvPoke strategy'}
# The toggle's hover help. Hedged (CRITIQUE2 F4): a PvPoke-vs-strat grid
# cannot tell an opponent's better play from the focal's own rule.
PLAY_HELP = ("PvPoke strategy: both sides use PvPoke's battle AI. "
             "PoGoDives strategy: both sides use PvPoke's battle AI plus the "
             "PoGoDives rules. Where a result drops on the PoGoDives "
             "strategy, the cause is usually the opponent playing better, but it can be this Pokemon's own rule taking "
             "a different line; these results cannot tell the two apart.")


def mode_without_policy(mode):
    """``mode`` with its policy tag dropped (``'rank1:nobait:pogodives'`` ->
    ``'rank1:nobait'``; a PvPoke-tier mode comes back unchanged).

    For analysis text that names a mode: a page's analysis reads one tier
    only (``analysis_modes``), and the page says once which play that is
    (P2's "computed on" line), so the text names the opponent-IV, bait and
    energy axes as a PvPoke-analysis page does, and a raw ``:pogodives``
    mode string never reaches the reader."""
    base, bait = parse_mode(mode)
    return compose_mode(base, bait, parse_energy(mode))


def drop_unmarked_strat_modes(state):
    """Drop a replay state's strat modes when it lacks the both-seat marker.

    A blob whose strat grids are both-seat (``sweep.tier_policies``) carries
    ``state['strat_seats'] == 'both'``; blobs baked before that (the two
    Cramorant blobs) hold FOCAL-ONLY strat grids under the same mode strings.
    A re-render of such a blob would present them as the both-seat strat, so
    the re-render paths call this first: it removes those modes from
    ``opp_iv_modes`` and from every mode-keyed dict of each moveset
    (``scores``, ``energy``, their ``_l51`` twins, ``scores_base``), in
    place, and returns the dropped modes (the caller logs them). The
    PvPoke-tier grids are untouched, so the page renders as a single-tier
    PvPoke page. A marked state, or one with no strat modes, is returned
    unchanged (``[]``). Raises ValueError, changing nothing, when every
    mode is an unmarked strat mode (an old ``--policy pogodives`` blob has
    nothing left to render). Export / certifier paths refuse instead
    (``joint_iv_meta.extract``); a page must not silently mix the two."""
    if state.get('strat_seats') == 'both':
        return []
    drop = [m for m in state.get('opp_iv_modes') or []
            if parse_policy(m) == 'pogodives']
    if not drop:
        return []
    if len(drop) == len(state['opp_iv_modes']):
        raise ValueError(
            'every mode of this blob is a strat grid without the '
            "strat_seats == 'both' marker (focal-only); nothing to render")
    state['opp_iv_modes'] = [m for m in state['opp_iv_modes']
                             if m not in drop]
    for md in state.get('moveset_data') or []:
        for value in md.values():
            if isinstance(value, dict):
                for m in drop:
                    value.pop(m, None)
    return drop


def mode_pretty_label(composite_mode):
    """Human-readable label for a composite mode, e.g. for dropdowns."""
    opp_iv, bait = parse_mode(composite_mode)
    opp_label = 'PvPoke Defaults' if opp_iv == 'pvpoke' else 'Rank 1'
    if bait == 'nobait':
        opp_label = f'{opp_label}, no bait'
    energy = parse_energy(composite_mode)
    if energy:
        plural = 's' if energy > 1 else ''
        opp_label = f'{opp_label}, +{energy} fast move{plural} energy'
    if parse_policy(composite_mode) == 'pogodives':
        opp_label = f'{opp_label}, PoGoDives strat'
    return opp_label


# ---------------------------------------------------------------------------
# Python <-> JS wire contract: the strings the bake emits and the shipped JS
# reads back. Each of these had 2-4 hand-typed copies before the 2026-08-05
# DRY review (entry 5); they are now written once here, baked into the page's
# DATA blob by deep_dive.py, and read (never recomputed) by the JS.
# ---------------------------------------------------------------------------

# Separator + best-buddy suffix of the SCORES/ENERGY grid keys ('{mi}_{mode}'
# and its '{mi}_{mode}@51' L51 twin). Pinned against the JS by
# tests/test_js_score_key_parity.py.
SCORE_KEY_SEP = '_'
SCORE_KEY_L51_SUFFIX = '@51'


def score_key(moveset_idx, composite_mode, l51=False):
    """Key of one embedded score/energy grid.

    ``l51`` selects the parallel best-buddy grid the dive embeds alongside
    the league-default one. Mirrored in JS by ``getScoreKeyAt``.
    """
    return (f'{moveset_idx}{SCORE_KEY_SEP}{composite_mode}'
            f'{SCORE_KEY_L51_SUFFIX if l51 else ""}')


def scenario_label(scenario):
    """Canonical shield-scenario label: ``(1, 1)`` -> ``'1v1'``.

    THE shield vocabulary for the dive page (DRY review 2026-08-05 entry
    12, register item R11): every renderer that prints a scenario calls
    this instead of re-forming the label from the tuple, so the page
    cannot show two spellings of one scenario.
    ``tests/test_scenario_vocabulary.py`` pins that no inline f-string copy
    of the format comes back, in either spelling the old code used (indexing
    the tuple, or destructuring it in the loop header first). Bare '0v0'
    literals are out of scope there, as is slayer_cache.py's copy -- that one
    is a cache-key ingredient, not page text. That test file deliberately
    spells the format out, which is why it scans an explicit file list
    (``LABEL_RENDERERS``) rather than all of ``scripts/``. The IV Flavor
    Guide joined that list on 2026-08-08, when its own third spelling
    ('1-1') was converted; the article's ``_scenario_short`` joined too.

    Load-bearing, not cosmetic: it is the key of the matchup-cluster
    payload's ``scens`` map, so the JS overlay silently renders neutral
    points if the two sides ever disagree on the form. Baked into
    ``DATA.scenarioLabels`` for the JS to read.
    """
    return f'{scenario[0]}v{scenario[1]}'


# Split a raw moveset label 'FAST / CM1, CM2' into (fast_id, [charged_ids]).
# The grammar itself lives in deep_dive_analysis -- that module needs it too
# (pretty_moveset / build_move_tuples) and it sits BELOW this one in the
# import graph, so it cannot import back up. Re-exported here because this is
# the name the dive bake and generate_article already import, and because the
# label is a rendering concern: the dive bakes the split result into
# DATA.movesets[i].fast/.charged so the page's pvpoke-link builder never
# re-parses the display string.
parse_moveset_label = analysis.parse_moveset_label


def tier_slug(name):
    """Slug for a tier's ``tier-card-<slug>`` anchor id.

    One rule for three consumers: the dive's tier-card renderer (below),
    the baked ``DATA.tiers[i].slug`` the paste-box JS reads, and
    ``generate_article._tier_card_href``'s deep links into the dive. A
    divergence here is a silent no-op (dead anchor / missing count), not
    an error, so it is pinned by tests rather than caught at runtime.
    """
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')


@dataclass
class IVCategory:
    """A named IV grouping with explicit provenance.

    Abstracts over the several sources of named IV groupings the deep dive
    already produces (anchor-driven slayer categories, stat-cutoff threshold
    tiers, future matchup-conditional categories) so a single renderer can
    surface them all uniformly. Composite categories (intersections of
    multiple parents) are the framework's payoff: ``13/0/11 is the rare
    bulk-floor slayer`` falls out as ``Anchors-First Slayer ∩ Top 5%``
    with one IV.

    Fields are intentionally permissive: a slayer kind populates
    ``source_anchors``, a tier kind populates ``source_tier`` and
    ``stat_cutoffs``, a composite populates ``source_categories``, a
    future matchup kind populates ``matchup_conditions``. The renderer
    inspects whichever fields are set.

    ``member_meta`` carries per-IV info the renderer needs (e.g. mirror
    wins, the original IV triple) without forcing the renderer to plumb
    extra data structures alongside the category list.
    """
    name: str
    kind: str  # 'slayer' | 'tier' | 'structural' | 'composite' | 'matchup'
    members: list  # canonical IV indices, sorted ascending
    description: str = ''
    # Provenance -- exactly which upstream sources built this category.
    source_categories: list = field(default_factory=list)  # composites
    source_anchors: list = field(default_factory=list)     # slayer kinds
    source_tier: object = None                             # tier kinds (str or None)
    # Membership predicates -- declarative; multiple shapes coexist.
    stat_cutoffs: object = None  # dict {'atk', 'def', 'hp'} or None
    matchup_conditions: object = None
    # Per-member info: maps canonical IV index -> dict with whatever
    # the renderer needs (total_wins, avg_score, original triple, etc.).
    member_meta: dict = field(default_factory=dict)




def threshold_desc(thresh):
    """Human-readable description of a threshold."""
    parts = []
    if thresh['attack'] > 0:
        parts.append(f"Atk≥{thresh['attack']}")
    if thresh['defense'] > 0:
        parts.append(f"Def≥{thresh['defense']}")
    if thresh['stamina'] > 0:
        parts.append(f"HP≥{thresh['stamina']}")
    return ', '.join(parts) if parts else '(no requirements)'



def iv_label(data, iv):
    return f"{data['ivA'][iv]}/{data['ivD'][iv]}/{data['ivS'][iv]}"


def efficient_crown_html(data, iv):
    """Crown ("efficient") for a globally Pareto-optimal IV, else ''.

    Reads the precomputed ``ivEfficient`` boolean array (parallel over canonical
    IV indices, built in deep_dive.generate_interactive_html). Per the
    threshold-independence fact, the efficient IVs within any threshold set are
    exactly the globally efficient ones, so this same lookup is correct in every
    qualifying-IV list."""
    eff = data.get('ivEfficient') or []
    if iv < len(eff) and eff[iv]:
        # No per-instance title: the explanation lives once in the .dd-eff-crown
        # CSS tooltip (these crowns number in the hundreds per dive, so a repeated
        # title attribute would bloat the HTML by tens of KB).
        return ' <span class="dd-eff-crown">\U0001F451</span>'
    return ''



def tier_badge_html(data, iv):
    """Show badges for ALL tiers this IV meets, not just the primary one."""
    all_tiers = data.get('ivAllTiers', [])
    if iv < len(all_tiers) and all_tiers[iv]:
        badges = []
        for ti in all_tiers[iv]:
            t = data['tiers'][ti]
            badges.append(f'<span class="dd-badge" style="color:{t["color"]};background:var(--surface-2)">{t["name"]}</span>')
        return ' ' + ' '.join(badges)
    # Fallback to single tier
    ti = data['ivTiers'][iv]
    if ti < 0:
        return ''
    t = data['tiers'][ti]
    return f' <span class="dd-badge" style="color:{t["color"]};background:var(--surface-2)">{t["name"]}</span>'



def _bait_suffix(entry):
    """Return a parenthetical bait-mode suffix for a flip entry, or ''."""
    bm = entry.get('bait_modes', set())
    if bm == {'bait'}:
        return ' (bait only)'
    elif bm == {'nobait'}:
        return ' (no-bait only)'
    return ''


# Per-render counter for unique flip-summary toggle ids. A page can carry
# several flip summaries (one per spread card, plus the flip-detail and
# rec-card contexts), so the ids must not collide. Distinct from the card's
# own ``_toggle_seq`` (cm/sb ids) by the caller-supplied prefix.
_flip_toggle_seq = 0


def prose_flip_summary(flip_data, max_gains=3, max_losses=2, has_bait_axis=False,
                       name_html=None, expandable=False, id_prefix='flip'):
    """Generate a natural-language summary of matchup gains/losses.

    Returns a string like "gains Togekiss 1v2, G. Stunfisk 2v0; loses Steelix 0v2, 1v2".
    ``name_html`` (opp -> html) optionally renders each opponent name as HTML
    (e.g. an escaped #opp-<slug> link for the dive card); when None the names are
    plain text (the default for the dive's own callers, which escape downstream).

    When ``expandable`` is True the remainder beyond max_gains/max_losses is not
    summarized as a static "(+N more)" count but rendered hidden behind a no-JS
    checkbox-hack toggle (a "+N more"/"less" label), mirroring ``_cover_html`` in
    deep_dive_card.py so it matches the sibling coverage control. ``id_prefix``
    namespaces the toggle ids; combined with the module-global counter the ids
    are page-unique. When False the original plain-string behavior is kept.
    """
    def _nm(o):
        return name_html(o) if name_html else o

    def _entry_str(e):
        return f'{_nm(e["opponent"])} {e["scenario"]}{_bait_suffix(e) if has_bait_axis else ""}'

    def _section(verb, items, max_n, sort_key):
        ordered = sorted(items, key=sort_key, reverse=True)
        top = ordered[:max_n]
        rest = ordered[max_n:]
        s = verb + ' ' + ', '.join(_entry_str(e) for e in top)
        if not rest:
            return s
        if not expandable:
            return s + f' (+{len(rest)} more)'
        global _flip_toggle_seq
        _flip_toggle_seq += 1
        cid = f'{id_prefix}{_flip_toggle_seq}'
        tail = ', '.join(_entry_str(e) for e in rest)
        return cover_toggle_html(s, f', {tail}', len(rest), cid)

    parts = []
    gains = flip_data.get('gains', [])
    losses = flip_data.get('losses', [])
    if gains:
        parts.append(_section('gains', gains, max_gains,
                              lambda e: e['iv_score'] - e['ref_score']))
    if losses:
        parts.append(_section('loses', losses, max_losses,
                              lambda e: e['ref_score'] - e['iv_score']))
    return '; '.join(parts) if parts else 'no matchup flips'



def format_stat_cutoffs(cutoffs):
    """Render an IVCategory.stat_cutoffs dict as a human-readable string,
    e.g. ``atk≥128, hp≥139``. Returns '' if no constraints are set."""
    if not cutoffs:
        return ''
    parts = []
    if cutoffs.get('atk'):
        parts.append(f"atk≥{cutoffs['atk']:g}")
    if cutoffs.get('def'):
        parts.append(f"def≥{cutoffs['def']:g}")
    if cutoffs.get('hp'):
        parts.append(f"hp≥{cutoffs['hp']:g}")
    return ', '.join(parts)


def _cutoff_scanner_spec(atk, def_, hp):
    """Stat-cutoff scanner spec for a composite/tier card: the
    {attack, defense, stamina} shape the gobattlekit IV scanner expects.
    Atk/Def round to 2 dp; stamina is an integer. None/0 inputs -> 0."""
    return {
        'attack': round(float(atk or 0), 2),
        'defense': round(float(def_ or 0), 2),
        'stamina': int(hp or 0),
    }


def _scanner_button_html(species, league, card_name, spec):
    """The per-card "Copy for IV scanner" button: a paste-ready gobattlekit
    user-threshold fragment {species: {League: {card-name: spec}}} in the
    shared check_thresholds schema. ``spec`` is either a stat-cutoff dict
    (see _cutoff_scanner_spec) or an explicit IV-list dict
    {attack:0, defense:0, stamina:0, ivs:[[a,d,s], ...]}. Callers gate
    emission (composite needs cutoffs; matchup caps at 300 members) before
    calling. Format confirmed from gobattlekit's user-thresholds loader."""
    scanner_json = _html.escape(
        json.dumps({species: {league.capitalize(): {card_name: spec}}}),
        quote=True)
    return (
        f'<button class="dd-iv-toggle" style="margin:2px 0 6px 0" '
        f'data-scanner-json="{scanner_json}" '
        f'onclick="copyScannerJson(this)" '
        f'title="Copy this card as a gobattlekit user-threshold '
        f'JSON fragment (paste into the IV scanner)">'
        f'Copy for IV scanner</button>\n'
    )


def composite_tradeoff_prose(member_idx, comp_cat, parent_categories, data_obj):
    """Auto-generate the per-member tradeoff prose for a composite category.

    The Annihilape 13/0/11 wording is the literal target:
        "Sole Atk Slayer that also clears the Top 5% bulk floor (HP≥139).
         Trades mirror dominance (45/132 wins, vs 132/132 for the top
         survivors) for the broader-meta bulk floor."

    Inputs:
        member_idx: canonical IV index of the member to describe.
        comp_cat: the composite IVCategory.
        parent_categories: dict of name → IVCategory for the parent
            slayer/tier categories the composite was built from. Used
            to compute the "max wins in cohort" baseline.
        data_obj: for stat lookups (used by callers; this helper itself
            only reads parent_categories).

    Returns a single string sentence (HTML-safe; no tags).
    """
    if not comp_cat.source_categories or len(comp_cat.source_categories) < 2:
        return ''
    slayer_name, tier_name = comp_cat.source_categories[0], comp_cat.source_categories[1]
    slayer_parent = parent_categories.get(slayer_name)
    n_in_comp = len(comp_cat.members)

    # Identity sentence
    if n_in_comp == 1:
        identity = (f"The sole {slayer_name} that also clears "
                    f"the {tier_name} threshold")
    else:
        identity = (f"One of {n_in_comp} {slayer_name} members "
                    f"that also clear the {tier_name} threshold")
    cutoffs = format_stat_cutoffs(comp_cat.stat_cutoffs)
    if cutoffs:
        identity += f" ({cutoffs})"
    identity += '.'

    # Tradeoff sentence - compute against the slayer cohort's max wins.
    tradeoff = ''
    if slayer_parent and slayer_parent.member_meta:
        all_wins = [
            meta.get('total_wins', 0)
            for meta in slayer_parent.member_meta.values()
        ]
        max_wins = max(all_wins) if all_wins else 0
        this_wins = (slayer_parent.member_meta.get(member_idx, {})
                     .get('total_wins', 0))
        if max_wins > 0 and this_wins < max_wins:
            tradeoff = (f" Trades mirror dominance ({this_wins}/{max_wins} wins, "
                        f"vs {max_wins}/{max_wins} for the top {slayer_name} "
                        f"survivors) for the {tier_name} cutoff.")
        elif max_wins > 0 and this_wins == max_wins:
            tradeoff = (f" Carries top {slayer_name} mirror wins "
                        f"({this_wins}/{max_wins}) AND clears the {tier_name} "
                        f"cutoff - no tradeoff.")
    return identity + tradeoff



def matchup_subtitle(cat):
    """Render an IVCategory.matchup_conditions list as a one-line summary
    (e.g. ``rank 1 Lickitung · 0v0 · win`` or ``· no bait`` when nobait).
    Returns '' for non-matchup categories."""
    if not cat.matchup_conditions:
        return ''
    bits = []
    for c in cat.matchup_conditions:
        opp = c.get('opponent', '?')
        opp_iv = c.get('opponent_ivs', '?')
        # A strat-analysis page records its strat modes here; the label is
        # the opponent-IV setting either way (the page names the play once).
        if parse_policy(opp_iv) != 'pvpoke':
            opp_iv = mode_without_policy(opp_iv)
        oppiv_label = ('PvPoke default' if opp_iv == 'pvpoke'
                        else 'rank 1' if opp_iv == 'rank1' else opp_iv)
        scen = c.get('scenario', (0, 0))
        bait = c.get('bait')
        outcome = c.get('outcome', 'win')
        b = f'{oppiv_label} {opp} · {scenario_label(scen)} · {outcome}'
        if bait == 'nobait':
            b += ' · no bait'
        elif bait == 'bait' and 'only' in cat.name:
            b += ' · with bait'
        bits.append(b)
    return ' | '.join(bits)



# ---------------------------------------------------------------------------
# The dive page prints TWO different flip numbers for the SAME opponent, from
# two engines that deliberately stay separate because they answer different
# questions (DRY review 2026-08-05 entry 12, mc-single-stat-flip -- "do NOT
# merge the rules"). Both surfaces label themselves from the pair below, so
# the cross-reference cannot drift apart:
#
#   BOUNDARY  analysis.find_matchup_boundaries -> the "flips at" bullets and
#             cutoff lines rendered in this module. The LOWEST stat target
#             whose split is clean (>=75% of IVs at or above it win the
#             matchup, <=25% below it do). A build target.
#   BEST RULE matchup_clusters.single_stat_flip -> the Matchup clusters
#             section's flip table. The single stat + threshold that most
#             ACCURATELY predicts win/loss across all IVs, misclassifications
#             allowed. A diagnostic / candidate anchor, not a target.
#
# The boundary number is the stricter of the two, so it is normally the
# higher one; a reader who sees them disagree is not looking at a bug.
BOUNDARY_RULE_TIP = (
    'Lowest stat target whose split is clean: at least 75% of the IVs at or '
    'above it win this matchup and at most 25% of the IVs below it do. This '
    'is a build target. The Matchup clusters section lists a "best '
    'single-stat rule" for the same opponents, which answers a different '
    'question (which stat best predicts the matchup) and is usually a lower '
    'number.')
BEST_RULE_TIP = (
    'The single stat and threshold that most accurately predicts win/loss '
    'across all IVs -- misclassifications allowed, so it is a diagnostic and '
    'a candidate anchor, not a build target. The "flips at" cutoffs under '
    '"Threats where your build choice matters" answer the other question '
    '(the lowest cutoff whose 75/25 split is clean) and are usually higher '
    'for the same opponent.')


def render_matchup_boundary_bullets(boundaries, has_bait_axis=False,
                                     toggle_id=None, top_n=10,
                                     emit_opponent_ids=False):
    """Render matchup-flipping boundaries as HTML <li> bullets.

    Format: "141.66 Def + 138 HP flips Medicham (1v1, 1v2 no bait) [85 IVs]"

    When *has_bait_axis* is True and a boundary only fires in one bait
    mode, the scenario string is annotated with "no bait" or "with bait".

    When the energy-lead axis was swept and a boundary never fires from
    a cold start (0 not in its ``energy_modes``), the scenario string is
    annotated with the minimum lead, e.g. "needs +1 fast move energy".
    No kwarg needed: without the axis every record carries
    ``energy_modes == {0}`` and the annotation stays silent.

    When *toggle_id* is set and there are more than *top_n* bullets,
    the excess are hidden behind a show/hide toggle button.

    When *emit_opponent_ids* is True, the first <li> emitted for each
    opponent carries ``id="opp-<slug>"`` so external pages (e.g. the CD
    article's Matchup Delta table) can deep-link directly to that
    opponent's boundary bullet. Duplicate ids are impossible -- the id
    comes from ``opp_anchor_id()``, which is first-mention-wins per
    output file -- but that also means whichever caller runs FIRST
    claims the landing spot, so enabling the flag here would steal
    ``#opp-<slug>`` from the per-opponent rows in
    ``render_opponent_threats_section``.

    No call site currently passes True: the standalone
    "Matchup-Flipping Boundaries" section this flag was written for was
    subsumed by the opponent-threats section, and the only remaining
    call site is the tier-card-nested one, which must not claim the
    anchors. Leave it False unless a new section-level caller needs it.
    """
    lines = []
    for i, b in enumerate(boundaries):
        scen_str = ', '.join(
            scenario_label(s) for s in sorted(b['scenarios']))
        bait_modes = b.get('bait_modes', set())
        if has_bait_axis and len(bait_modes) == 1:
            bait_tag = 'no bait' if 'nobait' in bait_modes else 'with bait'
            scen_str += f' {bait_tag}'
        energy_modes = b.get('energy_modes', set())
        if energy_modes and 0 not in energy_modes:
            _emin = min(energy_modes)
            scen_str += (f', needs +{_emin} fast move'
                         f'{"s" if _emin > 1 else ""} energy')
        hp_str = ''
        if b.get('hp_threshold') is not None:
            hp_str = (f' + <span class="dd-strong">'
                      f'{b["hp_threshold"]} HP</span>')
        stat_label = 'Atk' if b.get('stat') == 'atk' else 'Def'
        hidden = ''
        if toggle_id and i >= top_n:
            hidden = f' class="dd-iv-hidden" data-tier-card="{toggle_id}"'
        opp_id = opp_anchor_id(b['opponent']) if emit_opponent_ids else ''
        lines.append(
            f'<li{hidden}{opp_id}><span class="dd-strong">'
            f'{b["threshold"]:.2f} {stat_label}</span>{hp_str} '
            f'flips {_opp_b(b["opponent"])} '
            f'(<span class="dd-gain">{scen_str}</span>) '
            f'<span class="dd-small">[{b["n_passing"]} IVs]</span></li>'
        )
    if toggle_id and len(boundaries) > top_n:
        n = len(boundaries)
        lines.append(
            f'<button class="dd-iv-toggle" onclick="'
            f"(function(btn){{"
            f"var items=document.querySelectorAll("
            f"'[data-tier-card=&quot;{toggle_id}&quot;]');"
            f"var shown=items.length>0&&"
            f"items[0].classList.contains('dd-iv-shown');"
            f"items.forEach(function(r){{"
            f"r.classList.toggle('dd-iv-shown',!shown);}});"
            f"btn.textContent=shown?"
            f"'Show all {n} boundaries':'Collapse to top {top_n}';"
            f"}})(this)"
            f'">Show all {n} boundaries</button>'
        )
    return lines



def anchor_group_id(parent, opponent, target_stat, move_id):
    """Deterministic short id for an anchor bullet's (parent, opponent,
    target_stat, move_id) group. Used as a DOM attribute so JS can
    look up which of the user's canonical IVs pass this specific
    bullet and fill in a "- yours: 0/15/15, 1/14/15" annotation.
    """
    import hashlib as _hl
    key = '|'.join(str(x) for x in (parent, opponent, target_stat, move_id or ''))
    return 'af-' + _hl.md5(key.encode('utf-8')).hexdigest()[:10]


_OPP_FORM_QUALIFIERS = ('shadow', 'galarian', 'alolan', 'hisuian',
                        'paldean', 'mega')


def opp_slug(name: str) -> str:
    """Slugify an opponent display name to a deep-link anchor id, CANONICAL
    across naming variants so card links and dive anchors agree:
    'Galarian Corsola' and 'Corsola (Galarian)' both -> 'corsola-galarian';
    'Shadow Altaria' and 'Altaria (Shadow)' both -> 'altaria-shadow'. Form
    qualifiers are pulled out wherever they appear and appended in sorted
    order. Plain names are unchanged, and a *display-name* slug is byte-
    identical to the pre-canonicalization output (qualifiers were already
    trailing), so the ``generate_article.py`` Matchup-Delta deep-link contract
    (also via opp_slug) is preserved.
    """
    n = name.lower()
    # 'Oinkologne (Male)' is the default form: pretty_species adds the redundant
    # '(Male)' tag to disambiguate from Female, but the opponent pool anchors it
    # as bare 'Oinkologne'. Drop Male so the card link and the dive anchor agree;
    # Female (the non-default form) stays a distinct slug.
    n = re.sub(r'(^|[^a-z])male([^a-z]|$)', r'\1\2', n)
    quals = []
    for q in _OPP_FORM_QUALIFIERS:
        if re.search(rf'(^|[^a-z]){q}([^a-z]|$)', n):
            quals.append(q)
            n = re.sub(rf'(^|[^a-z]){q}([^a-z]|$)', r'\1\2', n)
    base = re.sub(r'^-|-$', '', re.sub(r'[^a-z0-9]+', '-', n))
    return '-'.join([base] + sorted(quals)) if quals else base


# Per-render registry of opponent anchor ids already emitted on the
# current page. An id="opp-<slug>" must appear exactly once per page
# (duplicate ids are invalid HTML and the browser only jumps to the
# first), so the first section to mention an opponent emits the canonical
# anchor and later mentions skip it. reset_opp_anchor_registry() clears
# this at the start of each page render.
_emitted_opp_anchors: set[str] = set()


def reset_opp_anchor_registry() -> None:
    _emitted_opp_anchors.clear()


def opp_anchor_id(name: str) -> str:
    """Return ` id="opp-<slug>"` (leading space) the first time an opponent
    is mentioned per render, '' on later mentions (de-dup + DRY)."""
    slug = opp_slug(name)
    if slug in _emitted_opp_anchors:
        return ''
    _emitted_opp_anchors.add(slug)
    return f' id="opp-{slug}"'


def render_species_narrative(narrative: dict) -> str:
    """Render the per-species editorial narrative zone for a dive.

    Consumes free-form prose from the threshold TOML's species table:

        [Species.intro]        body = "..."
        [Species.meta_role]    good_at / bad_at / team_role / body
        [Species.verdict]      editorial / outlook

    Field shape mirrors the article TOML's same-named blocks exactly, so
    prose can migrate from `articles/<slug>.toml` to
    `thresholds/<species>.toml` with no rewriting. Each block supports the
    same optional `author = "..."` attribution field (see
    ``render_article.format_block_attribution``) so AI-drafted prose is
    visually distinguishable from human-authored prose.

    Render position is the top of the dive (above the interactive
    scatter/dashboard), matching RyanSwag's lead-with-why pattern.
    Styled as ``dd-species-narrative`` - gold left border, same visual
    weight as the downstream gold ``dd-expert-zone`` so a reader
    recognizes the two as the same editorial register.

    Returns an empty string when none of the three sub-blocks are
    populated. The caller skips the wrapper entirely in that case so
    dives without narrative (most species today) render unchanged.
    """
    if not narrative:
        return ''

    intro_block = narrative.get('intro') or {}
    meta_role_block = narrative.get('meta_role') or {}
    verdict_block = narrative.get('verdict') or {}

    intro_body = (intro_block.get('body') or '').strip()
    mr_body_override = (meta_role_block.get('body') or '').strip()
    mr_field_parts = []
    # ``wrap`` appended last so the Meta Role block ends with the F8
    # closing-sentence synthesis (STYLE_CONFORMANCE C11).
    for field in ('good_at', 'bad_at', 'team_role', 'wrap'):
        txt = (meta_role_block.get(field) or '').strip()
        if txt:
            mr_field_parts.append(txt)
    mr_has_content = bool(mr_body_override or mr_field_parts)
    verdict_editorial = (verdict_block.get('editorial') or '').strip()
    verdict_outlook = (verdict_block.get('outlook') or '').strip()
    verdict_has_content = bool(verdict_editorial or verdict_outlook)

    if not (intro_body or mr_has_content or verdict_has_content):
        return ''

    # Build the summary label from the blocks actually present so the
    # collapsed state tells the reader what's hidden. Default-closed so
    # the Plotly scatter (the dive's centerpiece) is immediately
    # visible at the top of the page; one click expands the prose.
    present_labels = []
    if intro_body:
        present_labels.append('Overview')
    if mr_has_content:
        present_labels.append('Meta Role')
    if verdict_has_content:
        present_labels.append('Verdict')
    summary_text = ' · '.join(present_labels) if present_labels else 'Species overview'

    parts = ['<section class="dd-species-narrative">\n']
    parts.append('<details class="dd-species-narrative-details">\n')
    parts.append(f'<summary>{summary_text}</summary>\n')

    if intro_body:
        parts.append(f'<div class="dd-narrative-block {_authored_by_class(intro_block)}">\n')
        parts.append('<h2>Overview</h2>\n')
        parts.append(format_body(intro_body))
        parts.append('\n')
        parts.append(format_block_attribution(intro_block))
        parts.append('\n</div>\n')

    if mr_has_content:
        parts.append(f'<div class="dd-narrative-block {_authored_by_class(meta_role_block)}">\n')
        parts.append('<h3>Meta Role</h3>\n')
        if mr_body_override:
            parts.append(format_body(mr_body_override))
        else:
            parts.append(format_body('\n\n'.join(mr_field_parts)))
        parts.append('\n')
        parts.append(format_block_attribution(meta_role_block))
        parts.append('\n</div>\n')

    if verdict_has_content:
        parts.append(f'<div class="dd-narrative-block {_authored_by_class(verdict_block)}">\n')
        parts.append('<h3>Verdict</h3>\n')
        joined = []
        if verdict_editorial:
            joined.append(verdict_editorial)
        if verdict_outlook:
            joined.append(verdict_outlook)
        parts.append(format_body('\n\n'.join(joined)))
        parts.append('\n')
        parts.append(format_block_attribution(verdict_block))
        parts.append('\n</div>\n')

    parts.append('</details>\n')
    parts.append('</section>\n')
    return ''.join(parts)


def _authored_by_class(block: dict) -> str:
    """Map the optional ``authored_by`` enum to a CSS modifier class.

    Values: ``"human"`` (default, gold), ``"ai"`` (orange),
    ``"mixed"`` (gold - a human co-signed so treat as human register),
    ``"auto"`` (blue - deterministically data-derived from dive data
    by ``scripts/auto_gen_narrative.py``; not human-reviewed and
    not LLM-drafted). Unknown or missing values fall back to
    ``"human"``. The returned string is always one of
    ``authored-human``, ``authored-ai``, ``authored-mixed``,
    ``authored-auto`` (never empty); callers concatenate it into a
    space-separated class list.

    The enum is explicit because the free-form ``author`` string is
    too fragile to color-code via substring matching ("Drafted by
    Claude, not yet human-reviewed" vs "Drafted by Claude, reviewed
    by Michael" read as different provenance even though both contain
    "Claude").
    """
    val = (block.get('authored_by') or 'human').strip().lower()
    if val not in {'human', 'ai', 'mixed', 'auto'}:
        val = 'human'
    return f'authored-{val}'


def narrative_has_human_content(narrative: dict) -> bool:
    """True if a dive's narrative carries genuinely human-written prose.

    Mirrors ``render_species_narrative``'s per-block content test (so an
    empty-but-present block does not count), then checks the block's
    ``authored_by`` against the human register: ``human`` (the default for an
    unmarked block) and ``mixed`` count; ``auto`` template prose and ``ai``
    drafts do NOT. Drives the dive card's provenance badge -- a dive with
    human notes reads "Auto-generated + author notes" rather than a flat
    "Auto-generated". Kept next to ``_authored_by_class`` so the two stay in
    sync on the enum.
    """
    if not narrative:
        return False
    content_test = {
        'intro': lambda b: bool((b.get('body') or '').strip()),
        'meta_role': lambda b: bool(
            (b.get('body') or '').strip()
            or any((b.get(f) or '').strip()
                   for f in ('good_at', 'bad_at', 'team_role', 'wrap'))),
        'verdict': lambda b: bool((b.get('editorial') or '').strip()
                                  or (b.get('outlook') or '').strip()),
    }
    for key, has_content in content_test.items():
        block = narrative.get(key) or {}
        if has_content(block):
            val = (block.get('authored_by') or 'human').strip().lower()
            # Mirror _authored_by_class: an unknown/typo'd value falls back to
            # 'human' (the renderer colors it as human prose), so the badge
            # must treat it as human notes too, not silently drop to flat.
            if val not in {'human', 'ai', 'mixed', 'auto'}:
                val = 'human'
            if val in {'human', 'mixed'}:
                return True
    return False


def render_anchor_flip_bullets(records, anchor_passing_sink=None,
                               has_bait_axis=False,
                               emit_opponent_ids=False,
                               strip_bulk_suffix=False):
    """Render anchor-flip records as RyanSwag-style HTML <li> bullets.

    Grouping grain is ``(parent, opponent, target_stat, move_id)``.
    Within each group we take the *minimum* threshold value: Level 3
    parents expand into one sub-anchor per (move, damage tier), and a
    higher-tier sub-anchor is automatically subsumed by its lower-tier
    sibling for matchup-flipping purposes (anything that crosses the
    high tier necessarily crosses the low one). The min threshold is
    "the smallest stat at which this move starts driving any flip
    against this opponent" - the actionable number.

    Result: one bullet per (parent, opponent, move) triple, e.g.
        "96.62 Def for lickilicky bulk (Hyper Beam) vs Lickilicky (0v1, 1v2)"
    Sub-anchors with no ``move_id`` (Level 1/2 anchors) keep their
    own bullet and omit the move parenthetical entirely.

    When *has_bait_axis* is True and a flip only fires in one bait
    mode, the scenario string is annotated with "no bait" or
    "with bait".

    Bullets are sorted within each (parent, opponent) family by
    threshold ascending so increasing-stat bulkpoints read top-to-bottom
    in the order a player would clear them.

    When ``anchor_passing_sink`` is a dict, each emitted bullet
    populates it with ``{anchor_id: sorted(passing_iv_idx_list)}``
    where the passing set is the union across all sub-anchors in the
    group. The sink-provided path also injects a
    ``<span class="user-anchor-hits" data-anchor-id="…"></span>``
    placeholder into every bullet so the JS can fill it in with
    "- yours: a/d/s, a/d/s" after a Poke Genie CSV is loaded.
    """
    # Group: (parent, opponent, target_stat, move_id) -> list of records.
    groups: dict = {}
    order: list = []  # preserve first-seen order for stable output
    for rec in records:
        a = rec['anchor']
        key = (a.parent, rec['opponent'], a.target_stat, a.move_id)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(rec)

    # Stable group ordering: keep parents+opponents in original first-seen
    # order, then sort within by min threshold. Use a two-pass approach
    # so different parents/opponents don't interleave.
    family_order: list = []
    families: dict = {}
    for key in order:
        family = (key[0], key[1], key[2])  # parent, opponent, target_stat
        if family not in families:
            families[family] = []
            family_order.append(family)
        families[family].append(key)
    for family in family_order:
        families[family].sort(
            key=lambda k: min(r['anchor'].threshold_value for r in groups[k])
        )

    lines = []
    for family in family_order:
        for key in families[family]:
            recs = groups[key]
            first = recs[0]['anchor']
            stat_label = 'Atk' if first.target_stat == 'atk' else 'Def'
            anchor_label = first.parent_display_name or first.label or first.parent
            # B2: drop the trailing " bulk" disambiguator when rendered
            # inside a tier card whose only target axis is def. The
            # suffix exists to distinguish brkp from blkp inside the
            # Bulk Slayer card (where both can appear); a def-only tier
            # card has no breakpoint risk to disambiguate against.
            if strip_bulk_suffix and anchor_label.endswith(' bulk'):
                anchor_label = anchor_label[: -len(' bulk')]

            min_thresh = min(r['anchor'].threshold_value for r in recs)

            move_str = ''
            if first.move_id:
                move_str = f' ({analysis.pretty_name(first.move_id)})'

            # Scenarios: union across sub-anchors of the same group
            # (different damage tiers of the same move usually flip
            # the same scenarios, but if they diverge we show all).
            scen_set = set()
            for r in recs:
                for s in r['scenarios']:
                    scen_set.add(tuple(s))
            scen_strs = ', '.join(scenario_label(s) for s in sorted(scen_set))

            # Bait modes: union across sub-anchors (same pattern).
            bait_union = set()
            for r in recs:
                bait_union |= r.get('bait_modes', set())
            if has_bait_axis and len(bait_union) == 1:
                bait_tag = ('no bait' if 'nobait' in bait_union
                            else 'with bait')
                scen_strs += f' {bait_tag}'

            # Energy-lead: annotate flips that never fire from a cold
            # start (kwarg-free — see render_matchup_boundary_bullets).
            energy_union = set()
            for r in recs:
                energy_union |= r.get('energy_modes', set())
            if energy_union and 0 not in energy_union:
                _emin = min(energy_union)
                scen_strs += (f', needs +{_emin} fast move'
                              f'{"s" if _emin > 1 else ""} energy')

            # HP co-condition: if any record in the group carries an
            # hp_threshold, show it alongside the def threshold.
            hp_thresholds = [r.get('hp_threshold') for r in recs
                             if r.get('hp_threshold') is not None]
            hp_str = ''
            if hp_thresholds:
                hp_str = (f' + <span class="dd-strong">{min(hp_thresholds)}'
                          f' HP</span>')

            # Anchor id + passing-IV union for the user-collection
            # annotation layer. Only populated when a sink was passed.
            anchor_span = ''
            if anchor_passing_sink is not None:
                anchor_id = anchor_group_id(
                    first.parent, recs[0]['opponent'],
                    first.target_stat, first.move_id,
                )
                # Union passing_ivs across every sub-anchor in the group.
                # Any IV in the union meets at least one sub-anchor's
                # flip condition for this (parent, opponent, move) bullet.
                union = set()
                for r in recs:
                    for iv in r.get('passing_ivs', []) or []:
                        union.add(iv)
                # Store once per anchor_id. If the same id appears in
                # multiple grouping passes (e.g. tier-filtered + flat
                # list), the underlying record set is identical, so
                # overwriting is a no-op.
                anchor_passing_sink[anchor_id] = sorted(union)
                anchor_span = (
                    f' <span class="user-anchor-hits" '
                    f'data-anchor-id="{anchor_id}"></span>'
                )

            opp_name = recs[0]["opponent"]
            opp_c = _opp_color(opp_name)
            opp_id = opp_anchor_id(opp_name) if emit_opponent_ids else ''
            lines.append(
                f'<li{opp_id}><span class="dd-strong">{min_thresh:.2f} {stat_label}</span>'
                f'{hp_str} '
                f'for <b style="color:{opp_c}">{anchor_label}</b>'
                f'{move_str} vs {_opp_b(opp_name)} '
                f'(<span class="dd-gain">{scen_strs}</span>)'
                f'{anchor_span}</li>'
            )
    return lines




_ENV_SHAPE_LABEL = {
    'envelope-rider-top':     'Rides top of anchor band',
    'envelope-rider-bottom':  'Rides bottom of anchor band',
    'elevated-band-crosser':  'Straddles band (net +)',
    'depressed-band-crosser': 'Straddles band (net -)',
    'sparse':                 None,
}
_ENV_SHAPE_SLUG = {
    'envelope-rider-top':     'rider-top',
    'envelope-rider-bottom':  'rider-bottom',
    'elevated-band-crosser':  'elev-crosser',
    'depressed-band-crosser': 'dep-crosser',
}


def _render_envelope_tag(env_entry):
    """Compact category-level envelope-position annotation for a card.

    Returns an HTML `<p>` (or empty string for sparse / missing data).
    Five possible shapes from deep_dive_analysis.compute_envelope_positions;
    'sparse' skips rendering because too-few-members/anchors means the
    metric is unreliable, not informational.
    """
    if not env_entry:
        return ''
    shape = env_entry.get('shape')
    label = _ENV_SHAPE_LABEL.get(shape)
    if not label:
        return ''
    slug = _ENV_SHAPE_SLUG.get(shape, 'default')
    mean_d = env_entry.get('mean_delta', 0.0)
    spread = env_entry.get('spread', 0.0)
    n_members = env_entry.get('n_members', 0)
    n_anchors = env_entry.get('n_anchors', 0)
    sign = '+' if mean_d >= 0 else ''
    tip = (f'Avg battle-score delta vs the anchor-IV band at matching '
           f'stat-product rank. {sign}{mean_d:.1f} average, spread '
           f'{spread:.1f} (stdev) across {n_members} members and '
           f'{n_anchors} anchor IVs.')
    tip_attr = tip.replace('"', '&quot;')
    return (f'<p class="dd-env-tag dd-env-{slug}" title="{tip_attr}">'
            f'<b>Envelope:</b> {label} '
            f'<span class="dd-small" style="font-weight:400">'
            f'(avg {sign}{mean_d:.1f}, spread {spread:.1f})'
            f'</span></p>\n')


def render_notable_ivs_section(categories, data_obj, opp_iv_mode,
                                  notable_max_pct=0.05,
                                  notable_max_count=5,
                                  max_members_shown=5,
                                  envelope_positions=None,
                                  recommendations_html=''):
    """Render the "Notable IVs" HTML section from a list of IVCategory.

    Surfaces composite (slayer ∩ tier) and matchup categories - the
    intersections that the SwagTips-style structured-IV-categories goal
    is about. Pure slayer and pure tier categories already have
    dedicated UI elsewhere on the page; this section is *additive*,
    not a replacement, for round one.

    Args:
        categories: full list from build_iv_categories(). Pure
            slayer/tier kinds are filtered out at render time so the
            section stays focused on intersections.
        data_obj: the JS-bound data object (for IV labels, sp ranks).
        opp_iv_mode: 'pvpoke' or 'rank1' (used for the prose).
        notable_max_pct: float - categories with member count <= this
            fraction of nIvs are tagged dd-notable. The UI checkbox
            defaults to "show only notable" using this class.
        notable_max_count: hard cap on the notable bucket regardless
            of pct (e.g. ≤ 5 members is always notable).
        max_members_shown: per-card cap on listed members before the
            "expand" toggle.

    Returns: HTML string. Empty string if no notable categories exist.
    """
    n_ivs = data_obj.get('nIvs', 0) or 1
    parent_categories = {c.name: c for c in categories
                         if c.kind in ('slayer', 'tier', 'structural')}
    target = [c for c in categories if c.kind in ('composite', 'matchup')]
    if not target:
        return ''

    # Per-card slug is derived from the category name so external pages
    # (CD article IV Recommendations, cross-species comparisons) can
    # deep-link to a specific card with a stable href. Name-derived
    # slugs survive reordering of the category list across re-dives
    # (unlike the old uid counter). A uid counter is kept only as a
    # disambiguator when two category names slugify to the same string.
    card_uid = 0
    seen_slugs: set[str] = set()

    # Sort: composites first (the headline), then matchups, with smaller
    # categories first within each kind so the most distinctive cards
    # land at the top of the grid.
    kind_order = {'composite': 0, 'matchup': 1}
    target.sort(key=lambda c: (kind_order.get(c.kind, 99), len(c.members), c.name))

    # Rank-1 (stat-product-max) IV for the atk-weight badge classifier.
    # Only emitted when spRanks is available; spRanks entries are 1-
    # indexed (1 == stat-product-max). Fall back silently if the array
    # is missing so older data-objs still render.
    _sp_ranks = data_obj.get('spRanks') or []
    _rank1_idx: Optional[int] = None
    for _i, _r in enumerate(_sp_ranks):
        if _r == 1:
            _rank1_idx = _i
            break
    _rank1_stats = None
    if _rank1_idx is not None:
        _rank1_stats = {
            'atk': data_obj['ivAtk'][_rank1_idx],
            'def': data_obj['ivDef'][_rank1_idx],
            'sta': data_obj['ivHp'][_rank1_idx],
        }

    n_notable = sum(1 for c in target
                    if len(c.members) <= notable_max_count
                    or len(c.members) <= notable_max_pct * n_ivs)

    parts = []
    parts.append(
        f'<details class="dd-collapsible" id="dd-notable-ivs">'
        f'<summary class="dd-h3" style="cursor:pointer">'
        f'Per-matchup IV finder '
        f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
        f'({len(target)} specific matchups - e.g. &quot;which IV beats a '
        f'given opponent in a given shield?&quot;)</span>'
        f'</summary>\n')
    parts.append(
        '<p class="dd-small">Collapsed by default. This is a per-(opponent, '
        'shield) lookup: each card is one matchup and the exact IV spreads '
        'that win it. For "what do I need vs threat X" use '
        '<a href="#dd-opp-threats" style="color:var(--accent)" '
        'onclick="var el=document.getElementById(\'dd-opp-threats\');'
        'if(el)el.open=true;">Threats where your build choice matters</a> '
        'above, or paste your collection into the scatter. Composite cards '
        '(slayer&nbsp;∩&nbsp;tier) surface IVs that satisfy a slayer anchor '
        '<em>and</em> a stat-cutoff tier; pure slayer-archetype cards live '
        'in the Slayer Builds block below, pure tier cards in the Threshold '
        'Tiers above.</p>\n'
    )

    # Notability filter checkbox. Default ON: show only small,
    # distinctive categories. JS toggles a class on the section
    # container; each card carries dd-notable / dd-not-notable.
    parts.append("""<script>
function ddNotableToggle(cb) {
  var sec = document.getElementById('dd-notable-ivs-section');
  if (!sec) return;
  sec.classList.toggle('dd-notable-only', cb.checked);
}
function ddNotableExpand(cardId, btn, nHidden, nVisible) {
  // Per-card "Show all N" / "Collapse" toggle. Flips dd-iv-shown
  // on every dd-iv-hidden row inside this card so the overflow
  // members appear or disappear in place. Same pattern as the
  // slayer-card expand toggle.
  var card = document.getElementById(cardId);
  if (!card) return;
  var rows = card.querySelectorAll('.dd-iv-hidden');
  if (!rows.length) return;
  var nowShown = rows[0].classList.contains('dd-iv-shown');
  rows.forEach(function(r) { r.classList.toggle('dd-iv-shown', !nowShown); });
  btn.textContent = nowShown
    ? ('Show all ' + (nHidden + nVisible))
    : ('Collapse to top ' + nVisible);
}
</script>
""")
    parts.append(
        '<div class="dd-callout"><label>'
        '<input type="checkbox" id="dd-notable-only-cb" checked '
        'onchange="ddNotableToggle(this)"> '
        'Show only notable categories '
        f'(≤ {int(notable_max_pct * 100)}% of cohort or '
        f'≤ {notable_max_count} members). Uncheck to see every '
        'non-trivial intersection.</label></div>\n'
    )

    parts.append(
        '<div id="dd-notable-ivs-section" class="dd-notable-only">\n'
    )
    parts.append('<div class="dd-rec-grid">\n')

    for cat in target:
        n_members = len(cat.members)
        is_notable = (n_members <= notable_max_count
                      or n_members <= notable_max_pct * n_ivs)
        notable_cls = 'dd-notable' if is_notable else 'dd-not-notable'

        card_uid += 1
        name_slug = opp_slug(cat.name)
        if not name_slug or name_slug in seen_slugs:
            name_slug = f'{name_slug or "cat"}-{card_uid}'
        seen_slugs.add(name_slug)
        card_id = f'notable-{name_slug}'
        parts.append(f'<div class="dd-rec-card {notable_cls}" id="{card_id}">\n')
        parts.append(
            f'<h4>{cat.name} '
            f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
            f'({n_members} IV spread{"s" if n_members != 1 else ""})'
            f'</span></h4>\n'
        )
        # Description and provenance subtitle
        if cat.kind == 'composite':
            cutoffs = format_stat_cutoffs(cat.stat_cutoffs)
            sub = (f'{" + ".join(cat.source_categories)}'
                   + (f' · {cutoffs}' if cutoffs else ''))
            parts.append(f'<p class="dd-small dd-prose">{sub}</p>\n')
        elif cat.kind == 'matchup':
            sub = matchup_subtitle(cat)
            if sub:
                parts.append(f'<p class="dd-small dd-prose">{sub}</p>\n')

        # Envelope-position annotation (S4/P3): category-level summary
        # of how this card's members sit vs the anchor-IV band at the
        # same stat-product rank. Only present when the caller passed an
        # envelope_positions dict (i.e., anchor band and avg_scores were
        # available at compute time). Skipped on matchup cards because
        # those categories are typically huge (thousands of members) with
        # tiny mean deltas - the envelope metric is designed for small,
        # curated categories (composite, tier, structural) where the
        # distinction vs the anchor band is diagnostic.
        if envelope_positions and cat.kind != 'matchup':
            env_html = _render_envelope_tag(envelope_positions.get(cat.name))
            if env_html:
                parts.append(env_html)

        # Member list - sort by total_wins desc when available, else
        # by IV index. Render every member; rows past max_members_shown
        # get the dd-iv-hidden class and the expand button toggles
        # dd-iv-shown on them (matching the slayer-card pattern).
        def _sort_key(idx):
            wins = cat.member_meta.get(idx, {}).get('total_wins', 0)
            return (-wins, idx)
        members_sorted = sorted(cat.members, key=_sort_key)

        # Scanner export (2026-06-11; format confirmed from gobattlekit's
        # user-thresholds loader): per-card copy button emitting a
        # paste-ready JSON fragment in the shared check_thresholds schema
        # {species: {League: {card-name: spec}}}. Composite cards export
        # their stat cutoffs; matchup (and cutoff-less) cards export the
        # EXPLICIT member IV list -- but only up to 300 members: a
        # truncated scanner spec silently misses owned mons, so beyond
        # that the button is omitted rather than wrong (huge matchup
        # cards aren't meaningful scan targets anyway).
        _spec = None
        if cat.kind == 'composite' and cat.stat_cutoffs:
            _spec = _cutoff_scanner_spec(cat.stat_cutoffs.get('atk'),
                                         cat.stat_cutoffs.get('def'),
                                         cat.stat_cutoffs.get('hp'))
        elif n_members <= 300:
            _spec = {
                'attack': 0, 'defense': 0, 'stamina': 0,
                'ivs': [[data_obj['ivA'][m], data_obj['ivD'][m],
                         data_obj['ivS'][m]] for m in members_sorted],
            }
        if _spec is not None:
            parts.append(_scanner_button_html(
                data_obj.get('species') or 'Species',
                data_obj.get('league') or 'great', cat.name, _spec))

        # Cap total rendered members to avoid multi-MB HTML for large
        # matchup cards (e.g. 2200 IVs beating Lapras). Top members by
        # wins are the most informative; the rest add bytes but no signal.
        max_members_rendered = 30
        for row_i, m_idx in enumerate(members_sorted[:max_members_rendered]):
            triple = (data_obj['ivA'][m_idx],
                      data_obj['ivD'][m_idx],
                      data_obj['ivS'][m_idx])
            atk = data_obj['ivAtk'][m_idx]
            def_ = data_obj['ivDef'][m_idx]
            hp = data_obj['ivHp'][m_idx]
            sp_rank = data_obj['spRanks'][m_idx]
            label = f'{triple[0]}/{triple[1]}/{triple[2]}'
            row_cls = ' class="dd-iv-hidden"' if row_i >= max_members_shown else ''
            badge = ''
            if _rank1_stats is not None:
                _weight = classify_atk_weight(
                    {'atk': atk, 'def': def_, 'sta': hp},
                    _rank1_stats,
                )
                _slug = _weight.replace(' ', '-')
                _tip = atk_weight_tip(_weight)
                badge = (f' <span class="dd-atk-weight '
                         f'dd-atk-weight-{_slug}"{tooltip_attr(_tip)}>'
                         f'{_weight}</span>')
            crown = efficient_crown_html(data_obj, m_idx)
            parts.append(
                f'<p{row_cls}><b>{label}</b>{crown}{badge} - '
                f'atk {atk:.2f}, def {def_:.2f}, hp {hp}, '
                f'SP&nbsp;#{sp_rank}</p>\n'
            )
            if cat.kind == 'composite':
                prose = composite_tradeoff_prose(
                    m_idx, cat, parent_categories, data_obj
                )
                if prose:
                    prose_cls = ' dd-iv-hidden' if row_i >= max_members_shown else ''
                    parts.append(
                        f'<p class="dd-prose{prose_cls}">{prose}</p>\n'
                    )
        if n_members > max_members_rendered:
            parts.append(
                f'<p class="dd-iv-hidden dd-small">'
                f'… {n_members - max_members_rendered} more not rendered '
                f'(top {max_members_rendered} shown)</p>\n'
            )

        if n_members > max_members_shown:
            n_hidden = n_members - max_members_shown
            parts.append(
                f'<button class="dd-iv-toggle" '
                f'onclick="ddNotableExpand(\'{card_id}\', this, '
                f'{n_hidden}, {max_members_shown})">'
                f'Show all {n_members}'
                f'</button>\n'
            )
        parts.append('</div>\n')  # rec-card

    parts.append('</div>\n')  # rec-grid
    parts.append('</div>\n')  # dd-notable-ivs-section

    # Recommendations sub-section is injected by the caller via
    # the recommendations_html parameter (rendered separately because
    # the data it needs lives in render_results_section's scope).
    if recommendations_html:
        parts.append(recommendations_html)

    parts.append('</details>\n')  # dd-collapsible
    return ''.join(parts)












def render_threshold_tier_cards(data_obj, anchor_flip_records,
                                  avg_ranks, flip_map,
                                  max_members_shown=10,
                                  max_members_rendered=50,
                                  override_tiers=None,
                                  score_arrays=None,
                                  moveset_idx=0,
                                  flips_detail=None,
                                  matchup_boundaries=None,
                                  anchor_passing_sink=None,
                                  has_bait_axis=False):
    """RyanSwag-style threshold tier cards.

    Each tier becomes a card whose headline is the tier's stat-target spec
    (``atk≥X, def≥Y, hp≥Z``) and whose body is the set of anchor-flip
    bullets that the tier's spec actually clears, plus a collapsed table
    of the tier's member IVs.

    Filter rule: an anchor with ``target_stat='atk'`` belongs to a tier iff
    the tier specifies an atk cutoff and that cutoff is ``>=`` the anchor's
    threshold value (i.e. the tier clears the anchor). Symmetric for def.
    Overlap across tiers is intentional.

    Args:
        override_tiers: optional list of tier dicts to use instead of
            ``data_obj['tiers']``. Used by the auto-derive path when the
            TOML doesn't supply tiers.
    """
    tiers = override_tiers if override_tiers is not None else data_obj.get('tiers', [])
    if not tiers:
        return ''
    n_ivs = data_obj.get('nIvs', 0)
    iv_tiers_precomputed = data_obj.get('ivTiers') if override_tiers is None else None
    scenarios = [tuple(s) for s in data_obj.get('scenarios', [])]
    opponents = data_obj.get('opponents', [])

    parts = []
    parts.append('<h3 class="dd-h3" id="dd-threshold-tiers">Threshold Tiers</h3>\n')
    parts.append(
        '<p class="dd-small">Stat-target headlines from <code>thresholds/'
        '*.toml</code>, each grouped with the named anchors its spec '
        'clears and the IV spreads that meet it. Within each tier card, '
        'bullets are grouped by opponent and sorted by the required stat '
        '(Def or Atk) ascending - read top-to-bottom in the order a '
        'player would clear them as their stat grows. The flat list of '
        'every anchor (regardless of tier) lives in <em>Anchor-Driven '
        'Matchup Flips</em> below. New to tier cards? The '
        '<a href="../guides/threshold-tiers/">Threshold Tiers guide</a> '
        'walks through what the stat cutoffs and member counts mean. '
        'A tier\'s anchors come from two passes over the anchor list:</p>\n'
        '<ul class="dd-small" style="margin-top:2px">\n'
        '<li><b>Primary bullets</b> - the tier has a cutoff on the '
        "anchor's target axis (atk or def) that meets or exceeds the "
        'anchor\'s threshold. Consequences:\n'
        '<ul>\n'
        '<li><i>Subset case:</i> if tier A is strictly stricter than '
        'tier B on the anchor axis, A\'s bullet list is a superset of '
        'B\'s. Overlap is intentional.</li>\n'
        '<li><i>Crossed-cutoff case:</i> tier A has only an atk cutoff, '
        'tier B has only a def cutoff - neither is a subset of the '
        'other. Atk anchors appear only on A; def anchors only on B.</li>\n'
        '<li><i>Slayer-axis IV-count case:</i> two tiers can list the '
        'same atk anchor but have different member-IV counts because a '
        'stricter tier\'s def cutoff excludes def-sacrificing spreads '
        'that the looser tier keeps. Check the (−N vs parent) callout '
        'on the tier header to spot this at a glance.</li>\n'
        '</ul></li>\n'
        '<li><b>Anchors we get for free</b> (collapsed) - the tier has '
        'no cutoff on the anchor\'s target axis, but every IV in the '
        'tier clears the anchor\'s threshold anyway. These would be '
        'silently dropped by the primary filter; we surface them in a '
        'separate collapsed block so the card isn\'t misleading.</li>\n'
        '</ul>\n'
    )
    parts.append('<div class="dd-rec-grid">\n')

    # --- First pass: compute tier_ivs for every tier so we can detect
    # parent/superset relationships in the main pass.
    tier_ivs_by_idx: list = []
    tier_cutoffs_by_idx: list = []
    for ti_pre, t_pre in enumerate(tiers):
        atk_cut_p = t_pre.get('attack', 0) or 0
        def_cut_p = t_pre.get('defense', 0) or 0
        hp_cut_p = t_pre.get('stamina', 0) or 0
        tier_cutoffs_by_idx.append((atk_cut_p, def_cut_p, hp_cut_p))
        if iv_tiers_precomputed is not None:
            tier_ivs_p = [iv for iv in range(n_ivs)
                          if iv_tiers_precomputed[iv] == ti_pre]
        else:
            tier_ivs_p = []
            for iv in range(n_ivs):
                meets = True
                if atk_cut_p > 0 and data_obj['ivAtk'][iv] < atk_cut_p:
                    meets = False
                if def_cut_p > 0 and data_obj['ivDef'][iv] < def_cut_p:
                    meets = False
                if hp_cut_p > 0 and data_obj['ivHp'][iv] < hp_cut_p:
                    meets = False
                if meets:
                    tier_ivs_p.append(iv)
        tier_ivs_by_idx.append(set(tier_ivs_p))

    for ti, t in enumerate(tiers):
        atk_cut, def_cut, hp_cut = tier_cutoffs_by_idx[ti]
        cutoff_bits = []
        if atk_cut > 0:
            cutoff_bits.append(f'atk≥{atk_cut:.2f}')
        if def_cut > 0:
            cutoff_bits.append(f'def≥{def_cut:.2f}')
        if hp_cut > 0:
            cutoff_bits.append(f'hp≥{hp_cut:g}')
        cutoffs_str = ', '.join(cutoff_bits) if cutoff_bits else 'no cutoff'

        tier_ivs = sorted(tier_ivs_by_idx[ti])
        n_members = len(tier_ivs)
        tier_iv_set = tier_ivs_by_idx[ti]

        # --- Filter 1: primary records - tier has a cutoff on the
        # anchor's axis that meets/exceeds the threshold.
        tier_records = []
        for rec in anchor_flip_records:
            a = rec['anchor']
            tv = getattr(a, 'threshold_value', None)
            if tv is None:
                continue
            stat = a.target_stat
            if stat == 'atk' and atk_cut > 0 and atk_cut >= tv:
                tier_records.append(rec)
            elif stat == 'def' and def_cut > 0 and def_cut >= tv:
                tier_records.append(rec)

        # --- Filter 2: "anchors we get for free" - tier has no cutoff on
        # the anchor's axis, but every IV in tier_ivs still clears the
        # threshold. Empty tiers skip this (vacuous-truth avoidance).
        free_records = []
        if tier_ivs:
            # Build a set of primary (parent, opponent, target_stat, move_id)
            # keys so we don't duplicate a bullet that's already primary.
            primary_keys = {
                (r['anchor'].parent, r['opponent'],
                 r['anchor'].target_stat, r['anchor'].move_id)
                for r in tier_records
            }
            for rec in anchor_flip_records:
                a = rec['anchor']
                tv = getattr(a, 'threshold_value', None)
                if tv is None:
                    continue
                stat = a.target_stat
                # Only consider axes where the tier has NO cutoff.
                if stat == 'atk' and atk_cut > 0:
                    continue
                if stat == 'def' and def_cut > 0:
                    continue
                key = (a.parent, rec['opponent'], stat, a.move_id)
                if key in primary_keys:
                    continue
                # Check every IV in tier clears this threshold.
                stat_arr = (data_obj['ivAtk'] if stat == 'atk'
                            else data_obj['ivDef'] if stat == 'def'
                            else None)
                if stat_arr is None:
                    continue
                if all(stat_arr[iv] >= tv for iv in tier_ivs):
                    free_records.append(rec)

        # --- Parent-tier diff: find the smallest strict superset tier and
        # compute the IV-count delta. Used for a "−N IVs vs ParentName"
        # header callout that exposes the slayer-axis case.
        parent_idx = None
        parent_size = None
        for tj in range(len(tiers)):
            if tj == ti:
                continue
            other = tier_ivs_by_idx[tj]
            if len(other) <= n_members:
                continue
            if tier_iv_set.issubset(other):
                if parent_size is None or len(other) < parent_size:
                    parent_size = len(other)
                    parent_idx = tj
        parent_diff_html = ''
        if parent_idx is not None and parent_size is not None:
            delta = parent_size - n_members
            parent_name = tiers[parent_idx].get('name', f'tier {parent_idx}')
            # Identify which axes this tier tightens vs the parent.
            p_atk, p_def, p_hp = tier_cutoffs_by_idx[parent_idx]
            tighter_axes = []
            if atk_cut > 0 and (p_atk == 0 or atk_cut > p_atk):
                tighter_axes.append('atk-sacrificing')
            if def_cut > 0 and (p_def == 0 or def_cut > p_def):
                tighter_axes.append('def-sacrificing')
            if hp_cut > 0 and (p_hp == 0 or hp_cut > p_hp):
                tighter_axes.append('hp-low')
            axis_note = ''
            if tighter_axes:
                axis_note = f' ({" / ".join(tighter_axes)} spreads excluded)'
            parent_diff_html = (
                f' <span class="dd-small" '
                f'style="font-weight:400;color:var(--notable)" '
                f'title="This tier is a strict subset of the '
                f'&quot;{parent_name}&quot; tier on IV membership. '
                f'The primary-bullet list may look similar, but '
                f'member IVs differ.">'
                f'(−{delta} vs {parent_name}{axis_note})</span>'
            )

        color = t.get('color', 'var(--text-muted)')
        # Slug for the "N of yours qualify" placeholder. One rule
        # (``tier_slug``) shared with the baked ``DATA.tiers[i].slug`` the
        # JS reads and with generate_article's deep links -- see that
        # helper. Slug off ``original_name`` when present so the anchor id
        # stays stable across the 2026-04-23 tier-name unify, where the
        # badge text (t['name']) flips from "Lapras Atk" to "Lapras
        # Slayer" but the deep-link slug "tier-card-lapras-atk" needs to
        # keep matching the article-side ``_tier_card_href`` computation.
        _tier_slug = tier_slug(t.get('original_name') or t.get('name') or '')
        # Anchor id on the visible card container so external pages (e.g.
        # the CD article) can deep-link directly to a tier card. The
        # ``tier-card-yours-`` span below is paste-box machinery and is
        # display:none until populated, so it cannot be a scroll target.
        parts.append(
            f'<div class="dd-rec-card" id="tier-card-{_tier_slug}">\n'
        )
        parts.append(
            f'<h4>'
            f'<span class="dd-badge" style="color:{color};background:var(--surface-2)">'
            f'{t["name"]}</span> '
            f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
            f'· {cutoffs_str}</span> '
            f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
            f'({n_members} IV spread{"s" if n_members != 1 else ""})'
            f'</span>'
            f'{parent_diff_html} '
            f'<span id="tier-card-yours-{_tier_slug}" '
            f'class="dd-small" '
            f'style="font-weight:400;color:var(--notable);display:none"></span>'
            f'</h4>\n'
        )
        # --- Scanner export: a tier IS a composite stat-cutoff card, so it
        # gets the same "Copy for IV scanner" button (see _scanner_button_html).
        # Gated on at least one positive cutoff -- a no-cutoff tier would
        # export 0/0/0 ("scan everything"), degenerate, so omit it there.
        if atk_cut > 0 or def_cut > 0 or hp_cut > 0:
            parts.append(_scanner_button_html(
                data_obj.get('species') or 'Species',
                data_obj.get('league') or 'great', t['name'],
                _cutoff_scanner_spec(atk_cut, def_cut, hp_cut)))
        # --- Goal line from the TOML `description` field ---
        # Rendered first, styled as the authored goal statement (mirrors
        # the Flavor Guide's tone). Distinct from the auto-generated
        # "Clears N anchors ..." summary below, which is a mechanical
        # count.
        toml_desc = (t.get('toml_description') or '').strip()
        if toml_desc:
            parts.append(
                f'<p class="dd-prose" style="color:var(--notable);font-style:italic;'
                f'margin-bottom:4px">Goal: {toml_desc}</p>\n'
            )

        # --- Auto-generated prose summary for the card ---
        if tier_records:
            # Collect unique opponents whose anchors this tier clears
            tier_opps = sorted({r['opponent'] for r in tier_records})
            # Count only - no sink here; the actual rendered bullets
            # below populate the sink.
            n_bullets = len(render_anchor_flip_bullets(
                tier_records, has_bait_axis=has_bait_axis))
            scen_set = set()
            for r in tier_records:
                for s in r['scenarios']:
                    scen_set.add(tuple(s))
            prose_parts = []
            if tier_opps:
                opp_str = ', '.join(_opp_link(o) for o in tier_opps[:4])
                if len(tier_opps) > 4:
                    opp_str += f', +{len(tier_opps) - 4} more'
                prose_parts.append(
                    f'Clears {n_bullets} anchor'
                    f'{"s" if n_bullets != 1 else ""} across '
                    f'{len(scen_set)} shield scenario'
                    f'{"s" if len(scen_set) != 1 else ""}, '
                    f'covering {opp_str}.'
                )
            if t.get('desc'):
                prose_parts.append(t['desc'])
            if prose_parts:
                parts.append(
                    f'<p class="dd-prose">{" ".join(prose_parts)}</p>\n'
                )
        elif t.get('desc'):
            parts.append(f'<p class="dd-prose">{t["desc"]}</p>\n')

        # --- Anchor-flip bullets (collapsed past 5) ---
        max_bullets_visible = 5
        if tier_records:
            # B2: in a def-only tier card (no atk cutoff), every bullet
            # is a bulkpoint by construction, so the " bulk" suffix on
            # each anchor label is redundant noise. Strip it. Bulk
            # Slayer card (render_notable_ivs_section) and the flat
            # Anchor-Driven Matchup Flips section keep the suffix
            # because they can mix brkp + blkp anchors.
            _strip_bulk = (def_cut > 0 and atk_cut == 0)
            bullets = render_anchor_flip_bullets(
                tier_records, anchor_passing_sink=anchor_passing_sink,
                has_bait_axis=has_bait_axis,
                strip_bulk_suffix=_strip_bulk)
            if bullets:
                tier_card_uid = f'dd-tier-{ti}'
                n_vis = min(len(bullets), max_bullets_visible)
                parts.append('<ul class="dd-threshold-list">\n')
                parts.append('\n'.join(bullets[:n_vis]))
                if len(bullets) > max_bullets_visible:
                    for b in bullets[max_bullets_visible:]:
                        parts.append(
                            f'\n<li class="dd-iv-hidden" '
                            f'data-tier-card="{tier_card_uid}">{b[4:]}'
                        )  # strip leading <li> since we're adding class
                    parts.append('\n</ul>\n')
                    n_hidden = len(bullets) - max_bullets_visible
                    parts.append(
                        f'<button class="dd-slayer-toggle" '
                        f'onclick="(function(btn){{'
                        f'var items=document.querySelectorAll('
                        f'\'[data-tier-card=\\&quot;{tier_card_uid}\\&quot;]\');'
                        f'var shown=items.length>0&&items[0].classList.contains(\'dd-iv-shown\');'
                        f'items.forEach(function(r){{r.classList.toggle(\'dd-iv-shown\',!shown);}});'
                        f'btn.textContent=shown'
                        f'?\'Show all {len(bullets)} anchors\''
                        f':\'Collapse to top {n_vis}\';'
                        f'}})(this)">Show all {len(bullets)} anchors</button>\n'
                    )
                else:
                    parts.append('\n</ul>\n')
        elif cutoff_bits:
            parts.append(
                '<p class="dd-small">No named anchors fall within '
                "this tier's spec.</p>\n"
            )

        # --- "Anchors we get for free" - anchors on axes this tier
        # doesn't cutoff, but every IV in tier clears anyway. Collapsed.
        if free_records:
            free_bullets = render_anchor_flip_bullets(
                free_records, has_bait_axis=has_bait_axis)
            if free_bullets:
                free_top_n = 3
                free_uid = f'dd-tier-free-{ti}'
                parts.append(
                    f'<details class="dd-flip-detail" '
                    f'style="margin-top:6px">'
                    f'<summary><b style="color:var(--accent)">'
                    f'Anchors we get for free</b> '
                    f'<span class="dd-small" style="color:var(--text-muted)">'
                    f'({len(free_bullets)} cleared by every IV in this tier '
                    f'despite no cutoff on the relevant axis)'
                    f'</span></summary>\n'
                )
                n_vis_free = min(len(free_bullets), free_top_n)
                parts.append('<ul class="dd-threshold-list">\n')
                parts.append('\n'.join(free_bullets[:n_vis_free]))
                if len(free_bullets) > free_top_n:
                    for b in free_bullets[free_top_n:]:
                        parts.append(
                            f'\n<li class="dd-iv-hidden" '
                            f'data-tier-card="{free_uid}">{b[4:]}'
                        )
                    parts.append('\n</ul>\n')
                    n_hidden_free = len(free_bullets) - free_top_n
                    parts.append(
                        f'<button class="dd-slayer-toggle" '
                        f'onclick="(function(btn){{'
                        f'var items=document.querySelectorAll('
                        f'\'[data-tier-card=\\&quot;{free_uid}\\&quot;]\');'
                        f'var shown=items.length>0&&items[0].classList.contains(\'dd-iv-shown\');'
                        f'items.forEach(function(r){{r.classList.toggle(\'dd-iv-shown\',!shown);}});'
                        f'btn.textContent=shown'
                        f'?\'Show all {len(free_bullets)} free anchors\''
                        f':\'Collapse to top {n_vis_free}\';'
                        f'}})(this)">Show all {len(free_bullets)} free anchors</button>\n'
                    )
                else:
                    parts.append('\n</ul>\n')
                parts.append('</details>\n')

        # --- Matchup-flipping boundaries covered by this tier ---
        if matchup_boundaries:
            tier_mbs = []
            for mb in matchup_boundaries:
                mb_thresh = mb['threshold']
                mb_stat = mb.get('stat', 'def')
                mb_hp = mb.get('hp_threshold')
                # Does this tier's spec cover this boundary?
                if mb_stat == 'def':
                    if def_cut <= 0 or def_cut < mb_thresh:
                        continue  # tier has no def cutoff or too low
                else:  # atk
                    if atk_cut <= 0 or atk_cut < mb_thresh:
                        continue  # tier has no atk cutoff or too low
                # A boundary with an HP rider is covered only when the tier
                # ALSO constrains HP at or above it. A tier with NO HP
                # cutoff used to pass this filter and claim coverage of
                # e.g. "141.66 Def + 138 HP" boundaries its sub-138-HP
                # members don't actually flip (2026-06-11 review, R5).
                if mb_hp is not None and (hp_cut <= 0 or hp_cut < mb_hp):
                    continue  # tier doesn't (sufficiently) constrain HP
                tier_mbs.append(mb)
            # Filter out opponents already shown by anchor bullets
            anchor_opps = {r['opponent'] for r in tier_records}
            new_mbs = [mb for mb in tier_mbs
                       if mb['opponent'] not in anchor_opps]
            if new_mbs:
                mb_bullets = render_matchup_boundary_bullets(
                    new_mbs, has_bait_axis=has_bait_axis,
                    toggle_id=f'mb-tier-{ti}', top_n=10)
                if mb_bullets:
                    parts.append(
                        '<p class="dd-small" style="margin-top:6px">'
                        '<b style="color:var(--win)">Matchup-flipping '
                        'boundaries</b> (full-battle stat targets, not '
                        'just damage tiers):</p>\n'
                    )
                    parts.append('<ul class="dd-threshold-list">\n')
                    parts.append('\n'.join(mb_bullets))
                    parts.append('\n</ul>\n')

        # --- Tier-cutoff probe: matchup flips at the tier's own spec ---
        # Catches flips that fall between Level 3 sub-anchor thresholds
        # (e.g. an HSH Discord member's 143.03 def vs Azu lives between damage
        # tiers at 142.34 and 144.41).
        if score_arrays and (atk_cut > 0 or def_cut > 0):
            probe_results = analysis.probe_tier_cutoff_flips(
                data_obj, score_arrays, moveset_idx,
                atk_cut, def_cut, hp_cut,
                scenarios, opponents,
            )
            if probe_results:
                # Group by opponent, union scenarios
                _probe_opps: dict = {}
                for pr in probe_results:
                    _probe_opps.setdefault(pr['opponent'], set()).add(
                        tuple(pr['scenario']))
                # Filter out opponents already covered by anchor bullets
                _anchor_opps = {r['opponent'] for r in tier_records}
                _new_opps = {o for o in _probe_opps if o not in _anchor_opps}
                if _new_opps:
                    parts.append(
                        '<p class="dd-small" style="margin-top:6px">'
                        '<b style="color:var(--notable)">Additional matchup flips '
                        'at this tier\'s spec</b> (not explained by a single '
                        'anchor - may involve HP or multi-stat interactions):'
                        '</p>\n'
                    )
                    parts.append('<ul class="dd-threshold-list">\n')
                    for opp in sorted(_new_opps):
                        scens = sorted(_probe_opps[opp])
                        scen_str = ', '.join(scenario_label(s) for s in scens)
                        parts.append(
                            f'<li>vs {_opp_b(opp)} '
                            f'(<span class="dd-gain">{scen_str}</span>)'
                            f'</li>\n'
                        )
                    parts.append('</ul>\n')

        # --- Member IVs (collapsed, with expand toggle) ---
        if tier_ivs:
            tier_ivs.sort(key=lambda iv: avg_ranks[iv])
            parts.append(
                f'<details class="dd-flip-detail">'
                f'<summary>Member IVs ({n_members})</summary>\n'
            )
            # Per-shield Score Δ vs rank-1 (0v0, 1v1, 2v2). Uses the
            # pvpoke-default / bait-on score mode; dropdown reactivity
            # to Shields / Opp-IV / Bait is future XL-candy-tool work
            # (see TODO.md "Pre-ship: XL-candy-decision tool" + the
            # JS-populated Mirror CMP % / Score Δ plan).
            _target_scens = [(0, 0), (1, 1), (2, 2)]
            _target_scen_labels = [scenario_label(s) for s in _target_scens]
            _scen_list = [tuple(s) for s in data_obj.get('scenarios', [])]
            _target_scen_idx = []
            for pair in _target_scens:
                try:
                    _target_scen_idx.append(_scen_list.index(pair))
                except ValueError:
                    _target_scen_idx.append(None)
            # The analysis grid ('pvpoke' on a blob without a recorded
            # analysis mode).
            _scores_flat = (score_arrays.get(
                f'{moveset_idx}_{analysis_page_mode(data_obj)}')
                            if score_arrays else None)
            _n_opps = data_obj.get('nOpponents', 0)
            _n_scen = len(_scen_list)
            _rank1_iv = data_obj.get('rank1RefIvIdx')
            _per_scen_rank1: list = [None, None, None]
            _have_per_shield = (_scores_flat is not None
                                and _rank1_iv is not None
                                and _n_opps > 0)
            if _have_per_shield:
                for i, si in enumerate(_target_scen_idx):
                    if si is None:
                        continue
                    base = _rank1_iv * _n_scen * _n_opps + si * _n_opps
                    s = sum(_scores_flat[base + oi] for oi in range(_n_opps))
                    _per_scen_rank1[i] = s / _n_opps
            # Column count: 6 fixed + 3 per-shield (if available).
            n_cols = 9 if _have_per_shield else 6
            parts.append('<table class="dd-table dd-narrow">\n')
            if _have_per_shield:
                _shield_header = ''.join(
                    f'<th title="Avg score minus the rank-1-by-stat-product '
                    f'IV\'s avg score, both at the {lbl} shield scenario. '
                    f'Positive = this IV outscores rank-1 in {lbl}.">'
                    f'{lbl} Δ</th>'
                    for lbl in _target_scen_labels
                )
            else:
                _shield_header = ''
            parts.append(
                '<tr><th>IV</th><th>Atk</th><th>Def</th><th>HP</th>'
                '<th>Avg rank</th>'
                '<th title="Matchup wins gained minus lost vs the '
                'PvPoke default reference IV. Hover each cell for '
                'the gain/loss breakdown.">Net flips</th>'
                f'{_shield_header}</tr>\n'
            )
            n_to_render = min(len(tier_ivs), max_members_rendered)
            n_truncated = len(tier_ivs) - n_to_render
            for row_i, iv in enumerate(tier_ivs[:n_to_render]):
                triple = (data_obj['ivA'][iv], data_obj['ivD'][iv],
                          data_obj['ivS'][iv])
                _g, _l, net = flip_map.get(iv, (0, 0, 0))
                nc = 'dd-gain' if net > 0 else ('dd-loss' if net < 0 else '')
                # Build hover text with matchup names when available.
                # Full list (no truncation) so mirror-specific matchups
                # like "Tinkaton 1v1" / "Tinkaton 2v2" land visibly
                # instead of being hidden behind a "+N more" tail - the
                # person-deciding-which-IV-to-build needs every flip
                # entry to distinguish lead-vs-closer builds.
                fd = (flips_detail or {}).get(iv)
                if fd:
                    hover_lines = []
                    if fd.get('gains'):
                        gain_names = [f"{e['opponent']} {e['scenario']}"
                                      for e in fd['gains']]
                        hover_lines.append(f"Gained: {', '.join(gain_names)}")
                    if fd.get('losses'):
                        loss_names = [f"{e['opponent']} {e['scenario']}"
                                      for e in fd['losses']]
                        hover_lines.append(f"Lost: {', '.join(loss_names)}")
                    flip_hover = '\n'.join(hover_lines) if hover_lines else f'net {net:+d}'
                else:
                    flip_hover = (f'+{_g} gained, -{_l} lost vs reference IV '
                                  f'(net {net:+d})')
                # Per-shield Δ cells.
                _shield_cells = ''
                if _have_per_shield:
                    for i, si in enumerate(_target_scen_idx):
                        if si is None or _per_scen_rank1[i] is None:
                            _shield_cells += '<td class="dd-small">-</td>'
                            continue
                        base = iv * _n_scen * _n_opps + si * _n_opps
                        s = sum(_scores_flat[base + oi] for oi in range(_n_opps))
                        iv_avg = s / _n_opps
                        d = iv_avg - _per_scen_rank1[i]
                        cls = ('dd-gain' if d > 0.05
                               else ('dd-loss' if d < -0.05 else ''))
                        _shield_cells += f'<td class="{cls}">{d:+.1f}</td>'
                row_cls = (' class="dd-slayer-hidden"'
                           if row_i >= max_members_shown else '')
                parts.append(
                    f'<tr{row_cls}>'
                    f'<td>{triple[0]}/{triple[1]}/{triple[2]}'
                    f'{efficient_crown_html(data_obj, iv)}</td>'
                    f'<td>{data_obj["ivAtk"][iv]:.2f}</td>'
                    f'<td>{data_obj["ivDef"][iv]:.2f}</td>'
                    f'<td>{data_obj["ivHp"][iv]}</td>'
                    f'<td>#{avg_ranks[iv]}</td>'
                    f'<td class="{nc}"{tooltip_attr(flip_hover)}>'
                    f'{net:+d}</td>'
                    f'{_shield_cells}</tr>\n'
                )
            if n_truncated > 0:
                parts.append(
                    f'<tr class="dd-slayer-hidden"><td colspan="{n_cols}" '
                    f'class="dd-small">… {n_truncated} more not rendered '
                    f'(top {n_to_render} by avg rank shown)</td></tr>\n'
                )
            parts.append('</table>\n')
            n_expandable = min(n_to_render, n_members)
            if n_expandable > max_members_shown:
                parts.append(
                    f'<button class="dd-slayer-toggle" '
                    f'onclick="(function(btn){{'
                    f'var t=btn.previousElementSibling;'
                    f'var rows=t.querySelectorAll(\'tr.dd-slayer-hidden\');'
                    f'var shown=rows.length>0&&rows[0].classList.contains(\'dd-slayer-shown\');'
                    f'rows.forEach(function(r){{r.classList.toggle(\'dd-slayer-shown\',!shown);}});'
                    f'btn.textContent=shown'
                    f'?\'Show top {n_expandable} IVs\''
                    f':\'Collapse to top {max_members_shown}\';'
                    f'}})(this)">Show top {n_expandable} IVs</button>\n'
                )
            parts.append('</details>\n')
        else:
            # Mirror the existing tier-summary "0 spreads" callout: tell the
            # reader whether nothing reaches the spec or whether everything
            # also clears a stricter tier above (the tier-priority artifact).
            all_meeting = 0
            for iv in range(n_ivs):
                meets = True
                if atk_cut > 0 and data_obj['ivAtk'][iv] < atk_cut:
                    meets = False
                if def_cut > 0 and data_obj['ivDef'][iv] < def_cut:
                    meets = False
                if hp_cut > 0 and data_obj['ivHp'][iv] < hp_cut:
                    meets = False
                if meets:
                    all_meeting += 1
            if all_meeting > 0:
                parts.append(
                    f'<p class="dd-small">{all_meeting} IV spread'
                    f'{"s" if all_meeting != 1 else ""} meet this spec, '
                    f'but all also qualify for a stricter tier above.</p>\n'
                )
            else:
                parts.append(
                    '<p class="dd-small">0 IV spreads can reach this spec '
                    'at this CP cap.</p>\n'
                )

        parts.append('</div>\n')  # rec-card
    parts.append('</div>\n')  # rec-grid
    return ''.join(parts)


def generate_threshold_descriptions(flips, data, avg_scores, ranked, opp_iv_mode,
                                    has_bait_axis=False):
    """Generate HSH/RyanSwag-style threshold descriptions from flip data.

    Returns list of HTML paragraphs describing key stat thresholds with
    matchup justification.
    """
    # Collect all unique (opponent, scenario) flips across IVs and find
    # which stat change drives the flip
    opp_label = 'PvPoke default' if parse_mode(opp_iv_mode)[0] == 'pvpoke' else 'rank 1'

    # Group flips by opponent+scenario to find common themes
    opp_scene_gains = {}  # (opp, scene) -> list of (iv, delta)
    opp_scene_losses = {}
    opp_scene_bait = {}   # (opp, scene) -> union of bait_modes across entries
    for iv, fd in flips.items():
        for e in fd['gains']:
            key = (e['opponent'], e['scenario'])
            opp_scene_gains.setdefault(key, []).append((iv, e['iv_score'] - e['ref_score']))
            opp_scene_bait.setdefault(key, set()).update(e.get('bait_modes', set()))
        for e in fd['losses']:
            key = (e['opponent'], e['scenario'])
            opp_scene_losses.setdefault(key, []).append((iv, e['ref_score'] - e['iv_score']))
            opp_scene_bait.setdefault(key, set()).update(e.get('bait_modes', set()))

    lines = []

    # Attack thresholds: flips where higher-atk IVs gain matchups
    # Defense/HP thresholds: flips where higher-bulk IVs gain matchups
    # We identify these by checking the stat profile of IVs that gain vs lose

    # Most common gain matchups (by how many IVs gain them)
    gain_counts = sorted(opp_scene_gains.items(), key=lambda x: len(x[1]), reverse=True)
    for (opp, scene), iv_deltas in gain_counts[:6]:
        n = len(iv_deltas)
        avg_delta = sum(d for _, d in iv_deltas) / n
        # What stat distinguishes IVs that get this gain?
        gain_ivs = [iv for iv, _ in iv_deltas]
        gain_atk = sum(data['ivAtk'][iv] for iv in gain_ivs) / len(gain_ivs)
        gain_def = sum(data['ivDef'][iv] for iv in gain_ivs) / len(gain_ivs)
        gain_hp = sum(data['ivHp'][iv] for iv in gain_ivs) / len(gain_ivs)
        top = ranked[:50]
        ntop = len(top) or 1   # divide by the actual count, not a literal 50
        pop_atk = sum(data['ivAtk'][iv] for iv in top) / ntop
        pop_def = sum(data['ivDef'][iv] for iv in top) / ntop
        pop_hp = sum(data['ivHp'][iv] for iv in top) / ntop

        # Which stat differs most?
        diffs = [('Atk', gain_atk - pop_atk, gain_atk),
                 ('Def', gain_def - pop_def, gain_def),
                 ('HP', gain_hp - pop_hp, gain_hp)]
        dominant = max(diffs, key=lambda x: abs(x[1]))

        # Minimum interesting difference: 0.5 for the continuous stats,
        # a full point for integer HP. (The old rule exempted HP from
        # suppression entirely, so a 0.2-HP "preference" printed as
        # "favors higher HP" — 2026-06-11 review, R13.)
        min_delta = 1.0 if dominant[0] == 'HP' else 0.5
        if abs(dominant[1]) < min_delta:
            stat_note = ''
        elif dominant[1] > 0:
            stat_note = f' (favors higher {dominant[0]}, avg {dominant[2]:.1f})'
        else:
            stat_note = f' (favors lower {dominant[0]}, avg {dominant[2]:.1f})'

        bait_badge = ''
        if has_bait_axis:
            bm = opp_scene_bait.get((opp, scene), set())
            if bm == {'bait'}:
                bait_badge = ' <span class="dd-badge" style="background:var(--surface-2);color:var(--accent)">[bait only]</span>'
            elif bm == {'nobait'}:
                bait_badge = ' <span class="dd-badge" style="background:var(--surface-2);color:var(--accent)">[no-bait only]</span>'

        opp_c = _opp_color(opp)
        lines.append(
            f'<li><b style="color:{opp_c}">{opp} {scene}</b> - '
            f'{n} of top IVs gain this matchup vs {opp_label} opponent '
            f'(avg +{avg_delta:.0f} score){stat_note}{bait_badge}</li>'
        )

    # Most common loss matchups
    loss_counts = sorted(opp_scene_losses.items(), key=lambda x: len(x[1]), reverse=True)
    if loss_counts:
        lines.append('<li class="dd-loss-item"><b>Common losses:</b> ')
        loss_parts = []
        for (opp, scene), iv_deltas in loss_counts[:4]:
            n = len(iv_deltas)
            loss_parts.append(f'{_opp_b(opp)} {scene} ({n} IVs)')
        lines.append(', '.join(loss_parts) + '</li>')

    return lines


def scenario_ranks(scores_flat, nIvs, nS, nO):
    """Compute per-scenario ranks and overall average ranks/scores."""
    scene_ranks = []
    for si in range(nS):
        ss = [sum(scores_flat[iv * nS * nO + si * nO + oi] for oi in range(nO)) for iv in range(nIvs)]
        order = sorted(range(nIvs), key=lambda i: ss[i], reverse=True)
        ranks = [0] * nIvs
        for r, idx in enumerate(order):
            ranks[idx] = r + 1
        scene_ranks.append(ranks)
    avg_scores = [sum(scores_flat[iv * nS * nO + si * nO + oi] for si in range(nS) for oi in range(nO)) / (nS * nO) for iv in range(nIvs)]
    avg_order = sorted(range(nIvs), key=lambda i: avg_scores[i], reverse=True)
    avg_ranks = [0] * nIvs
    for r, idx in enumerate(avg_order):
        avg_ranks[idx] = r + 1
    return scene_ranks, avg_ranks, avg_scores, avg_order




















# ---------------------------------------------------------------------------
# Mirror slayer iteration HTML
# ---------------------------------------------------------------------------

def _parent_clear_stats(rows):
    """Per-parent clear rates over a table's emitted rows.

    Returns (rates, saturated): rates maps parent -> fraction of rows
    clearing at least one of its sub-anchors; saturated is the set of
    parents cleared by EVERY row. Feeds the signal-loss remedy
    (2026-06-11, Michael's 4+3 hybrid pick): saturated parents are
    hoisted into a single "every build clears" callout instead of
    repeating on each row, and the remaining badges are rarity-coded.
    """
    n = len(rows)
    if n == 0:
        return {}, set()
    counts: dict = {}
    for r in rows:
        for parent, subs in (r.get('_anchor_tags', {}) or {}).items():
            if subs:
                counts[parent] = counts.get(parent, 0) + 1
    rates = {p: c / n for p, c in counts.items()}
    saturated = {p for p, c in counts.items() if c == n}
    return rates, saturated


def _anchor_tags_cell(r, parent_rates=None, skip_parents=None):
    """Badge-wall HTML + cell-level summary tooltip for a row's anchor tags.

    One badge per parent anchor. Badge VISIBLE TEXT uses
    derive_short_name() -- typically 3-6 characters (e.g. "lic", "mirb",
    "lic^lur", "c:lur"). The badge HOVER tooltip carries the long form
    (parent_display_name) plus the per-sub-anchor labels (e.g.
    "close_combat->125, rage_fist->78"), so the abbreviation stays
    decipherable. The returned cell title is a one-line summary (parent
    count + kind breakdown) rather than a per-parent dump.

    Returns (tags_cell_html, cell_title_text).
    """
    tag_bits = []
    n_parents_by_kind = {'damage_breakpoint': 0, 'bulkpoint': 0, 'cmp': 0}
    n_total_subs = 0
    n_skipped = 0
    anchor_tags = r.get('_anchor_tags', {}) or {}
    for parent in sorted(anchor_tags.keys()):
        subs = anchor_tags[parent]
        if not subs:
            continue
        if skip_parents and parent in skip_parents:
            # Saturated parent: hoisted into the table-level
            # "every build below clears" callout (option 4).
            n_skipped += 1
            continue
        labels = sorted({s_.label or s_.name for s_ in subs})
        long_name = (subs[0].parent_display_name or parent)
        short = derive_short_name(parent)
        n_subs = len(labels)
        if n_subs == 1:
            badge_text = short
            sub_labels_text = labels[0]
            # Single-sub-anchor parents (Level 1, Level 2, CMP): no count
            # suffix; the tooltip leads with "clears <single sub-anchor>".
            hover_first_line = f'{long_name} · clears {sub_labels_text}'
        else:
            badge_text = (f'{short}<span class="dd-anchor-tag-count">'
                          f'×{n_subs}</span>')
            sub_labels_text = ", ".join(labels)
            # Level 3 discover-mode parents: badge shows "<short>xN"; the
            # tooltip explains that xN means "this IV passes N of the
            # parent's sub-anchors" so the abbreviation isn't cryptic.
            hover_first_line = f'{long_name} · clears {n_subs} sub-anchors'
        rate = (parent_rates or {}).get(parent)
        rarity_cls = ''
        rate_line = ''
        if rate is not None:
            # Rarity coding (option 3): the rarer a parent is within
            # this table's builds, the hotter its badge.
            if rate <= 0.25:
                rarity_cls = ' dd-tag-rare'
            elif rate <= 0.60:
                rarity_cls = ' dd-tag-uncommon'
            rate_line = f'\ncleared by {rate:.0%} of the builds in this table'
        hover_text_str = (
            f'{hover_first_line}\n'
            f'{parent}\n'
            f'{sub_labels_text}'
            f'{rate_line}'
        )
        tag_bits.append(
            f'<span class="dd-anchor-tag{rarity_cls}"'
            f'{tooltip_attr(hover_text_str)}>'
            f'{badge_text}</span>'
        )
        kind = subs[0].kind
        if kind in n_parents_by_kind:
            n_parents_by_kind[kind] += 1
        n_total_subs += n_subs
    if tag_bits:
        tags_cell = ' '.join(tag_bits)
    elif n_skipped:
        # Everything this row clears is in the shared callout above.
        tags_cell = '<span style="color:var(--text-muted)">common set only</span>'
    else:
        tags_cell = '-'
    n_total_parents = sum(n_parents_by_kind.values())
    if n_total_parents == 0:
        cell_title = 'No anchors cleared'
    else:
        kind_parts = []
        if n_parents_by_kind['damage_breakpoint']:
            kind_parts.append(f"{n_parents_by_kind['damage_breakpoint']} brkp")
        if n_parents_by_kind['bulkpoint']:
            kind_parts.append(f"{n_parents_by_kind['bulkpoint']} blkp")
        if n_parents_by_kind['cmp']:
            kind_parts.append(f"{n_parents_by_kind['cmp']} cmp")
        cell_title = (
            f'Clears {n_total_parents} anchors '
            f'({" · ".join(kind_parts)}) '
            f'· {n_total_subs} sub-anchors total. '
            f'Hover any badge for per-anchor detail.'
        )
    return tags_cell, cell_title


def render_mirror_slayer_html(ctx_or_slayer=None, *, slayer_iter_result=None,
                              data_obj=None, moveset_idx=0):
    """Render the Slayer Builds section of the Results pane.

    Two first-class archetype tables (Anchors-First, CMP-First) built by
    ``build_slayer_archetypes``, plus the Nash-iteration round diagnostics
    in a collapsed details block. Accepts either an ``AnalysisContext`` as
    the first positional arg or explicit keyword args
    (``slayer_iter_result``, ``data_obj``, ``moveset_idx``).  Returns an
    HTML string (empty if no slayer iteration ran).
    """
    if ctx_or_slayer is not None and isinstance(ctx_or_slayer, AnalysisContext):
        slayer_iter_result = ctx_or_slayer.slayer_iter_result
        data_obj = ctx_or_slayer.data_obj
        moveset_idx = ctx_or_slayer.moveset_idx
    if not slayer_iter_result or not slayer_iter_result.get('final'):
        return ''
    parts = []

    metric_label = slayer_iter_result.get('metric', 'all')
    max_rounds_arg = slayer_iter_result.get('max_rounds_arg', 4)
    metric_explain = {
        'all': 'per opponent, credit = shield scenarios won / 9',
        'even': 'per opponent, credit = even shields (0v0/1v1/2v2) won / 3',
        'even-strict': 'per opponent, credit = 1 only when ALL three even shields are won',
    }.get(metric_label, '')
    rounds_run = slayer_iter_result.get('rounds_run', 0)
    converged = slayer_iter_result.get('converged', False)
    final_pool = len(slayer_iter_result.get('final', []))
    categories = slayer_iter_result.get('categories', {})
    n_af = len(categories.get('Anchors-First Slayer', []) or [])
    n_cf = len(categories.get('CMP-First Slayer', []) or [])
    parts.append(
        f'<details class="dd-collapsible" id="dd-slayer-builds">'
        f'<summary class="dd-h3" style="cursor:pointer">'
        f'Slayer Builds '
        f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
        f'({n_af} anchors-first, {n_cf} cmp-first; mirror population '
        f'{final_pool}, {rounds_run} round{"s" if rounds_run != 1 else ""}, '
        f'{"converged" if converged else "max rounds reached"})</span>'
        f'</summary>\n'
    )
    parts.append(
        f'<p class="dd-small dd-prose">Two mirror-focused build archetypes '
        f'for {data_obj.get("species", "this species")}. '
        f'<strong>Anchors-First</strong>: lock in the named break/bulkpoints, '
        f'then take as much Charge Move Priority as possible. '
        f'<strong>CMP-First</strong> (the &ldquo;lab mon&rdquo;): take the '
        f'max-attack spreads and see which anchors they keep or sacrifice. '
        f'Both are computed directly from the anchor thresholds - the '
        f'Nash-style mirror iteration below only supplies the opponent '
        f'population that the CMP and mirror-wins columns are measured '
        f'against.</p>\n'
    )

    # Iteration details -- collapsed by default
    parts.append(
        '<details class="dd-flip-detail">'
        '<summary>Mirror population (iteration details)</summary>\n'
    )
    parts.append(f'<p>Nash-style iterative discovery of the '
                 f'{data_obj.get("species", "mirror")} mirror opponent '
                 f'population. Each round tests focal IVs against the '
                 f'previous round\'s top pool under a graded metric '
                 f'(fractional wins, avg-score tiebreak), so the pool cap '
                 f'holds instead of exploding on integer-win ties.</p>\n')
    parts.append(f'<p class="dd-small"><b>Metric:</b> <code>{metric_label}</code> '
                 f'({metric_explain}) | <b>Max rounds:</b> {max_rounds_arg}</p>\n')
    parts.append(f'<p class="dd-small">'
                 f'{slayer_iter_result.get("cache_stats", "")}</p>\n')
    history = slayer_iter_result.get('history', [])
    if history:
        parts.append('<table class="dd-table dd-narrow">\n')
        parts.append('<tr><th>Round</th><th>Survivors</th><th>Max Wins</th><th>Top Avg Score</th></tr>\n')
        for ri, top in enumerate(history):
            if not top:
                continue
            parts.append(f'<tr><td>{ri}</td><td>{len(top)}</td>'
                         f'<td>{top[0]["total_wins"]}</td>'
                         f'<td>{top[0]["avg_score"]:.1f}</td></tr>\n')
        parts.append('</table>\n')
    parts.append('</details>\n')

    # Archetype cards
    resolved_anchors = slayer_iter_result.get('resolved_anchors', []) or []

    # Summarize resolved anchors (for the intro paragraph and
    # Level 3 sub-anchor distribution report).
    anchor_parents: dict[str, list] = {}
    for a in resolved_anchors:
        anchor_parents.setdefault(a.parent, []).append(a)

    CATEGORY_DESCRIPTIONS = {
        'Anchors-First Slayer': (
            'Hit the important break/bulkpoints first, then win Charge '
            'Move Priority as much as possible. Members clear the '
            '<em>maximum achievable number</em> of counted anchor '
            'parents - explicit TOML anchors always count, '
            'auto-generated ones only when they are selective (cleared '
            'by less than half the IV space, so &ldquo;everyone passes '
            'it&rdquo; anchors can&rsquo;t saturate the archetype). '
            'Ranked by Top-Mirror CMP&nbsp;%, then attack. '
            '<strong>Hidden when no counted anchor resolves.</strong>'),
        'CMP-First Slayer': (
            'The &ldquo;lab mon&rdquo; build: win Charge Move Priority '
            'first, pick up anchors as a secondary goal. Rows are the '
            'max-attack spreads in the IV space, ranked by attack; the '
            'Anchors column reports what each clears vs sacrifices - '
            'no anchor is required for membership.'),
    }

    if categories:
        # Build a map of IV -> set of non-empty categories it appears in
        iv_categories = {}
        for cat_name, cat_ivs in categories.items():
            if not cat_ivs:
                continue
            for r in cat_ivs:
                iv_categories.setdefault(r['iv'], set()).add(cat_name)

        if resolved_anchors:
            n_parents = len(anchor_parents)
            n_subs = len(resolved_anchors)
            n_counted = next(
                (r['n_counted_parents'] for civs in categories.values()
                 for r in civs if 'n_counted_parents' in r), 0)
            parts.append(
                f'<p class="dd-small">Each row is tagged with the '
                f'set of named anchors it passes. {n_parents} parent '
                f'anchor(s) resolved to {n_subs} concrete threshold '
                f'check(s) - Level&nbsp;3 discover-mode anchors expand '
                f'into a family of sub-anchors (one per discovered '
                f'(move,&nbsp;tier) breakpoint). {n_counted} parent(s) '
                f'are counted for Anchors-First membership. See the '
                f'Tags column for per-IV detail; IVs that fit '
                f'<em>both</em> archetypes are marked with '
                f'cross-category badges.</p>\n'
            )
        else:
            parts.append(
                '<p class="dd-small">No named anchors are configured '
                'for this species/league (or none resolved). '
                'Anchors-First Slayer will be empty; CMP-First Slayer '
                'still ranks the max-attack spreads. Add anchors to the '
                'species <code>thresholds/*.toml</code> file to enable '
                'the anchor checklist.</p>\n'
            )

        # Tag-compactness JS -- defined once, used by all cards.
        parts.append("""<script>
function ddToggleTagsCompact(btn) {
  // Toggle the dd-tags-compact class on every inner tag wrapper across all
  // slayer cards. The wrapper is a <div> nested inside the <td> because
  // <td> uses display:table-cell which ignores max-height. Default state
  // is "compact" (capped at ~2 lines with a fade gradient at the bottom).
  // Click expands to full height so the badge wall is fully visible.
  // Mixed prior state (some cells individually toggled) is collapsed onto
  // a single state based on the first cell's current class.
  var inners = document.querySelectorAll('.dd-anchor-tags-inner');
  if (!inners.length) return;
  var nowExpanded = inners[0].classList.contains('dd-tags-compact');
  inners.forEach(function(c) { c.classList.toggle('dd-tags-compact', !nowExpanded); });
  btn.textContent = nowExpanded ? 'Compact tags' : 'Expand all tags';
}
function ddToggleTagsCompactCell(event) {
  // Per-cell click toggle. Flips the dd-tags-compact class on just the
  // clicked inner wrapper. Ignores clicks that originated inside an
  // anchor badge so badge hover tooltips keep working without
  // accidentally collapsing or expanding the cell. The bulk button
  // still works on top of any per-cell state -- it forces every cell to
  // a single state based on the first cell.
  if (event.target.closest('.dd-anchor-tag')) return;
  event.currentTarget.classList.toggle('dd-tags-compact');
}
</script>
""")

        parts.append(
            '<button class="dd-tags-toggle" '
            'onclick="ddToggleTagsCompact(this)">Expand all tags</button>\n'
        )
        parts.append('<div class="dd-rec-grid">\n')
        CAT_ABBREV = {'Anchors-First Slayer': 'AF', 'CMP-First Slayer': 'CF'}
        CAT_COLORS = {'Anchors-First Slayer': 'var(--cat-anchors)',
                      'CMP-First Slayer': 'var(--cat-cmp)'}
        # Hard cap on rows emitted into the HTML per card. Anchors-First
        # membership can be broad when the max-cleared anchor tier is easy;
        # the full member set still feeds the scatter overlay and Notable
        # IVs, but the table emits at most this many rows and the note
        # under the table says how many were dropped (no silent caps).
        HTML_ROW_CAP = 100
        _table_uid = 0
        _ms_prefix = f"ms{moveset_idx}"
        for cat_name, cat_ivs in categories.items():
            if not cat_ivs:
                continue  # hide empty archetypes (Anchors-First w/o anchors)
            desc = CATEGORY_DESCRIPTIONS.get(cat_name, '')
            n_total = len(cat_ivs)
            emitted = cat_ivs[:HTML_ROW_CAP]
            n_emitted = len(emitted)
            n_visible = min(n_emitted, 10)  # top N visible by default
            # Top-quartile highlighting: first ceil(n_emitted / 4) rows
            n_quartile = max(1, (n_emitted + 3) // 4)

            _table_uid += 1
            card_id = f"{_ms_prefix}-slayer-{_table_uid}"
            # External-link anchor on the rec-card div, derived from the
            # category name (e.g. 'mirror-anchors-first-slayer'). card_id
            # above is the moveset-scoped prefix for the expand toggle so
            # handles don't collide across movesets on a single page.
            mirror_slug = f'mirror-{opp_slug(cat_name)}'

            parts.append(f'<div class="dd-rec-card" id="{mirror_slug}">\n')
            parts.append(
                f'<h4>{cat_name} '
                f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
                f'({n_total} IV{"s" if n_total != 1 else ""})'
                f'</span></h4>\n'
            )
            if desc:
                parts.append(f'<p class="dd-small dd-prose">{desc}</p>\n')

            # Scanner export: an archetype IS a member-IV set, so it gets the
            # same "Copy for IV scanner" button as matchup cards -- export the
            # explicit IV list. Gated at <= 300 members: a truncated IV list
            # silently misses owned mons, so beyond that omit the button rather
            # than ship a wrong scan target (matches the matchup-card rule).
            if n_total <= 300:
                parts.append(_scanner_button_html(
                    data_obj.get('species') or 'Species',
                    data_obj.get('league') or 'great', cat_name,
                    {'attack': 0, 'defense': 0, 'stamina': 0,
                     'ivs': [list(r['iv']) for r in cat_ivs]}))

            # Signal-loss remedy (2026-06-11, Michael's 4+3 hybrid pick):
            # parents cleared by EVERY emitted build say so ONCE here
            # instead of repeating on each row, and the per-row badges
            # that remain are rarity-coded by their clear rate within
            # this table. Cohort = the emitted rows (what the reader
            # sees; membership beyond the HTML cap feeds the scatter
            # and Notable IVs unchanged).
            parent_rates, saturated = _parent_clear_stats(emitted)
            if saturated:
                sat_bits = []
                for parent in sorted(saturated):
                    long_name = parent
                    for _r in emitted:
                        _subs = (_r.get('_anchor_tags', {}) or {}).get(parent)
                        if _subs:
                            long_name = _subs[0].parent_display_name or parent
                            break
                    sat_bits.append(
                        f'<span class="dd-anchor-tag"'
                        f'{tooltip_attr(long_name + chr(10) + parent + chr(10) + "cleared by every build in this table")}>'
                        f'{derive_short_name(parent)}</span>'
                    )
                parts.append(
                    f'<p class="dd-small" style="margin:4px 0">'
                    f'Every build below clears: {" ".join(sat_bits)} '
                    f'<span style="color:var(--text-muted)">(omitted from the '
                    f'per-row badges; remaining badges are color-coded '
                    f'by rarity within this table)</span></p>\n'
                )

            # Table
            parts.append(
                f'<table class="dd-table dd-narrow" id="{card_id}-table">\n'
            )
            parts.append(
                '<tr><th>IVs</th><th>Atk</th><th>Def</th><th>HP</th>'
                f'<th{tooltip_attr("Counted anchor parents cleared / total counted. Hover the badges for per-anchor detail.")}>Anchors</th>'
                f'<th{tooltip_attr("Fraction of the top-50 same-species IVs (by avg battle score) whose atk this row ties or beats.")}>Top-Mirror CMP&nbsp;%</th>'
                f'<th{tooltip_attr("Same atk comparison, vs the Nash-converged mirror population (see iteration details above).")}>Nash CMP&nbsp;%</th>'
                f'<th{tooltip_attr("Expected matchups won vs the mirror population (fractional shield-scenario credit) / population size.")}>Mirror Wins</th>'
                '<th>Avg</th><th>Also</th></tr>\n'
            )
            for idx, r in enumerate(emitted):
                a, d, s = r['iv']
                # Cross-archetype badges
                others = sorted(iv_categories.get(r['iv'], set()) - {cat_name})
                badges = ''
                for o in others:
                    ab = CAT_ABBREV.get(o, '?')
                    col = CAT_COLORS.get(o, 'var(--text-muted)')
                    badges += (
                        f'<span class="dd-badge" '
                        f'style="color:{col};background:var(--surface-2)"'
                        f'{tooltip_attr(o)}>{ab}</span> '
                    )

                tags_cell, cell_title_attr = _anchor_tags_cell(
                    r, parent_rates=parent_rates, skip_parents=saturated)
                anchors_count = (f"{r.get('n_parents_cleared', 0)}/"
                                 f"{r.get('n_counted_parents', 0)}")
                tm = r.get('top_mirror_cmp')
                nc = r.get('nash_cmp')
                tm_cell = f'{tm:.0f}%' if tm is not None else '-'
                nc_cell = f'{nc:.0f}%' if nc is not None else '-'
                npairs = r.get('n_pairs', 0)
                mw_cell = (f"{r.get('frac_wins', 0.0):.1f}/{npairs}"
                           if npairs else '-')

                # Row classes: collapse-hidden beyond top N until expanded;
                # highlighted if in the top quartile.
                row_cls_parts = []
                if idx < n_quartile:
                    row_cls_parts.append('dd-slayer-top')
                if idx >= n_visible:
                    row_cls_parts.append('dd-slayer-hidden')
                row_cls = f' class="{" ".join(row_cls_parts)}"' if row_cls_parts else ''

                parts.append(
                    f'<tr{row_cls}>'
                    f'<td>{a}/{d}/{s}</td>'
                    f'<td>{r["atk"]:.2f}</td>'
                    f'<td>{r["def_"]:.2f}</td>'
                    f'<td>{r["hp"]}</td>'
                    f'<td class="dd-anchor-tags-cell"'
                    f'{tooltip_attr(cell_title_attr)}>'
                    f'<b>{anchors_count}</b> '
                    f'<div class="dd-anchor-tags-inner dd-tags-compact" '
                    f'onclick="ddToggleTagsCompactCell(event)">'
                    f'{tags_cell}</div></td>'
                    f'<td class="dd-gain">{tm_cell}</td>'
                    f'<td>{nc_cell}</td>'
                    f'<td>{mw_cell}</td>'
                    f'<td>{r["avg_score"]:.1f}</td>'
                    f'<td>{badges}</td></tr>\n'
                )
            parts.append('</table>\n')

            # Expand toggle if there are hidden rows
            if n_emitted > n_visible:
                parts.append(
                    f'<button class="dd-slayer-toggle" '
                    f'onclick="(function(btn){{'
                    f'var t=document.getElementById(\'{card_id}-table\');'
                    f'var rows=t.querySelectorAll(\'tr.dd-slayer-hidden\');'
                    f'var shown=rows.length>0 && rows[0].classList.contains(\'dd-slayer-shown\');'
                    f'rows.forEach(function(r){{r.classList.toggle(\'dd-slayer-shown\', !shown);}});'
                    f'btn.textContent=shown?\'Show all {n_emitted}\':\'Collapse to top {n_visible}\';'
                    f'}})(this)" >'
                    f'Show all {n_emitted}'
                    f'</button>\n'
                )
            if n_total > n_emitted:
                parts.append(
                    f'<p class="dd-small">Showing the top {n_emitted} of '
                    f'{n_total} member IVs by this archetype\'s ranking; '
                    f'{n_total - n_emitted} more are in the cohort (all '
                    f'still appear in the scatter overlay).</p>\n'
                )
            parts.append('</div>\n')  # rec-card
        parts.append('</div>\n')  # rec-grid

        # Level 3 sub-anchor distribution: for each Level 3 parent, show
        # how many survivors clear each sub-anchor. This is the
        # "discover-mode" output -- what BPs and bulkpoints actually
        # matter here. Includes both damage_breakpoint (atk-side) and
        # bulkpoint (def-side) Level 3 parents; the per-row "Threshold"
        # cell is annotated with " atk" or " def" so the two kinds are
        # visually distinct in a single combined table.
        level3_parents = []
        for parent, subs in anchor_parents.items():
            if len(subs) > 1 and all(
                s_.kind in ('damage_breakpoint', 'bulkpoint') for s_ in subs
            ):
                level3_parents.append((parent, subs))
        if level3_parents and slayer_iter_result.get('final'):
            all_survivors = slayer_iter_result['final']
            parts.append(
                '<h4 class="dd-h3" style="margin-top:16px">'
                'Level&nbsp;3 sub-anchor distribution '
                '(breakpoints + bulkpoints)</h4>\n'
            )
            parts.append(
                '<p class="dd-small">For each discover-mode anchor, how '
                'many survivors in the full cohort clear each '
                '(move,&nbsp;tier) sub-anchor. Atk-side rows are '
                'breakpoints (focal&nbsp;atk needed to deal more damage); '
                'def-side rows are bulkpoints (focal&nbsp;def needed to '
                'take less damage). Use this to identify which '
                'sub-anchors actually matter for this species - '
                'high-count rows are the ones worth promoting '
                'to Level&nbsp;1 in the TOML.</p>\n'
            )
            for parent, subs in sorted(level3_parents):
                opp_name = subs[0].opponent if subs[0].opponent else parent
                parts.append(
                    f'<details class="dd-flip-detail">'
                    f'<summary>{_opp_strong(opp_name, parent)} '
                    f'<span class="dd-small">({len(subs)} sub-anchors)'
                    f'</span></summary>\n'
                )
                parts.append('<table class="dd-table dd-narrow">\n')
                parts.append(
                    '<tr><th>Sub-anchor</th><th>Threshold</th>'
                    '<th>Clears</th><th>%</th></tr>\n'
                )
                # Sort sub-anchors by threshold ascending (easier tiers first)
                subs_sorted = sorted(subs, key=lambda x: x.threshold_value)
                for sub in subs_sorted:
                    n_clear = sum(
                        1 for sv in all_survivors
                        if sub.passes(sv['atk'], sv['def_'])
                    )
                    pct = 100.0 * n_clear / len(all_survivors) if all_survivors else 0
                    # Annotate threshold with which stat it targets so
                    # bp/blkp aren't visually conflated.
                    stat_label = 'atk' if sub.target_stat == 'atk' else 'def'
                    parts.append(
                        f'<tr><td>{sub.label}</td>'
                        f'<td>{sub.threshold_value:.2f} {stat_label}</td>'
                        f'<td>{n_clear}/{len(all_survivors)}</td>'
                        f'<td>{pct:.0f}%</td></tr>\n'
                    )
                parts.append('</table>\n')
                parts.append('</details>\n')

    parts.append('</details>\n')  # dd-collapsible
    return ''.join(parts)


# ---------------------------------------------------------------------------
# Analysis section renderers (behind the toggle)
# ---------------------------------------------------------------------------

def render_analysis_volatility_html(data_obj, nIvs, nS, scenarios,
                                    scene_ranks, avg_ranks, ranked,
                                    opp_label):
    """Render the Rank Volatility section. Returns an HTML string."""
    parts = []
    parts.append(f'<div class="dd-section" id="dd-volatility">\n<h2 class="dd-h2">Rank Volatility</h2>\n')
    parts.append(f'<p>Each IV is ranked separately for each shield scenario '
                 f'(vs <b>{opp_label}</b> opponent IVs). '
                 f'The numbers in the table are that IV\'s rank out of {nIvs} '
                 f'for each scenario. '
                 f'High range = scenario specialist; low range = generalist.</p>\n')
    parts.append('<table class="dd-table"><tr><th>IVs</th>')
    for s in scenarios:
        _lbl = scenario_label(s)
        parts.append(f'<th title="Rank out of {nIvs} IVs in the {_lbl} shield scenario (1 = best)">{_lbl}</th>')
    parts.append(f'<th title="Overall rank when averaging across all scenarios">Avg</th>'
                 f'<th title="Difference between best and worst scenario rank (lower = more consistent)">Range</th>'
                 f'<th>Tier</th></tr>\n')
    for iv in ranked[:15]:
        row = f'<tr><td>{iv_label(data_obj, iv)}</td>'
        ranks_for_iv = [scene_ranks[si][iv] for si in range(nS)]
        for r in ranks_for_iv:
            cls = ''
            if r <= 10:
                cls = ' class="dd-rank-good"'
            elif r > 1000:
                cls = ' class="dd-rank-bad"'
            row += f'<td{cls}{tooltip_attr(f"Rank {r} out of {nIvs}")}>{r}</td>'
        rng = max(ranks_for_iv) - min(ranks_for_iv)
        row += f'<td><b>{avg_ranks[iv]}</b></td><td>{rng}</td><td>{tier_badge_html(data_obj, iv)}</td></tr>\n'
        parts.append(row)
    parts.append('</table>\n')

    # Most stable top-50
    top50_vols = [(iv, max(scene_ranks[si][iv] for si in range(nS)) - min(scene_ranks[si][iv] for si in range(nS))) for iv in ranked[:50]]
    top50_vols.sort(key=lambda x: x[1])
    parts.append('<h3 class="dd-h3">Most stable top-50 IVs</h3>\n')
    parts.append('<table class="dd-table dd-narrow"><tr><th>IVs</th><th>Avg</th><th>Best</th><th>Worst</th><th title="Best rank minus worst rank">Range</th><th>Tier</th></tr>\n')
    for iv, rng in top50_vols[:8]:
        best = min(scene_ranks[si][iv] for si in range(nS))
        worst = max(scene_ranks[si][iv] for si in range(nS))
        parts.append(f'<tr><td>{iv_label(data_obj, iv)}</td><td>{avg_ranks[iv]}</td><td class="dd-rank-good">{best}</td><td>{worst}</td><td>{rng}</td><td>{tier_badge_html(data_obj, iv)}</td></tr>\n')
    parts.append('</table></div>\n')

    return ''.join(parts)


def render_analysis_flips_html(data_obj, flip_summary, flips, avg_scores,
                               ranked, ref_iv, opp_label, opp_info_cache,
                               focal_moves, focal_types, ref_atk, ref_def,
                               has_bait_axis=False):
    """Render the Matchup Flip Table section. Returns an HTML string."""
    parts = []
    parts.append(f'<div class="dd-section" id="dd-flips">\n<h2 class="dd-h2">Matchup Flip Table</h2>\n')
    parts.append(f'<p>Matchups crossing 500-point boundary vs reference '
                 f'({iv_label(data_obj, ref_iv)}, {opp_label}).</p>\n')

    parts.append('<table class="dd-table"><tr><th>IVs</th><th>Atk</th><th>Def</th><th>HP</th><th>Avg</th><th>Gains</th><th>Loses</th><th>Net</th><th>Tier</th></tr>\n')
    for iv, g, l, net in flip_summary[:25]:
        nc = 'dd-gain' if net > 0 else ('dd-loss' if net < 0 else '')
        parts.append(f'<tr><td>{iv_label(data_obj, iv)}</td><td>{data_obj["ivAtk"][iv]:.2f}</td><td>{data_obj["ivDef"][iv]:.2f}</td><td>{data_obj["ivHp"][iv]}</td><td>{avg_scores[iv]:.1f}</td><td class="dd-gain">{g}</td><td class="dd-loss">{l}</td><td class="{nc}"><b>{net:+d}</b></td><td>{tier_badge_html(data_obj, iv)}</td></tr>\n')
    parts.append('</table>\n')

    # Detail flips for notable IVs -- with breakpoint narration
    notable = [x for x in flip_summary if abs(x[3]) >= 3 or x[0] in set(ranked[:5])]
    for iv, g, l, net in notable[:8]:
        fd = flips[iv]
        prose = prose_flip_summary(fd, has_bait_axis=has_bait_axis,
                                   expandable=True, id_prefix='fdet')
        parts.append(f'<details class="dd-flip-detail"><summary>{iv_label(data_obj, iv)} - <span class="dd-gain">+{g}</span>/<span class="dd-loss">-{l}</span> (net {net:+d}){tier_badge_html(data_obj, iv)}</summary>\n')
        parts.append(f'<p class="dd-prose">{prose}</p>\n')
        focal_atk_iv = data_obj['ivAtk'][iv]
        focal_def_iv = data_obj['ivDef'][iv]
        focal_hp_iv = data_obj['ivHp'][iv]
        ref_hp_val2 = data_obj['ivHp'][ref_iv]
        for label_text, entries, cls, is_gain in [('Gains', fd['gains'], 'dd-gain', True),
                                                   ('Losses', fd['losses'], 'dd-loss', False)]:
            if entries:
                entries_sorted = sorted(entries, key=lambda e: abs(e['iv_score'] - e['ref_score']), reverse=True)
                parts.append(f'<table class="dd-table dd-narrow"><tr><th>Scen.</th><th>Opponent</th><th>Ref</th><th>IV</th><th>&Delta;</th><th>Why</th></tr>\n')
                for e in entries_sorted:
                    d = e['iv_score'] - e['ref_score']
                    narr = ''
                    opp_name = e['opponent']
                    if opp_name in opp_info_cache and focal_moves:
                        oi = opp_info_cache[opp_name]
                        narr = analysis.narrate_flip(
                            focal_atk_iv, focal_def_iv, focal_hp_iv,
                            ref_atk, ref_def, ref_hp_val2,
                            oi['atk'], oi['def_'], opp_name,
                            focal_moves, oi['moves'],
                            focal_types, oi['types'],
                            is_gain=is_gain,
                        )
                    opp_cell = e['opponent']
                    if has_bait_axis:
                        ebm = e.get('bait_modes', set())
                        if ebm == {'bait'}:
                            opp_cell += ' <span class="dd-badge" style="background:var(--surface-2);color:var(--accent)">[bait only]</span>'
                        elif ebm == {'nobait'}:
                            opp_cell += ' <span class="dd-badge" style="background:var(--surface-2);color:var(--accent)">[no-bait only]</span>'
                    parts.append(f'<tr><td>{e["scenario"]}</td><td>{opp_cell}</td><td>{e["ref_score"]}</td><td class="{cls}">{e["iv_score"]}</td><td class="{cls}">{d:+d}</td><td class="dd-small">{narr}</td></tr>\n')
                parts.append('</table>\n')
        parts.append('</details>\n')
    parts.append('</div>\n')

    return ''.join(parts)


def render_analysis_methods_html(nIvs, nS, nO, data_obj, moveset_label,
                                 opp_iv_mode, ref_iv, opp_label):
    """Render the Methods documentation section. Returns an HTML string."""
    # A strat-analysis page names its play here rather than in a raw mode
    # string (P2); a PvPoke-analysis page is unchanged.
    play = ''
    if parse_policy(opp_iv_mode) != 'pvpoke':
        play = (f" | <strong>Strategy:</strong> "
                f"{PLAY_NAMES[parse_policy(opp_iv_mode)]} (both sides)")
        opp_iv_mode = mode_without_policy(opp_iv_mode)
    return f"""
<div class="dd-section" id="dd-methods">
<h2 class="dd-h2">Methods</h2>
<p>Automated analysis of {nIvs} IV spreads across {nS} shield scenarios against
{nO} opponents ({data_obj.get('opponentLabel', '')}).</p>
<p><strong>Moveset:</strong> {analysis.pretty_moveset(moveset_label)} | <strong>Opp IVs:</strong> {opp_iv_mode}{play}
| <strong>Reference IV:</strong> {iv_label(data_obj, ref_iv)} (PvPoke default)</p>
<dl class="dd-methods-dl">
  <dt>Rank volatility</dt>
  <dd>Each IV is ranked 1-{nIvs} for each scenario independently. The range (best rank minus
  worst rank) shows how scenario-dependent performance is. Low range = generalist; high range = specialist.</dd>
  <dt>Matchup flip analysis</dt>
  <dd>For each IV, we check every (opponent, scenario) pair and compare to the reference IV
  ({iv_label(data_obj, ref_iv)}, {opp_label}). A &ldquo;flip&rdquo; occurs when one IV wins
  (score &gt; 500) and the other does not (&le; 500; 500 = tie). Net flips = gains &minus; losses.</dd>
  <dt>Breakpoint/bulkpoint narration</dt>
  <dd>For each flip, we compute per-hit damage from each move at the focal IV and reference IV
  stats. Damage changes are reported as breakpoints (your moves do more damage), bulkpoints
  (opponent moves do less damage), or their losses. HP differences are also shown.</dd>
</dl>
</div>
"""


# ---------------------------------------------------------------------------
# RETIRED 2026-09-17 (round 8 item 2): the composite-score "Top Picks" cards.
# ---------------------------------------------------------------------------
# ``_render_iv_recommendations`` printed the top three of a composite of
# average-score rank, matchup flips and rank stability -- the one selection
# rule on the page that no other surface used. It named single spreads while
# the "Which one to build?" section two inches below named regions, the two
# lists routinely disagreed (all three picks reading "in no build" beside a
# section recommending builds), and the page had to carry a paragraph
# explaining why. Michael's call, 2026-09-17: one Notable spreads list
# replaces both, in that section, built from the spreads the page already has
# a reason to name (``deep_dive_which_build.notable_html``).
#
# The composite ranking itself is NOT gone from render.py: ``rec_candidates``
# still resolves the page's lead spread and backs ``_ensure_rc`` for the dive
# card. What is gone is its ranking reaching the reader as a ranking.

# ---------------------------------------------------------------------------
# Opponent-centric view ("Threats where your IV matters")
# ---------------------------------------------------------------------------
# Re-pivots all_matchup_boundaries (by opponent) + scores_flat (per cell)
# to answer the player's actual question -- "to beat opponent X, what does
# my IV need?" -- instead of the IV-centric "what does this IV beat?". No
# new simulation: the boundaries are regrouped and the win/loss cells are
# direct scores_flat reads. Subsumes the flat "Stat Thresholds & Matchup
# Flips" boundary dump.


def _og_win(scores_flat, iv, si, oi, nS, nO, win_threshold=WIN_RATING):
    """True iff IV index ``iv`` wins scenario ``si`` vs opponent ``oi``."""
    return scores_flat[iv * nS * nO + si * nO + oi] > win_threshold


def _render_opp_spread_grid(spread_ivs, oi, scenarios, scores_flat, nS, nO,
                            data_obj, win_threshold=WIN_RATING):
    """Per-spread x 9-shield win/loss grid for one opponent (expander L2).

    Columns = the card's rec spreads (``spread_ivs`` = IV indices); rows =
    the 9 shields. Cell = win/loss for (spread, opponent, scenario), plus a
    trailing wins X/9 tally column. Lets the reader compare what each
    recommended IV gets vs this single opponent.
    """
    def _label(iv):
        return (f'{data_obj["ivA"][iv]}/{data_obj["ivD"][iv]}/'
                f'{data_obj["ivS"][iv]}')

    head = ['<tr><th>shields</th>']
    head += [f'<th>{_label(iv)}</th>' for iv in spread_ivs]
    head.append('</tr>')
    rows = [''.join(head)]
    for si, scen in enumerate(scenarios):
        cells = [f'<td class="dd-sg-row">{scenario_label(scen)}</td>']
        for iv in spread_ivs:
            if _og_win(scores_flat, iv, si, oi, nS, nO, win_threshold):
                cells.append('<td class="dd-sg-win">&#10003;</td>')
            else:
                cells.append('<td class="dd-sg-loss">&#10007;</td>')
        rows.append('<tr>' + ''.join(cells) + '</tr>')
    return ('<table class="dd-table dd-narrow dd-spread-grid">'
            + ''.join(rows) + '</table>\n')


def _render_boundary_cutoff_line(b, has_bait_axis):
    """One threshold cutoff <li> for a boundary record, reusing the
    boundary-bullet vocabulary (HP co-condition, bait, energy lead).
    e.g. '1v1, 2v1 flips at Def >= 141.66 + 138 HP [85 IVs clear it]'.
    """
    scen_str = ', '.join(scenario_label(s) for s in sorted(b['scenarios']))
    bait_modes = b.get('bait_modes', set())
    if has_bait_axis and len(bait_modes) == 1:
        scen_str += ' no bait' if 'nobait' in bait_modes else ' with bait'
    energy_modes = b.get('energy_modes', set())
    if energy_modes and 0 not in energy_modes:
        _emin = min(energy_modes)
        scen_str += (f', needs +{_emin} fast move'
                     f'{"s" if _emin > 1 else ""} energy')
    stat_label = 'Atk' if b.get('stat') == 'atk' else 'Def'
    hp_str = (f' + <span class="dd-strong">{b["hp_threshold"]} HP</span>'
              if b.get('hp_threshold') is not None else '')
    return (f'<li><span class="dd-gain">{scen_str}</span> flips at '
            f'<span class="dd-strong">{stat_label} &ge; '
            f'{b["threshold"]:.2f}</span>{hp_str} '
            f'<span class="dd-small">[{b["n_passing"]} IVs clear it]</span></li>')


# On #opp-<slug> navigation (e.g. a click from the dive card), open every
# ancestor <details> of the target (the section + its row) and scroll to it --
# anchor links into a collapsed <details> don't auto-open in most browsers.
_OPP_THREATS_JS = (
    '<script>(function(){function o(){var h=location.hash;'
    'if(!h||h.indexOf("#opp-")!==0)return;'
    'var el=document.getElementById(h.slice(1));if(!el)return;'
    'var p=el;while(p){if(p.tagName==="DETAILS")p.open=true;p=p.parentElement;}'
    'el.scrollIntoView();}window.addEventListener("hashchange",o);'
    'if(document.readyState!=="loading")o();'
    'else document.addEventListener("DOMContentLoaded",o);})();</script>\n')


def _card_pinned_note():
    """The dive card's own "these builds are the league cap's" sentence.

    Imported lazily (deep_dive_card imports this module for ``opp_slug``, so a
    module-level import would be circular) and quoted rather than re-worded:
    the card and the threat rows show the same pinned spreads on the
    best-buddy pass, and two spellings of one caveat is how they drift.
    """
    import deep_dive_card
    return deep_dive_card.PINNED_NOTE


def render_opponent_threats_section(all_matchup_boundaries, scores_flat,
                                    scenarios, opponents, nS, nO, data_obj,
                                    opp_label, has_bait_axis=False,
                                    spread_ivs=None, win_threshold=WIN_RATING,
                                    builds_pinned=False):
    """Opponent-centric "Threats where your build choice matters" section.

    For each opponent, computes whether each recommended spread (``spread_ivs``
    = the card's rec-spread IV indices) wins the matchup OVERALL (a majority of
    the 9 shields). An opponent is a decision row only when the spreads DISAGREE
    -- some recommended build wins it, another loses it -- so the player's build
    choice decides the result; the row shows a win/loss chip per build, a "build
    X" hint, and an expander with the exact stat cutoffs + a per-spread x
    9-shield grid. Opponents every build wins (or every build loses) hoist into
    two one-line callouts. Subsumes the flat boundary dump. No new simulation.
    Returns '' when there is nothing to show.

    The spreads and their names are the DIVE CARD's -- the "Which one to
    build?" builds plus the standouts (``data_obj['recIvs']`` /
    ``['recNames']``, both fed by ``deep_dive_which_build.card_specs``), so a
    chip here names the same spread the card headlines. Before 2026-09-17
    they were the three stat-extreme poles and their style taxonomy
    ("Matchup Hunter", "Max Bulk"), which named spreads no other surface on
    the page showed. ``builds_pinned`` is the best-buddy (L51) pass, whose
    builds are the league cap's: it adds the card's own pinned note.
    """
    if spread_ivs is None:
        spread_ivs = list(data_obj.get('recIvs') or [])
    spread_ivs = [iv for iv in spread_ivs if iv is not None]
    if not spread_ivs or nO == 0 or not scores_flat:
        return ''

    def _ivstr(iv):
        return (f'{data_obj["ivA"][iv]}/{data_obj["ivD"][iv]}/'
                f'{data_obj["ivS"][iv]}')

    # Cutoff records grouped by opponent (the per-opponent expander reads these).
    by_opp: dict = {}
    for b in all_matchup_boundaries or []:
        by_opp.setdefault(b['opponent'], []).append(b)

    spread_names = data_obj.get('recNames') or []

    def _style(i):
        s = spread_names[i] if i < len(spread_names) else ''
        return s or _ivstr(spread_ivs[i])

    def _steal_subject(name):
        """One spread as the SUBJECT of a sentence.

        "Build 1 steals 1v0" is a sentence; "Most matchups won steals 1v0" is
        a fragment, so a standout's noun-phrase name takes an article.
        """
        esc = _html.escape(name)
        if esc.startswith('Build ') or '/' in esc:
            return esc
        return f'the {esc[:1].lower()}{esc[1:]} spread'

    def _all_word(n):
        return {2: 'both spreads', 3: 'all three spreads',
                4: 'all four spreads'}.get(n, f'all {n} spreads')

    def _overall_win(siv, oi):
        # This build wins the matchup OVERALL == a majority of the 9 shields.
        return sum(1 for si in range(nS)
                   if _og_win(scores_flat, siv, si, oi, nS, nO,
                              win_threshold)) > nS // 2

    # Gate: a decision row is an opponent where the recommended spreads DISAGREE
    # on the overall matchup -- some build wins it, another loses it -- so your
    # build CHOICE decides the result. All builds win -> "wins with any build";
    # all lose -> "loses with any build". Per-shield-only differences where every
    # build still wins (or loses) the matchup overall are hoisted, not listed --
    # the section is about where the choice matters.
    def _shield_wins(siv, oi):
        # The shields (as 'AvB' labels) this spread wins vs opponent oi.
        return [scenario_label(scenarios[si])
                for si in range(nS)
                if _og_win(scores_flat, siv, si, oi, nS, nO, win_threshold)]

    decision_rows = []   # (oi, name, outs:list[bool])
    wins_any, loses_any = [], []
    stealable = []       # (oi, name, steals:list[(spread_i, [shield labels])])
    for oi, name in enumerate(opponents):
        outs = [_overall_win(siv, oi) for siv in spread_ivs]
        if all(outs):
            wins_any.append(name)
        elif any(outs):
            decision_rows.append((oi, name, outs))
        else:
            # Loses overall with EVERY recommended spread. But does some
            # spread still STEAL at least one specific shield? If so it's a
            # breakpoint-shield-steal story (the Dragapult-Sim thesis), not
            # a flat loss -- pull it into its own Stealable bucket. The
            # per-(spread, shield) win uses _og_win, exactly like decision
            # rows / the spread grid.
            steals = []
            for i, siv in enumerate(spread_ivs):
                won = _shield_wins(siv, oi)
                if won:
                    steals.append((i, won))
            if steals:
                stealable.append((oi, name, steals))
            else:
                loses_any.append(name)

    parts = []
    parts.append('<details class="dd-collapsible" id="dd-opp-threats">\n')
    parts.append(
        '<summary class="dd-h3" style="cursor:pointer">'
        'Threats where your build choice matters '
        '<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
        f'({len(decision_rows)} decision'
        f'{f", {len(stealable)} stealable" if stealable else ""})'
        '</span></summary>\n')
    parts.append(
        '<p class="dd-small" style="color:var(--text-muted)">The opponents below are the '
        'ones where a different recommended spread <i>flips who wins</i> vs '
        f'{opp_label} opponents, so your build choice decides the result. The '
        'chips show which recommended build wins the matchup overall (a majority '
        f'of the {nS} shields); expand a row for the per-shield grid and the '
        'exact stat cutoffs. The spreads are the ones the dive card names -- '
        'one per build from "Which one to build?", plus the standouts.'
        + (_html.escape(_card_pinned_note()) if builds_pinned else '')
        + '</p>\n')
    parts.append(
        '<p class="dd-small" style="color:var(--text-muted)">'
        f'<b>Flips at</b>: {_html.escape(BOUNDARY_RULE_TIP)}</p>\n')

    def _hoist(label_html, names):
        if not names:
            return ''
        # id="opp-<slug>" on each hoisted name so the card's coverage/flip links
        # land here too (decision rows carry the id on their row div).
        bits = ', '.join(
            f'<span{opp_anchor_id(n)}>{_opp_b(n)}</span>'
            for n in sorted(names))
        return (f'<p class="dd-small" style="margin:4px 0">{label_html} '
                f'{bits}</p>\n')

    parts.append(_hoist(
        '<span class="dd-gain">Wins with any recommended build:</span>',
        wins_any))

    # -- Stealable: loses the matchup overall with every recommended build,
    #    but a specific build steals >=1 individual shield (the
    #    breakpoint-shield-steal thesis). e.g. Shadow Corviknight loses
    #    Ninetales on average, but the attack build steals the 1-0 and 2-1.
    #    These would otherwise hoist into "Loses with any build" -- pulling
    #    them out surfaces the steal story. The stealable <li> carries its
    #    own id="opp-<slug>" so tier-card coverage links still resolve
    #    (the opponent no longer appears in the loses_any hoist). --
    if stealable:
        parts.append('<div class="dd-steal-block">\n')
        parts.append(
            '<p class="dd-small" style="color:var(--text-muted);margin:8px 0 4px">'
            '<b style="color:var(--notable)">Stealable</b> - loses the matchup '
            'overall against every recommended build, but a build can still '
            'steal one or more individual shields (a breakpoint shield '
            'steal). Worth knowing when a specific shield count is close:</p>\n')
        parts.append('<ul class="dd-threshold-list" style="margin:4px 0">\n')
        for oi, name, steals in sorted(stealable, key=lambda r: r[1]):
            # Enabling stat cutoff: the lowest atk-side boundary recorded
            # for this opponent (the stat axis a steal leans on); fall back
            # to the lowest boundary on any axis. Pulled from
            # all_matchup_boundaries via by_opp.
            bnds = by_opp.get(name, [])
            atk_bnds = [b for b in bnds if b.get('stat') == 'atk']
            cut_str = ''
            if atk_bnds:
                b = min(atk_bnds, key=lambda b: b['threshold'])
                cut_str = f' (Atk &ge; {b["threshold"]:.2f})'
            elif bnds:
                b = min(bnds, key=lambda b: b['threshold'])
                _sl = 'Atk' if b.get('stat') == 'atk' else 'Def'
                cut_str = f' ({_sl} &ge; {b["threshold"]:.2f})'
            # One bullet, not the same sentence four times: when every
            # recommended spread steals the same shields the bullet says so
            # once, and a spread whose name is a noun phrase ("Most matchups
            # won") gets the article that makes it a sentence (2026-09-17
            # round 6 review).
            shield_sets = {tuple(shs) for _i, shs in steals}
            if len(steals) == len(spread_ivs) > 1 and len(shield_sets) == 1:
                steal_bits = (f'{_all_word(len(steals))} steal '
                              f'{", ".join(steals[0][1])}')
            else:
                steal_bits = '; '.join(
                    f'{_steal_subject(_style(i))} steals {", ".join(shs)}'
                    for i, shs in steals)
            parts.append(
                f'<li{opp_anchor_id(name)}>{_opp_b(name)} - '
                f'{steal_bits}{cut_str}</li>\n')
        parts.append('</ul>\n')
        parts.append('</div>\n')

    parts.append(_hoist(
        '<span class="dd-loss">Loses with any recommended build:</span>',
        loses_any))

    if not decision_rows:
        if not stealable:
            parts.append('<p class="dd-small" style="color:var(--text-muted)">No '
                         'build-sensitive matchups in this pool -- every '
                         'opponent is decided the same way by all '
                         'recommended spreads.</p>\n')
        parts.append('</details>\n')
        parts.append(_OPP_THREATS_JS)
        return ''.join(parts)

    # Most constrained first: opponents only ONE recommended build wins (you must
    # build that one) lead, then the flexible two-build ones; then by name.
    decision_rows.sort(key=lambda r: (sum(r[2]), r[1]))

    parts.append('<div class="dd-opp-rows">\n')
    for oi, name, outs in decision_rows:
        chips = []
        for i, siv in enumerate(spread_ivs):
            cls = 'dd-opp-chip-win' if outs[i] else 'dd-opp-chip-lose'
            mark = '&#10003;' if outs[i] else '&#10007;'
            chips.append(
                f'<span class="dd-opp-chip {cls}">{mark} '
                f'{_html.escape(_style(i))} '
                f'<span class="dd-small">{_ivstr(siv)}</span></span>')
        # "won by Build 1 or Build 2", not "build Build 1 or Build 2": the
        # spreads carry the card's own names now, and the builds among them
        # already have "Build" in the name (2026-09-17 round 5, item 1a).
        winners = ' or '.join(_html.escape(_style(i))
                              for i in range(len(spread_ivs)) if outs[i])
        # id="opp-<slug>" preserves the deep-link contract the article's Matchup
        # Delta table scrapes (generate_article.py:269).
        parts.append(f'<div class="dd-opp-row"{opp_anchor_id(name)}>\n')
        parts.append('<details class="dd-collapsible">\n')
        parts.append(
            '<summary style="cursor:pointer">'
            f'<span class="dd-opp-name">{_opp_b(name)}</span> '
            f'{"".join(chips)}'
            f'<span class="dd-opp-build">&rarr; won by {winners}</span>'
            '</summary>\n')
        parts.append('<div class="dd-opp-detail">\n')
        bnds = sorted(by_opp.get(name, []),
                      key=lambda b: (0 if b.get('stat', 'def') == 'def' else 1,
                                     b['threshold']))
        if bnds:
            parts.append('<ul class="dd-threshold-list" style="margin:6px 0">\n')
            for b in bnds:
                parts.append(_render_boundary_cutoff_line(b, has_bait_axis))
            parts.append('\n</ul>\n')
        if len(spread_ivs) > 1:
            parts.append(
                '<p class="dd-small" style="color:var(--text-muted);margin:6px 0 2px">'
                'Each recommended spread (columns) across the 9 shields:</p>\n')
            parts.append(_render_opp_spread_grid(
                spread_ivs, oi, scenarios, scores_flat, nS, nO, data_obj,
                win_threshold))
        parts.append('</div>\n')   # dd-opp-detail
        parts.append('</details>\n')
        parts.append('</div>\n')   # dd-opp-row
    parts.append('</div>\n')       # dd-opp-rows
    parts.append('</details>\n')
    parts.append(_OPP_THREATS_JS)
    return ''.join(parts)


# ---------------------------------------------------------------------------
# Results section renderer
# ---------------------------------------------------------------------------

def render_results_section(data_obj, moveset_label, opp_label,
                           effective_tiers, anchor_flip_records,
                           all_matchup_boundaries, score_arrays,
                           moveset_idx, flips, flip_map, avg_ranks,
                           avg_scores, slayer_iter_result,
                           opp_info_cache, focal_moves, focal_types,
                           ref_atk, ref_def, ref_iv, opp_iv_mode,
                           scores_flat, nS, nO, scenarios, opponents,
                           anchor_passing_sink, has_toml_tiers, ranked,
                           hp_list, nIvs, has_bait_axis=False,
                           builds_pinned=False):
    """Render the always-visible Deep Dive Results section.

    Returns an HTML string. Computation (anchor aggregation, tier
    derivation, matchup boundaries) is done by the caller; this function
    only assembles HTML from pre-computed data.

    ``builds_pinned`` is the best-buddy (L51) pass, whose builds are the
    league cap's.
    """
    parts = []

    parts.append('<div class="dd-section" id="dd-recommendations">\n')
    parts.append('<h2 class="dd-h2">IV Recommendations</h2>\n')
    parts.append(f'<p>Moveset: {analysis.pretty_moveset(moveset_label)}. '
                 f'Vs {opp_label} opponents.</p>\n')
    # Auto-generated IV Flavor Guide prose folds in here as the section
    # intro (B1). The caller's assembly loop swaps this marker for the
    # per-moveset narrative divs; the marker is consumed (left empty) when
    # no flavors were derived. Was previously planted just above the sim
    # zone by deep_dive.py; emitted here so the prose reads as the lead-in
    # to the whole IV Recommendations section.
    parts.append('<div class="dd-iv-rec-intro">'
                 '<!-- NARRATIVE_ZONE_PLACEHOLDER --></div>\n')

    # -- Partition by source for two-zone rendering --
    expert_tiers = [t for t in effective_tiers if t.get('source')]
    sim_tiers = [t for t in effective_tiers if not t.get('source')]
    expert_anchor_recs = [r for r in anchor_flip_records
                          if r['anchor'].source]
    sim_anchor_recs = [r for r in anchor_flip_records
                       if not r['anchor'].source]
    has_expert_content = bool(expert_tiers) or bool(expert_anchor_recs)

    # Collect unique source attributions for the expert zone header
    expert_sources = set()
    for t in expert_tiers:
        if t.get('source'):
            expert_sources.add(t['source'])
    for r in expert_anchor_recs:
        if r['anchor'].source:
            expert_sources.add(r['anchor'].source)

    # ================================================================
    # Expert Analysis zone
    # ================================================================
    if has_expert_content:
        source_label = ', '.join(sorted(expert_sources))
        parts.append('<div class="dd-expert-zone">\n')
        parts.append(f'<h3>Expert Analysis ({source_label})</h3>\n')
        parts.append(
            '<details class="dd-glossary" style="margin:0 0 12px 0;font-size:0.9rem">\n'
            '<summary style="cursor:pointer;color:var(--notable)">What am I looking at? (glossary)</summary>\n'
            '<ul style="margin:8px 0 4px 18px;line-height:1.55;color:var(--text)">\n'
            '<li><b>Tier</b> (a.k.a. <i>spread</i>) - a named stat-cutoff region, e.g. '
            '"GH Great = Def &ge; 143.03, HP &ge; 138." Any IV meeting all the cutoffs is in the tier.</li>\n'
            '<li><b>Anchor</b> - a yes/no rule applied to one IV, e.g. "clears the Medicham '
            'Dynamic Punch bulkpoint." Each anchor reduces to a single numeric threshold.</li>\n'
            '<li><b>Breakpoint</b> - an <i>attack</i> threshold at which one of your moves '
            'deals +1 more integer damage to a specific opponent.</li>\n'
            '<li><b>Bulkpoint</b> - a <i>defense</i> threshold at which one of an opponent\'s '
            'moves deals 1 less integer damage to you. The defensive mirror of a breakpoint.</li>\n'
            '<li><b>Matchup-flipping boundary</b> - a full-battle stat target: the smallest '
            'stat increase that turns a simulated loss into a win against a specific opponent and '
            'shield scenario (not just a damage-tier change).</li>\n'
            '<li><b>Best single-stat rule</b> (Matchup clusters section) - '
            f'{_html.escape(BEST_RULE_TIP)}</li>\n'
            '</ul>\n'
            '<p style="margin:6px 0 0 0;font-size:0.82rem;color:var(--text-muted)">'
            'Full definitions in <code>docs/concepts.md</code>.</p>\n'
            '</details>\n'
        )

        # Expert tier cards
        if expert_tiers:
            expert_tier_cards = render_threshold_tier_cards(
                data_obj, expert_anchor_recs, avg_ranks, flip_map,
                override_tiers=expert_tiers,
                score_arrays=score_arrays, moveset_idx=moveset_idx,
                flips_detail=flips,
                matchup_boundaries=all_matchup_boundaries,
                anchor_passing_sink=anchor_passing_sink,
                has_bait_axis=has_bait_axis,
            )
            if expert_tier_cards:
                parts.append(expert_tier_cards)

        # Expert anchor summaries with TOML descriptions
        # Group by parent anchor name to avoid duplicates from Level 3 expansion
        seen_parents = set()
        expert_summary_bullets = []
        for rec in expert_anchor_recs:
            a = rec['anchor']
            if a.parent in seen_parents:
                continue
            seen_parents.add(a.parent)
            stat_label = 'Atk' if a.target_stat == 'atk' else 'Def'
            desc = a.description or f'{a.opponent} {a.kind}'
            opp_c = _opp_color(a.opponent)
            expert_summary_bullets.append(
                f'<li><span class="dd-strong" style="color:{opp_c}">'
                f'{a.opponent}</span> '
                f'({stat_label}-side) - {desc}</li>'
            )
        if expert_summary_bullets:
            parts.append('<ul class="dd-expert-anchors">\n')
            parts.append('\n'.join(expert_summary_bullets))
            parts.append('\n</ul>\n')
            parts.append(
                '<p class="dd-small" style="color:var(--text-muted)">'
                'Per-opponent breakdown in '
                '<a href="#dd-opp-threats" style="color:var(--accent)" onclick="var el=document.getElementById(\'dd-opp-threats\');if(el)el.open=true;">'
                'Threats where your IV matters</a> below.</p>\n'
            )

        parts.append('</div>\n')  # end expert zone

    # ================================================================
    # Simulation Deep Dive zone
    # ================================================================
    parts.append('<div class="dd-sim-zone">\n')
    parts.append('<h3>Simulation-Derived IV Tiers</h3>\n')
    parts.append('<p class="dd-small" style="color:var(--text-muted);margin:0 0 8px">'
                 'Auto-derived from the sim (not expert-authored).</p>\n')

    # -- Sim-only Tier Cards (if any auto-derived tiers exist) --
    if sim_tiers:
        sim_tier_cards = render_threshold_tier_cards(
            data_obj, sim_anchor_recs, avg_ranks, flip_map,
            override_tiers=sim_tiers,
            score_arrays=score_arrays, moveset_idx=moveset_idx,
            flips_detail=flips,
            matchup_boundaries=all_matchup_boundaries,
            anchor_passing_sink=anchor_passing_sink,
            has_bait_axis=has_bait_axis,
        )
        if sim_tier_cards:
            parts.append(sim_tier_cards)

    # -- IV Recommendations (rendered first, injected into Notable IVs) --
    # The Top Picks cards are retired (round 8 item 2); the section's
    # Notable spreads block is the page's one list of single spreads.
    rec_html = ''

    # -- Notable IVs & Recommendations --
    from deep_dive import build_iv_categories
    slayer_categories_for_ivcat = None
    if slayer_iter_result:
        slayer_categories_for_ivcat = slayer_iter_result.get('categories')
    matchup_data_for_ivcat = {
        'scores_flat': scores_flat,
        'nS': nS, 'nO': nO,
        'scenarios': scenarios,
        'opponents': opponents,
        'opp_iv_mode': opp_iv_mode,
        'win_threshold': 500,
    }
    iv_categories_all = build_iv_categories(
        data_obj,
        slayer_categories=slayer_categories_for_ivcat,
        matchup_data=matchup_data_for_ivcat,
    )

    # -- Bait-differential matchup cards --
    # When both bait modes were swept, find (opponent, scenario) pairs
    # where the win set differs between bait-on and bait-off. Emit
    # categories for "only wins with bait" and "only wins without bait".
    if has_bait_axis and score_arrays is not None:
        # The no-bait twin of the analysis grid: same opp IVs, energy and
        # policy tier (dropping the tier compared a strat bait grid with the
        # PvPoke no-bait grid, so a tier difference read as a bait one).
        nobait_mode = compose_mode(parse_mode(opp_iv_mode)[0], 'nobait',
                                   parse_energy(opp_iv_mode),
                                   parse_policy(opp_iv_mode))
        nobait_key = f'{moveset_idx}_{nobait_mode}'
        nobait_scores = score_arrays.get(nobait_key, [])
        n_ivs = data_obj['nIvs']
        win_threshold = WIN_RATING
        opp_iv_base = parse_mode(opp_iv_mode)[0]
        opp_iv_label = ('PvPoke default' if opp_iv_base == 'pvpoke'
                        else 'rank 1')
        iv_a = data_obj.get('ivA', [])
        iv_d = data_obj.get('ivD', [])
        iv_s = data_obj.get('ivS', [])
        if nobait_scores and len(nobait_scores) >= n_ivs * nS * nO:
            for oi, opp_name in enumerate(opponents):
                if oi >= nO:
                    break
                for si, scen in enumerate(scenarios):
                    if si >= nS:
                        break
                    bait_wins = set()
                    nobait_wins = set()
                    for iv in range(n_ivs):
                        idx = iv * nS * nO + si * nO + oi
                        if scores_flat[idx] > win_threshold:
                            bait_wins.add(iv)
                        if nobait_scores[idx] > win_threshold:
                            nobait_wins.add(iv)
                    # "Only wins with bait" = bait_wins - nobait_wins
                    only_bait = sorted(bait_wins - nobait_wins)
                    # "Only wins without bait" = nobait_wins - bait_wins
                    only_nobait = sorted(nobait_wins - bait_wins)
                    scen_label = scenario_label(scen)
                    for members, bait_tag, bait_val in [
                        (only_bait, 'with bait', 'bait'),
                        (only_nobait, 'no bait', 'nobait'),
                    ]:
                        if not members or len(members) == n_ivs:
                            continue
                        meta = {}
                        for iv in members:
                            s_bait = scores_flat[iv * nS * nO + si * nO + oi]
                            s_nobait = nobait_scores[iv * nS * nO + si * nO + oi]
                            meta[iv] = {
                                'iv': ((iv_a[iv], iv_d[iv], iv_s[iv])
                                       if iv < len(iv_a) else None),
                                'score': s_bait if bait_val == 'bait' else s_nobait,
                            }
                        name = (f'Beats {opp_iv_label} {opp_name} '
                                f'in the {scen_label} {bait_tag} only')
                        iv_categories_all.append(IVCategory(
                            name=name,
                            kind='matchup',
                            members=members,
                            description=(
                                f'IVs that beat {opp_iv_label} {opp_name} '
                                f'in the {scen_label} only {bait_tag} '
                                f'(lose in the other bait mode).'
                            ),
                            matchup_conditions=[{
                                'opponent': opp_name,
                                'opponent_ivs': opp_iv_mode,
                                'scenario': (scen[0], scen[1]),
                                'bait': bait_val,
                                'outcome': 'win',
                            }],
                            member_meta=meta,
                        ))

    # -- Envelope-position metric (S4) --
    # Per-category position relative to the Anchor IVs band at matching
    # SP rank. Stashed on data_obj so the S6+ article generator can pull
    # it without re-running the aggregator. Keyed by moveset_idx because
    # the band + category membership differ per moveset.
    anchor_iv_indices = data_obj.get('anchorClearIvs') or []
    sp_ranks = data_obj.get('spRanks') or []
    envelope_positions = None
    if anchor_iv_indices and sp_ranks and avg_scores:
        envelope_positions = analysis.compute_envelope_positions(
            iv_categories_all, sp_ranks, avg_scores, anchor_iv_indices,
        )
        data_obj.setdefault('envelopePositions', {})[str(moveset_idx)] = (
            envelope_positions
        )

    notable_html = render_notable_ivs_section(
        iv_categories_all, data_obj, opp_iv_mode,
        recommendations_html=rec_html,
        envelope_positions=envelope_positions,
    )
    if notable_html:
        parts.append(notable_html)

    # -- Slayer Builds --
    slayer_html = render_mirror_slayer_html(
        slayer_iter_result=slayer_iter_result,
        data_obj=data_obj, moveset_idx=moveset_idx)
    if slayer_html:
        parts.append(slayer_html)

    # -- Threats where your IV matters (opponent-centric view) --
    # Replaces the flat "Stat Thresholds & Matchup Flips" boundary dump:
    # re-pivots all_matchup_boundaries by opponent and reads scores_flat
    # cells for the headline + per-spread grids. No new simulation. The
    # Key Matchup Thresholds overview and the (separate-dataset)
    # Anchor-Driven Matchup Flips are preserved alongside it.
    threshold_descs = generate_threshold_descriptions(flips, data_obj, avg_scores, ranked, opp_iv_mode,
                                                      has_bait_axis=has_bait_axis)

    # Key Matchup Thresholds - high-level overview (kept).
    if threshold_descs:
        parts.append('<h4 class="dd-h3" id="dd-stat-thresholds">'
                     'Key Matchup Thresholds</h4>\n')
        parts.append(f'<p>Matchups that flip vs {opp_label} opponents, '
                     f'ordered by how many top IVs benefit:</p>\n')
        parts.append('<ul class="dd-threshold-list">\n')
        parts.append('\n'.join(threshold_descs))
        parts.append('\n</ul>\n')

    # Opponent-centric view (subsumes the flat Matchup-Flipping Boundaries
    # dump: each boundary record is now reached per-opponent via its row).
    opp_threats_html = render_opponent_threats_section(
        all_matchup_boundaries, scores_flat, scenarios, opponents,
        nS, nO, data_obj, opp_label, has_bait_axis=has_bait_axis,
        builds_pinned=builds_pinned)
    if opp_threats_html:
        parts.append(opp_threats_html)

    # Anchor-Driven Matchup Flips - nested collapsible (a separate dataset:
    # damage-tier boundaries from named anchors, not all_matchup_boundaries).
    #
    # ORDERING IS LOAD-BEARING: opp_anchor_id() is first-mention-wins at
    # *compute* time, so these bullets must be built AFTER
    # render_opponent_threats_section() above. That way the threats section's
    # per-opponent decision rows / hoists / stealable lines claim
    # id="opp-<slug>" and a #opp-<slug> deep link lands on the opponent's
    # matchup detail instead of a damage-tier bullet in this collapsed list.
    # emit_opponent_ids stays True here so these bullets remain the FALLBACK
    # claimer on dives where the threats section renders nothing (see the
    # early return in render_opponent_threats_section) -- dropping the flag
    # would shrink the anchored-opponent set that generate_article.py scrapes.
    anchor_bullets = []
    if anchor_flip_records:
        anchor_bullets = render_anchor_flip_bullets(
            anchor_flip_records, anchor_passing_sink=anchor_passing_sink,
            has_bait_axis=has_bait_axis,
            emit_opponent_ids=True)

    if anchor_bullets:
        parts.append(
            f'<details class="dd-collapsible">'
            f'<summary class="dd-h3" style="cursor:pointer">'
            f'Anchor-Driven Matchup Flips '
            f'<span class="dd-small" style="font-weight:400;color:var(--text-muted)">'
            f'({len(anchor_bullets)} anchors)</span>'
            f'</summary>\n')
        parts.append(
            '<p>Damage-tier boundaries from named anchors - the def/atk '
            'at which a specific move\'s damage steps up or down by 1. '
            'These are necessary but not always sufficient to flip a '
            'matchup (see the per-opponent cutoffs above for the actual '
            f'stat targets). Vs {opp_label} opponents.</p>\n'
        )
        parts.append('<ul class="dd-threshold-list">\n')
        parts.append('\n'.join(anchor_bullets))
        parts.append('\n</ul>\n')
        parts.append('</details>\n')

    parts.append('</div>\n')  # end sim zone

    parts.append('</div>\n')

    return ''.join(parts)
