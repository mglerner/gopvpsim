// ---- PvPoke sandbox links (PLAN2 4.2 / X3) ----
//
// Appended to the engine (inside its closure) by deep_dive.py ONLY on a page
// that carries DATA.sandbox, so every other page is byte-identical to a page
// rendered before this file existed. It wraps the engine's plain-link builder
// (window.cmpBattleUrl) with the four-way rule of PLAN2 4.2, per compare-panel
// cell (opponent oi, scenario si, build {a,d,s,iv}):
//
//   1. PvPoke play shown                  -> the plain link.
//   2. strat shown, cell equal in both tiers -> the plain link. Equal score and
//      energy is not proof of the same battle (CRITIQUE2 F10): the link replays
//      PvPoke's line, which reaches our result.
//   3. strat shown, a verified script     -> the sandbox link, built from the
//      plain link's pieces plus the baked script (DATA.sandbox.acts) and, on
//      an energy-lead key, the '9999-9999/<e>-0' hp/energy pair X2 verified
//      (DATA.sandbox.e0). Equals pvpoke_sandbox.sandbox_url for the cell
//      (tests/test_sandbox_links_page.py).
//   4. strat shown, the cell differs, no script (a spread the bake did not
//      name, or a refusal code in DATA.sandbox.none) -> the plain link,
//      labeled as PvPoke's line.
//
// A cell differs when the bake recorded it (acts / none) or the strat grid
// and its PvPoke twin differ in score or leftover energy (tier_diff's rule).
// The focal's fixed '-4-4-1-1' bait digits on a ':nobait' plain link are the
// engine builder's, unchanged here (PLAN2 X3 note; owner's call).
var SANDBOX_LINK_TITLE = 'Our line, replayed on PvPoke';
var SANDBOX_DIFFERS_TITLE = "PvPoke's line (ours differs here)";
var SANDBOX_HP_FULL = 9999;   // PvPoke clamps a start HP to max HP

var cmpPlainBattleUrl = window.cmpBattleUrl;

function sandboxCellDiffers(sk, pk, iv, cell) {
  var nC = DATA.nScenarios * DATA.nOpponents, at = iv * nC + cell;
  var S = SCORES[sk], P = SCORES[pk];
  if (!S || !P) return false;
  if (S[at] !== P[at]) return true;
  if (typeof ENERGY === 'undefined') return false;
  var SE = ENERGY[sk], PE = ENERGY[pk];
  return !!(SE && PE && SE[at] !== PE[at]);
}

// {url, title} for one compare-panel cell, or null (no link at all).
function sandboxCellLink(oi, si, build) {
  var url = cmpPlainBattleUrl(oi, si, build);
  if (!url) return null;
  var mode = state.oppIvMode;
  if (parseModePolicy(mode) !== 'pogodives') return { url: url, title: null };
  var mi = state.movesetIdx, l51 = atL51View(), sb = DATA.sandbox;
  var sk = getScoreKeyAt(mi, mode, l51);
  var pk = getScoreKeyAt(mi, composeMode(parseModeBase(mode), parseModeBait(mode),
                                         parseModeEnergy(mode), 'pvpoke'), l51);
  var cell = si * DATA.nOpponents + oi;
  function at(tree) { return ((tree[sk] || {})[build.iv] || {})[cell]; }
  var act = at(sb.acts || {}), code = at(sb.none || {});
  if (act) {
    var lead = parseModeEnergy(mode) ? (sb.e0 || {})[sk] : 0;
    if (lead != null) {
      var head = 'https://pvpoke.com/battle/';
      return { url: head + 'sandbox/' + url.substring(head.length)
                 + (lead ? SANDBOX_HP_FULL + '-' + SANDBOX_HP_FULL + '/' + lead + '-0/' : '')
                 + act + '/',
               title: SANDBOX_LINK_TITLE };
    }
  }
  if (act || code || sandboxCellDiffers(sk, pk, build.iv, cell)) {
    return { url: url, title: SANDBOX_DIFFERS_TITLE };
  }
  return { url: url, title: null };
}

window.cmpBattleUrl = function(oi, si, build) {
  var l = sandboxCellLink(oi, si, build);
  return l ? l.url : null;
};

// cmp_panels.js's cell wrapper, with the label as the link's tooltip. Same
// markup as cmpCellLink otherwise; replaced here (not edited there) so pages
// without DATA.sandbox and the ML guides keep their bytes. A bare assignment:
// it rebinds the global that cmp_panels.js's cmpCellHtml calls by name.
cmpCellLink = function(oi, si, build, inner, quad) {
  var l;
  try { l = sandboxCellLink(oi, si, build); } catch (e) { l = null; }
  if (!l) return inner;
  return '<a class="cmp-cell-a" href="' + l.url + '"'
    + (l.title ? ' title="' + cmpEsc(l.title) + '"' : '')
    + ' target="_blank" rel="noopener">' + inner + '</a>';
};
