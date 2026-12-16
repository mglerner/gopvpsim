/* meta_report_common.js -- the view layer's shared base (namespace MRV).
 *
 * Pure string helpers and the detail renderers every view uses: escaping,
 * score / move / moveset formatting, the setting phrases, sprites, the
 * threshold tables, the meta table, the meta picker and the glossary.
 * Nothing here touches `document`. Loaded after meta_report_engine.js and
 * before the views (meta_report_landing.js, _pair.js, _mine.js), which add
 * to MRV. Node: require() returns MRV. See SPEC.md section 4.1.
 */
(function (MR) {
  'use strict';
  const MRV = {};
  const { WIN_SCORE, LEAGUES, displayFixed, displayPct, diveSlug, monKey } = MR;
  // ---- HTML rendering (pure strings) ------------------------------------

  function esc(s) {
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  MRV.esc = esc;

  function scoreHtml(v) {
    if (v === null || v === undefined) return '<span class="muted">n/a</span>';
    const cls = v > WIN_SCORE ? 'win' : v === WIN_SCORE ? 'tie' : 'loss';
    return `<span class="${cls}">${esc(v)}</span>`;
  }
  function settingLabel(mode) { return mode.split(':')[0] === 'pvpoke' ? 'PvPoke IVs' : 'rank 1 IVs'; }
  /** A move id's display name: the page's embedded map (gamemaster names,
   *  built by build_meta_report_page.move_names), else the tidied id
   *  ('WEATHER_BALL_FIRE' -> 'Weather Ball Fire', the same fallback as
   *  auto_gen_narrative.move_display). */
  function moveName(id, names) {
    const k = String(id).trim();
    if (names && Object.prototype.hasOwnProperty.call(names, k)) return names[k];
    return k.split('_').join(' ').split(/\s+/).filter(w => w)
      .map(w => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join(' ');
  }
  /** 'FAST / CH1, CH2' -> 'Fast / Ch1, Ch2' in display names. */
  function movesetName(label, names) {
    const s = String(label);
    const i = s.indexOf('/');
    if (i < 0) return moveName(s, names);
    return moveName(s.slice(0, i), names) + ' / ' +
      s.slice(i + 1).split(',').map(x => x.trim()).filter(x => x).map(x => moveName(x, names)).join(', ');
  }
  MRV.moveName = moveName;
  MRV.movesetName = movesetName;
  function oppMovesetLabel(ms, names) {
    return ms ? `${moveName(ms[0], names)} / ${ms[1].map(x => moveName(x, names)).join(', ')}` : '';
  }

  function renderMetaTable(model, ctx) {
    const rows = model.mons.map(m => {
      let status = '';
      if (m.error) status = `<span class="err">${esc(m.error)}</span>`;
      else if (m.loadError) status = `<span class="err">could not load: ${esc(m.loadError)}</span>`;
      else if (m.unknown) status = `<span class="err">unknown id "${esc(m.id)}": not in the export and not in any loaded opponent table</span>`;
      else if (!m.entry) status = `<span class="muted">${esc(m.note)}; shown as an opponent only</span>`;
      else if (m.duplicate) status = '<span class="muted">listed twice</span>';
      else status = 'focal and opponent';
      let asOpp = '';
      for (const f of model.files) {
        const o = f.core.header.opponents.find(x => x.name === m.name);
        if (o) { asOpp = oppMovesetLabel(o.moveset, ctx.moveNames); break; }
      }
      const species = m.entry ? m.entry.species : (m.name ? m.name.replace(/ \(Shadow\)$/, '') : (m.token || m.id || ''));
      const shadow = m.entry ? m.entry.shadow : (m.name ? / \(Shadow\)$/.test(m.name) : false);
      let link = '';
      if (m.name && ctx.existingDives) {
        const slug = diveSlug(species, model.league, shadow, ctx.slugExceptions, model.cup);
        if (ctx.existingDives.has(slug)) link = `<a href="../${esc(slug)}/index.html">dive page</a>`;
      }
      return `<tr><td>${esc(species)}</td><td>${shadow ? 'yes' : ''}</td>` +
        `<td>${m.entry ? esc(movesetName(m.entry.label, ctx.moveNames)) + (m.entry.moveset ? ` (m${m.entry.moveset})` : '') : ''}</td>` +
        `<td>${esc(asOpp)}</td><td>${link}</td><td>${status}</td></tr>`;
    }).join('');
    return '<div class="scroll"><table class="t"><thead><tr><th>Pokemon</th><th>Shadow</th><th>Moveset (as focal)</th>' +
      '<th>Moveset (as opponent)</th><th>Dive</th><th>Status</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }

  const HOW_TO_READ = '<h2 id="how-to-read">How to read this</h2><dl class="howto">' +
    '<dt>Spread</dt><dd>One Attack / Defense / HP IV triple (0-15 each) at its highest level under the league CP cap.</dd>' +
    '<dt>Stat product (SP)</dt><dd>Attack x Defense x HP of a spread. SP rank 1 is the spread with the highest stat product.</dd>' +
    '<dt>Top 200</dt><dd>The 200 spreads of a Pokemon with the highest stat product (ties by spread order). Shares and ' +
    'counts marked "top 200" use only these spreads.</dd>' +
    '<dt>PvPoke default (spread)</dt><dd>A Pokemon\'s spread at PvPoke\'s default IVs for this league.</dd>' +
    '<dt>Opponent-IV setting</dt><dd>Every matchup is simulated with the opponent at PvPoke\'s default IVs and at its ' +
    'SP rank 1 IVs. In damage steps the same two settings fix the side whose IVs do not vary. Every number that depends ' +
    'on the setting names it ("vs PvPoke-default ..." or "vs SP-rank-1-IV ...").</dd>' +
    '<dt>Focal Pokemon</dt><dd>The Pokemon whose spreads are varied: every spread of it is simulated against every ' +
    'opponent in its pool. Each Pokemon in the meta that has an export file is a focal; every Pokemon in the meta is an opponent.</dd>' +
    '<dt>Pre-shadow Attack</dt><dd>The Attack stat before the shadow Attack multiplier. Attack thresholds and ' +
    'charged attack priority use it. Effective Attack (shadow-boosted for a shadow Pokemon) is what damage steps use.</dd>' +
    '<dt>Charged attack priority (CAP)</dt><dd>Also called CMP. When both Pokemon throw a charged move on the same turn, the one with the higher ' +
    'pre-shadow Attack goes first; an exact tie is random. A shadow Pokemon and its regular form have the same pre-shadow ' +
    'Attack. For a Pokemon that changes form in battle the Attack of the form named is used; the page says so where ' +
    'that is not the form it starts the battle in.</dd>' +
    '<dt>Coin-flip partners</dt><dd>On the attack ladder: the other Pokemon whose top-200 pre-shadow Attack range overlaps ' +
    'this one\'s, so which of the two wins CAP depends on the IVs of both.</dd>' +
    '<dt>Damage step</dt><dd>A breakpoint (the effective Attack at which a move does one more damage per hit) or a bulkpoint ' +
    '(the Defense at which a move does one less damage per hit). Per-hit arithmetic from stats at the start of battle (no ' +
    'buffs or debuffs), not a simulated battle.</dd>' +
    '<dt>Fresh 1v1</dt><dd>A simulated single battle from full HP, zero energy and the stated shields. No 3v3, switching or ' +
    'energy carry-over is simulated.</dd>' +
    '<dt>Score</dt><dd>PvPoke battle rating, 0-1000: above 500 is a win, exactly 500 a tie, below 500 a loss.</dd>' +
    '<dt>Shield scenario</dt><dd>"1v2" means the Pokemon named first has 1 shield and the other 2.</dd>' +
    '<dt>Threshold</dt><dd>The single stat value that best separates the spreads that win a fresh 1v1 from those that do not ' +
    '(listed only when it sorts at least 97% of spreads correctly under both opponent-IV settings; see Robust). "&gt;=" means ' +
    'spreads at or above it win, "&lt;=" spreads at or below it. It may or may not coincide with a damage step.</dd>' +
    '<dt>Spreads that win</dt><dd>In the threshold tables: the share of all spreads that win the fresh 1v1. A range runs ' +
    'from the lowest to the highest share over the opponent-IV settings, shield scenarios and baiting the row covers.</dd>' +
    '<dt>Robust</dt><dd>A threshold is listed only when, under both opponent-IV settings, between 2% and 98% of spreads win ' +
    'and the same-direction rule classifies at least 97% of spreads correctly.</dd>' +
    '<dt>CAP tag</dt><dd>On an Attack threshold: the threshold equals "out-attack the opponent\'s pre-shadow Attack" under both ' +
    'opponent-IV settings ("CAP") or under one of them ("CAP, one setting").</dd>' +
    '<dt>IV-decided scenario</dt><dd>A Pokemon vs an opponent in one shield scenario where a robust threshold exists ' +
    '(see Robust): which spreads win is decided by one stat, under both opponent-IV settings.</dd>' +
    '<dt>SP rank 1 loses ("!")</dt><dd>In an IV-decided scenario, the SP rank 1 spread loses under both opponent-IV ' +
    'settings while other spreads win.</dd>' +
    '<dt>Bait or no bait</dt><dd>A row that holds whether or not the Pokemon uses PvPoke\'s shield-baiting logic, with every ' +
    'number shown identical.</dd>' +
    '<dt>Not simulated</dt><dd>The opponent is not in that Pokemon\'s opponent pool; this is not a loss.</dd>' +
    '<dt>Moveset suffix (:m1, :m2, ...)</dt><dd>In a Pokemon id, picks one of the export\'s other movesets for that ' +
    'Pokemon as a focal; no suffix is the export\'s primary moveset (m0).</dd>' +
    '<dt>Bake</dt><dd>The simulation run the files come from, identified by its engine and gamemaster stamps. ' +
    'Files from different bakes are never combined in one report.</dd>' +
    '</dl>';
  MRV.HOW_TO_READ = HOW_TO_READ;

  // ---- at a glance: renderers (pure strings) -----------------------------
  const CLASS_INFO = {
    win: ['+', 'decided by IVs; rank 1 wins'],
    loss: ['-', 'decided by IVs; rank 1 loses'],
    tie: ['=', 'decided by IVs; rank 1 ties'],
    depends: ['~', 'decided by IVs; rank 1 result depends on opponent IVs'],
    bait: ['b', 'decided by IVs; rank 1 result depends on baiting'],
    na: ['?', 'decided by IVs; rank 1 spread not in the export'],
    none: ['', 'not decided by IVs'],
    nosim: ['', 'not simulated (not in the opponent pool)'],
  };
  const OUTCOME_WORD = { win: 'wins', loss: 'loses', tie: 'ties' };
  const STAT_SHORT = { atk: 'pre-shadow Attack', def: 'Defense', hp: 'HP' };
  /** The "?" buttons' fixed definitions (data-gloss key -> [term, text]). */
  const GLOSSARY = {
    settings: ['Opponent-IV setting', 'Every matchup is simulated with the opponent at PvPoke\'s default IVs and at ' +
      'its SP rank 1 IVs. In damage steps the same two settings fix the side whose IVs do not vary. Numbers that depend ' +
      'on the setting name it.'],
    top200: ['Top 200', 'The 200 spreads of a Pokemon with the highest stat product (Attack x Defense x HP).'],
    cmp: ['Charged attack priority (CAP)', 'Also called CMP. When both Pokemon throw a charged move on the same turn, the one with the higher ' +
      'pre-shadow Attack goes first; an exact tie is random.'],
    step: ['Damage step', 'The effective Attack (breakpoint) or Defense (bulkpoint) at which a move does one more or one ' +
      'less damage per hit. Per-hit arithmetic from stats at the start of battle, not a simulated battle.'],
    decided: ['IV-decided', 'A fresh 1v1 (Pokemon, opponent, shields) where one stat threshold sorts at least 97% of the ' +
      'spreads into win / no win, under both opponent-IV settings.'],
    fresh: ['Fresh 1v1', 'Simulated from full HP and zero energy with these shields. After switches, chip damage or banked ' +
      'energy the game on screen is a different state.'],
    threshold: ['Threshold', 'The single stat value that best separates the spreads that win a fresh 1v1 from those that do ' +
      'not win (a tie is not a win). Listed only when it sorts at least 97% of the spreads correctly under both ' +
      'opponent-IV settings.'],
    refs: ['SP rank 1 / PvPoke default', 'SP rank 1: the spread with the highest stat product. PvPoke default: the spread at ' +
      'PvPoke\'s default IVs for this league.'],
    winshare: ['Spreads that win', 'The share of all spreads that win the fresh 1v1. A range runs from the lowest to the ' +
      'highest share over the opponent-IV settings, shield scenarios and baiting the row covers.'],
  };
  // The play switch (PLAN2 P5): wording shared with the dive pages
  // (deep_dive_rendering.PLAY_LABELS / PLAY_HELP; tests pin the labels).
  GLOSSARY.play = ['Strategy', 'PvPoke strategy: both sides use PvPoke\'s battle AI. PoGoDives strategy: both sides use ' +
    'PvPoke\'s battle AI plus the PoGoDives rules. Simulated results on this page follow the strategy shown; charged ' +
    'attack priority and damage steps do not depend on it.'];
  GLOSSARY['damage-step'] = GLOSSARY.step;
  MRV.GLOSSARY = GLOSSARY;
  /** The gloss popover for one key (fixed wording; the app places it). */
  function glossPopHtml(key) {
    const g = GLOSSARY[key];
    if (!g) return '';
    return `<div class="gpop" role="dialog" aria-labelledby="gpop-h"><p class="gpop-h" id="gpop-h">${esc(g[0])}</p>` +
      `<p>${esc(g[1])}</p><button type="button" class="gpop-x" data-action="gloss-close">Close</button></div>`;
  }
  MRV.glossPopHtml = glossPopHtml;
  function mini(cl, title) {
    return `<span class="mc c-${cl}"${title ? ` title="${esc(title)}"` : ''} aria-hidden="true">${esc(CLASS_INFO[cl][0])}</span>`;
  }
  function rank1Text(cls, o) {
    if (cls === 'depends') return `${OUTCOME_WORD[o[0]]} vs PvPoke-default opponent, ${OUTCOME_WORD[o[1]]} vs SP-rank-1-IV opponent`;
    return cls === 'na' ? 'not in the export' : OUTCOME_WORD[cls];
  }
  function pctRange(lo, hi) {
    const a = displayPct(lo[0], lo[1]), b = displayPct(hi[0], hi[1]);
    return a === b ? `${a}%` : `${a}-${b}%`;
  }
  function needsText(f) {
    const t = f.thresholds;
    const rule = `${STAT_SHORT[f.stat]} ${f.direction === 1 ? '&gt;=' : '&lt;='} ${esc(displayFixed(t[0]))}`;
    return t[0] === t[1] ? rule : `${rule} (${esc(displayFixed(t[1]))} vs SP-rank-1-IV opponent)`;
  }
  function cmpTag(cmp) {
    if (cmp === 'both') return `<span class="tag" title="${esc(GLOSSARY.cmp[1])}">CAP</span>`;
    if (cmp === 'one') return `<span class="tag" title="${esc(GLOSSARY.cmp[1] + ' Under one of the two opponent-IV settings.')}">CAP, one setting</span>`;
    return '';
  }

  /** A "?" button opening the gloss popover of GLOSSARY[key]. */
  function glossButton(key) {
    return `<button type="button" class="gq" data-action="gloss" data-gloss="${esc(key)}" aria-label="Explain: ${esc(GLOSSARY[key][0])}">?</button>`;
  }
  MRV.glossButton = glossButton;

  // the findings tables split by stat (single-stat thresholds only; there
  // is no two-stat "combination" analysis)
  const KINDS = [
    { key: 'attack', title: 'Attack thresholds', header: 'Attack threshold', stats: ['atk'] },
    { key: 'defhp', title: 'Defense / HP thresholds', header: 'Defense / HP threshold', stats: ['def', 'hp'] },
  ];

  /** One sub-section per kind with rows (row order kept), each its own
   *  table. pairOf(f) -> {pair: 'a' | 'a,b', cell} | null: the row's tap
   *  target (opens that pair and scenario), when given. */
  function renderFindingKinds(list, pairOf) {
    return KINDS.map(k => {
      const rows = list.filter(f => k.stats.indexOf(f.stat) >= 0);
      if (!rows.length) return '';
      return `<h4 id="findings-${k.key}">${esc(k.title)} (${rows.length})</h4>` + renderFindings(rows, k, pairOf);
    }).join('');
  }

  function renderFindings(list, kind, pairOf) {
    const rows = list.map(f => {
      const lo = (100 * f.win_lo[0] / f.win_lo[1]), hi = (100 * f.win_hi[0] / f.win_hi[1]);
      const bar = `<span class="sbar" aria-hidden="true"><span style="left:${lo.toFixed(2)}%;width:${(hi - lo).toFixed(2)}%"></span></span>`;
      const t = pairOf ? pairOf(f) : null;
      const who = t ? `<button type="button" class="rowlink" data-pair="${esc(t.pair)}"${t.cell ? ` data-cell="${esc(t.cell)}"` : ''}>` +
        `${esc(f.focal)}</button>` : esc(f.focal);
      return `<tr${f.highlight ? ' class="r1loss"' : ''}><td>${who}</td><td>${needsText(f)}</td>` +
        `<td>${esc(f.opponent)} ${esc(f.scenarios.join(' '))}</td><td class="num">${bar} ${esc(pctRange(f.win_lo, f.win_hi))}</td>` +
        `<td>${mini(f.rank1)} ${esc(rank1Text(f.rank1, f.rank1_outcomes))}</td><td>${cmpTag(f.cmp)}</td></tr>`;
    }).join('');
    return '<div class="scroll"><table class="t finds"><thead><tr><th>Pokemon</th>' +
      `<th>${esc(kind.header)} ${glossButton('threshold')} (vs PvPoke-default opponent)</th><th>Wins vs (shields)</th>` +
      `<th>Spreads that win ${glossButton('winshare')}</th><th>SP rank 1</th><th></th></tr></thead><tbody>` + rows +
      '</tbody></table></div>';
  }

  const PICKER_HELP = '<p class="muted small">Pick a named meta or enter a league and a list of Pokemon. Everything ' +
    'on the page is computed in your browser from the simulation files behind the dive pages. The address bar always ' +
    'holds the current view: copy it to share.</p>';

  /** The picker as HTML: a <details> whose summary is one line (the named
   *  meta's title or "Custom meta", the league, the Pokemon as chips, "edit")
   *  and whose body is the full editor. p: {state, metas (config list),
   *  known (index entries of the league), moveNames, names (chip name per
   *  state.mons entry, or null), open}. */
  function renderPickerHtml(p) {
    const st = p.state;
    const nm = st.meta ? p.metas.find(m => m.id === st.meta) : null;
    const opts = ['<option value="">(custom)</option>'].concat(p.metas.map(m =>
      `<option value="${esc(m.id)}"${st.meta === m.id ? ' selected' : ''}>${esc(m.title)}</option>`)).join('');
    const lg = LEAGUES.map(l => `<option value="${l}"${st.league === l ? ' selected' : ''}>${l}</option>`).join('');
    const dl = p.known.map(e => `<option value="${esc(e.key)}">${esc(e.species + (e.shadow ? ' (Shadow)' : '') + ' - ' +
      movesetName(e.label, p.moveNames))}</option>`).join('');
    const tok = m => (m.error ? m.token : monKey(m.id, m.moveset));
    const rows = st.mons.map((m, i) => `<div class="mon-row" data-i="${i}"><input class="mon-id" list="mon-ids" value="${esc(tok(m))}" aria-label="Pokemon id"> ` +
      `<button type="button" data-action="remove" data-i="${i}" aria-label="remove ${esc(tok(m)) || `row ${i + 1}`}">remove</button></div>`).join('');
    const chips = st.mons.map((m, i) => (m.error && m.token.trim() === '' ? '' :
      `<span class="chip">${esc((p.names && p.names[i]) || tok(m))}</span>`)).join(' ');
    return `<details class="picker"${p.open ? ' open' : ''}><summary><b>${esc(nm ? nm.title : 'Custom meta')}</b> ` +
      `<span class="muted">${esc(st.league || '')} league</span> <span class="chips">${chips}</span> <span class="pk-edit">edit</span></summary>` +
      PICKER_HELP + `<label>Named meta <select id="pick-meta">${opts}</select></label> ` +
      `<label>League <select id="pick-league">${lg}</select></label>` +
      (nm && nm.source ? `<p class="muted small" id="meta-source">Source: ${esc(nm.source)}</p>` : '') +
      `<datalist id="mon-ids">${dl}</datalist><div class="mons">${rows}</div>` +
      '<button type="button" data-action="add">add a Pokemon</button></details>';
  }
  MRV.renderPickerHtml = renderPickerHtml;
  MRV.scoreHtml = scoreHtml;
  MRV.settingLabel = settingLabel;
  MRV.oppMovesetLabel = oppMovesetLabel;
  MRV.renderMetaTable = renderMetaTable;
  MRV.CLASS_INFO = CLASS_INFO;
  MRV.OUTCOME_WORD = OUTCOME_WORD;
  MRV.STAT_SHORT = STAT_SHORT;
  MRV.mini = mini;
  MRV.rank1Text = rank1Text;
  MRV.pctRange = pctRange;
  MRV.needsText = needsText;
  MRV.cmpTag = cmpTag;
  MRV.KINDS = KINDS;
  MRV.renderFindingKinds = renderFindingKinds;
  MRV.renderFindings = renderFindings;

  // ---- redesign helpers (SPEC.md sections 2 and 2.13) --------------------

  /** The opponent-IV setting as a phrase: 'pvpoke' -> 'vs PvPoke-default
   *  {name}', 'rank1' -> 'vs SP-rank-1-IV {name}'. */
  function settingPhrase(s, name) {
    return `vs ${settingAdj(s)} ${name}`;
  }
  /** The setting's adjective: 'PvPoke-default' / 'SP-rank-1-IV'. */
  function settingAdj(s) {
    if (s === 'pvpoke') return 'PvPoke-default';
    if (s === 'rank1') return 'SP-rank-1-IV';
    throw new Error(`unknown opponent-IV setting "${s}"`);
  }
  MRV.settingPhrase = settingPhrase;
  MRV.settingAdj = settingAdj;

  /** Species-keyed sentence appended to the form-change caveat (SPEC 2.7). */
  const FORM_NOTES = { Cramorant: 'Gulp Missile damage is not in the damage steps.' };
  MRV.FORM_NOTES = FORM_NOTES;

  /** A species' gamemaster formChange trigger from the page config's
   *  damageData (null when unknown or none). */
  function formTrigger(cfg, species) {
    const d = cfg && cfg.damageData, sp = d && d.species && d.species[species];
    return sp ? sp.form_change_trigger || null : null;
  }
  MRV.formTrigger = formTrigger;
  /** The form-change caveat of one Pokemon (mon: a metaIndex record), plain
   *  text, '' when it does not change form. A 'battle_start' species (Minior
   *  (Core) starts as Meteor) is stored in a form it does not start in. */
  function formCaveat(mon, cfg) {
    if (!mon.form_change) return '';
    const note = FORM_NOTES[mon.species] ? ' ' + FORM_NOTES[mon.species] : '';
    if (formTrigger(cfg, mon.species) === 'battle_start') {
      return `${mon.name} starts the battle in another form: its CAP numbers use the stats of ${mon.name}, ` +
        'and damage per hit with it is not shown.' + note;
    }
    return `${mon.name} changes form in battle: its numbers use its starting form.` + note;
  }
  MRV.formCaveat = formCaveat;

  /** species -> 'sprites/{key}.png' (config `sprites`); the app sets it at
   *  start. Empty: every sprite uses the text fallback. */
  MRV.sprites = {};

  /** A Pokemon's sprite (mon: {species, shadow}) on a disc of px CSS pixels:
   *  the staged image when MRV.sprites has the species, else the first three
   *  letters of the species; a shadow gets the "S" badge and a screen-reader
   *  " (Shadow)". The accessible name never depends on the image (alt=""). */
  function spriteHtml(mon, px) {
    const src = Object.prototype.hasOwnProperty.call(MRV.sprites, mon.species) ? MRV.sprites[mon.species] : null;
    const inner = src
      ? `<img src="${esc(src)}" alt="" width="${px}" height="${px}" decoding="async" loading="lazy">`
      : `<span class="spr-fb" aria-hidden="true">${esc(mon.species.slice(0, 3))}</span>`;
    return `<span class="spr" data-fb="${esc(mon.species.slice(0, 3))}" style="width:${px}px;height:${px}px">${inner}` +
      (mon.shadow ? '<b class="shb" aria-hidden="true">S</b><span class="sr-only"> (Shadow)</span>' : '') + '</span>';
  }
  MRV.spriteHtml = spriteHtml;

  /** (ctx) -> the detail section under every state: the Attack and
   *  Defense / HP threshold tables (rows open their pair and scenario), the
   *  meta as entered, How to read this, the bake stamps. ctx.summary may be
   *  null (before the report, or when the files cannot be combined). */
  function renderDetail(ctx) {
    const { model, summary, cfg } = ctx;
    const out = ['<section id="detail" class="detail">'];
    if (summary) {
      const mons = ctx.index ? ctx.index.mons : [], byName = ctx.index ? ctx.index.byName : new Map();
      const ix = name => (byName.has(name) ? byName.get(name).i : null);
      const pairOf = f => {
        const fm = mons.find(m => m.fi === f.focal_index);
        const a = fm ? fm.i : ix(f.focal), b = ix(f.opponent);
        if (a === null) return null;
        return b === null ? { pair: String(a), cell: null } : { pair: `${a},${b}`, cell: f.scenarios[0] };
      };
      const fs = summary.findings, nHi = fs.filter(f => f.highlight).length;
      out.push(`<h2 id="findings">IV thresholds (${fs.length} ${fs.length === 1 ? 'row' : 'rows'})</h2>`);
      out.push(fs.length ? `<p class="small hl-key"><span class="hl-swatch" aria-hidden="true"></span> ${nHi} highlighted ` +
        `${nHi === 1 ? 'row' : 'rows'}: the SP rank 1 spread loses under both opponent-IV settings and another spread wins ` +
        '("!" on the board). Tap a row for its pair.</p>' + renderFindingKinds(fs, pairOf)
        : '<p class="muted">No robust single-stat threshold in this meta.</p>');
    }
    const problems = model.mons.filter(m => m.error || m.loadError || m.unknown).length;
    const withFile = model.mons.filter(m => m.entry).length;
    const mctx = { existingDives: cfg.existingDives ? new Set(cfg.existingDives) : null,
      slugExceptions: cfg.slugExceptions || {}, moveNames: cfg.moveNames || {} };
    out.push(`<details id="detail-meta"${problems || !summary ? ' open' : ''}><summary>The meta as entered: ` +
      `${model.mons.length} Pokemon, ${withFile} with an export file${problems ? `, ${problems} with a problem` : ''}</summary>` +
      renderMetaTable(model, mctx) + '</details>');
    out.push(HOW_TO_READ);
    if (model.report) {
      const st = model.report.stamps;
      out.push(`<p class="muted small">League: ${esc(model.report.league)}${model.cup ? ` (${esc(model.cup)} cup)` : ''}. Bake: engine ${esc(st.engine_hash)}, ` +
        `gamemaster ${esc(st.gamemaster_hash)}.</p>`);
    }
    out.push('</section>');
    return out.join('');
  }
  MRV.renderDetail = renderDetail;

  // --- WP2 ---
  /** A mon's typeahead keys: the lower-cased words of its display name with
   *  the parentheses removed ('Quagsire (Shadow)' -> 'quagsire', 'shadow'),
   *  plus its id (mon.key). */
  function nameKeys(mon) {
    const words = mon.name.toLowerCase().replace(/[()]/g, ' ').split(/\s+/).filter(w => w);
    if (mon.key) words.push(String(mon.key).toLowerCase());
    return words.filter((w, k) => words.indexOf(w) === k);
  }
  MRV.nameKeys = nameKeys;

  /** Resolve typed text to a pair: tokens split on ',', '/', 'vs' and
   *  whitespace; a token matches a mon when one of its keys starts with it.
   *  A token that matches only the word "shadow" (no other key of any mon)
   *  makes the previous token prefer a shadow form. Each token takes the
   *  first match in list order not already taken (else the first match: a
   *  mirror). -> {a, b (index or null), unresolved: [token], options: up to
   *  6 matches when exactly one token was typed}. */
  function resolveTypeahead(text, index) {
    const mons = index.mons;
    const keys = mons.map(nameKeys);
    const toks = String(text).toLowerCase().replace(/[()]/g, ' ').split(/(?:\s+vs\s+|[\s,/]+)/).filter(t => t && t !== 'vs');
    const matches = t => mons.filter((m, k) => keys[k].some(w => w.startsWith(t))).map(m => m.i);
    const onlyShadow = t => 'shadow'.startsWith(t) && !keys.some(ks => ks.some(w => w !== 'shadow' && w.startsWith(t)));
    const groups = [];
    for (const t of toks) {
      if (groups.length && onlyShadow(t)) groups[groups.length - 1].shadow = true;
      else groups.push({ t, shadow: false });
    }
    const used = [], unresolved = [];
    for (const g of groups) {
      let c = matches(g.t);
      if (!c.length) { unresolved.push(g.t); continue; }
      if (g.shadow && c.some(i => mons[i].shadow)) c = c.filter(i => mons[i].shadow);
      const free = c.find(i => used.indexOf(i) < 0);
      used.push(free !== undefined ? free : c[0]);
    }
    const options = groups.length === 1 && !unresolved.length ? matches(groups[0].t).slice(0, 6) : [];
    return { a: used.length > 0 ? used[0] : null, b: used.length > 1 ? used[1] : null, unresolved, options };
  }
  MRV.resolveTypeahead = resolveTypeahead;
  // --- end WP2 ---

  // --- WP3 ---
  // --- end WP3 ---

  // --- WP4 ---
  // --- end WP4 ---

  if (typeof module !== 'undefined' && module.exports) module.exports = MRV;
  if (typeof window !== 'undefined') window.MetaReportView = MRV;
})(typeof module !== 'undefined' ? require('./meta_report_engine.js') : window.MetaReport);
