/* meta_report_landing.js -- the landing views: masthead, headline tiles,
 * attack ladder, matchup matrix (the only pair picker), selection bar with
 * typeahead, storylines. Pure string renderers added to MRV; nothing here
 * touches `document`. Every visible string is fixed UI wording or templated
 * from the model's numbers.
 *
 * ctx = {model, index, facts, summary | null, view, cfg} (+ optional
 * ctx.query, the parseQuery state, for the meta title). Pokemon are indexed
 * by i (model.cmp.pokemon = index.mons); view.pair holds two i or null.
 */
(function (MR, MRV) {
  'use strict';
  const { esc, settingPhrase, settingAdj, spriteHtml } = MRV;
  const { displayFixed, displayPct } = MR;

  const plural = (k, word) => `${k} ${word}${k === 1 ? '' : 's'}`;
  const settingOf = ctx => (ctx.view && ctx.view.setting) || 'pvpoke';
  const pairOf = ctx => (ctx.view && ctx.view.pair) || [null, null];
  const isNum = x => typeof x === 'number';
  /** byName / byKey may map to a mon or to its index. */
  function monIx(map, key) {
    const m = map.get(key);
    return m === undefined ? null : (isNum(m) ? m : m.i);
  }
  function gloss(key, term) {
    return `<button type="button" class="gq" data-action="gloss" data-gloss="${esc(key)}" aria-label="Explain: ${esc(term)}">?</button>`;
  }

  // ---- masthead (2.1) ---------------------------------------------------
  const LEAGUE_NAME = { great: 'Great', ultra: 'Ultra', master: 'Master' };

  function settingSwitch(s) {
    const b = (v, t) => `<button type="button" data-setting="${v}" aria-pressed="${s === v}">${t}</button>`;
    return `<div class="mh-seg" role="group" aria-label="Opponent-IV setting"><span class="mh-seg-l">Opponents at:</span>` +
      b('pvpoke', 'PvPoke default') + b('rank1', 'SP rank 1') + '</div>' + gloss('settings', 'opponent-IV setting');
  }

  // The dive pages' play labels (deep_dive_rendering.PLAY_LABELS).
  const PLAY_LABELS = { pogodives: 'PoGoDives strategy', pvpoke: 'PvPoke strategy' };
  MRV.PLAY_LABELS = PLAY_LABELS;
  /** The play switch (PLAN2 P5): only when every file of the meta carries
   *  both plays; a sentence instead when they give identical results. */
  function playSwitch(model) {
    const pi = model.playInfo;
    if (!pi || pi.plays.length < 2) return '';
    if (pi.same) return '<span class="mh-seg-l">Strategy: PoGoDives and PvPoke strategies give identical results in this meta</span>';
    const b = v => `<button type="button" data-play="${v}" aria-pressed="${model.play === v}">${esc(PLAY_LABELS[v])}</button>`;
    return `<div class="mh-seg" role="group" aria-label="Strategy"><span class="mh-seg-l">Strategy:</span>` +
      b('pogodives') + b('pvpoke') + '</div>' + gloss('play', 'Strategy');
  }
  MRV.playSwitch = playSwitch;

  /** (ctx) -> the masthead: breadcrumb, title, league line with the
   *  "Change meta" button (it shows the app's meta picker, #meta-app,
   *  ctx.pickerOpen), the setting switch and the mode / copy-link
   *  buttons (a "More" disclosure on phones). */
  function renderMasthead(ctx) {
    const { model, view, cfg } = ctx;
    const q = ctx.query || {};
    const named = q.meta ? (cfg.metas || []).find(m => m.id === q.meta) : null;
    const n = model.cmp ? model.cmp.pokemon.length : ctx.index.mons.length;
    const mine = view.mode === 'mine';
    const tools = `<button type="button" class="mh-btn" data-action="mode" data-mode="${mine ? 'board' : 'mine'}">${mine ? 'Board' : 'My Pokemon'}</button>` +
      '<button type="button" class="mh-btn" data-action="copy-link">Copy link</button>';
    return '<header class="mh compact">' +
      '<p class="mh-crumb"><a href="../index.html">pogodives</a> / meta explorer</p>' +
      `<h1 class="mh-title">${esc(named ? named.title : 'Custom meta')}</h1>` +
      `<div class="mh-meta"><span>${esc(LEAGUE_NAME[model.league] || model.league)} League${model.cup ? `, ${esc((cfg.cupNames || {})[model.cup] || model.cup)}` : ''} . ${n} Pokemon</span>` +
      `<button type="button" class="mh-change" data-action="change-meta" aria-controls="meta-app" aria-expanded="${!!ctx.pickerOpen}">` +
      'Change meta</button></div>' +
      `<div class="mh-ctl">${settingSwitch(settingOf(ctx))}${playSwitch(model)}<span class="mh-tools">${tools}</span>` +
      `<details class="mh-more"><summary>More</summary><div class="mh-more-b">${tools}</div></details></div>` +
      '</header>';
  }

  // ---- matrix glyphs (shared by the tiles and the matrix) ---------------
  /** Inner SVG marks of one matrix cell (viewBox 0 0 34 34): corner
   *  triangle = CAP race, dots = fast-move steps (filled: in the row
   *  Pokemon's top 200; rings, after them: in the column's, m.fastCol; 3 in
   *  all, then "+"), numeral = IV-decided scenarios, "!" + inset bar = SP
   *  rank 1 loses. */
  function cellMarks(m) {
    let s = '';
    if (m.cmp) s += '<path class="g-cmp" d="M2 2h12L2 14z"/>';
    const k = Math.min(m.fast || 0, 3), kc = Math.min(m.fastCol || 0, 3 - k);
    for (let j = 0; j < k; j++) s += `<circle class="g-dot" cx="${29.5 - 8 * j}" cy="29.5" r="3.5"/>`;
    for (let j = k; j < k + kc; j++) s += `<circle class="g-ring" cx="${29.5 - 8 * j}" cy="29.5" r="2.8"/>`;
    if ((m.fast || 0) + (m.fastCol || 0) > 3) s += '<text class="g-plus" x="4.5" y="33">+</text>';
    if (m.decided) s += `<text class="g-num" x="17" y="22.5" text-anchor="middle">${m.decided}</text>`;
    if (m.loss) s += '<rect class="g-bar" x="0" y="0" width="3" height="34"/><text class="g-bang" x="29" y="13" text-anchor="middle">!</text>';
    return s;
  }
  function glyph(m, px) {
    return `<svg class="mxg" width="${px}" height="${px}" viewBox="0 0 34 34" aria-hidden="true">` +
      `<rect class="g-bg" width="34" height="34" rx="5"/>${cellMarks(m)}</svg>`;
  }

  // ---- headline tiles (2.2) ---------------------------------------------
  /** (ctx) -> the four headline tiles; one line of text in the pair and
   *  My Pokemon states. Tiles 1 and 4 wait for the report ("...",
   *  aria-busy); tile 3 follows the setting switch. */
  function renderTiles(ctx) {
    const s = settingOf(ctx);
    const H = MR.headlineCounts(ctx.facts, ctx.summary);
    const n = ctx.facts.n;
    const busy = H.pairs_any === null || H.pairs_any === undefined;
    const r1busy = H.r1_loses === null || H.r1_loses === undefined;
    const fast = H.fast_entries[s];
    // no damage steps (model.damageError): tile 3 is unknown and tile 1 counts without them, flagged
    const noDmg = fast === null || fast === undefined;
    if (ctx.view.mode === 'mine') {
      return `<p class="htiles-line num"${busy || r1busy ? ' aria-busy="true"' : ''}>` +
        `${busy ? '...' : `${H.pairs_any} / ${H.pairs}`} pairings${noDmg ? ' (without damage steps)' : ''} . ` +
        `${H.cmp_nonmirror} / ${H.nonmirror} CAP races . ` +
        `${noDmg ? 'damage steps unavailable' : `${fast} fast-move steps`} . ` +
        `SP rank 1 loses ${r1busy ? '...' : `${H.r1_loses} / ${H.decided}`}</p>`;
    }
    const tile = (g, big, label, gk, gt, layer, extra) =>
      `<div class="htile${extra || ''}" role="listitem"${big === null ? ' aria-busy="true"' : ''}>` +
      `<div class="htile-top">${g}<span class="htile-big num">${big === null ? '...' : big}</span></div>` +
      `<div class="htile-lab">${label} ${gloss(gk, gt)}</div><div class="htile-layer">${layer}</div></div>`;
    // on phones only tile 3's layer line stays (it names the setting): .htile-keep
    return '<div class="htiles" role="list">' +
      tile(glyph({ cmp: true, fast: 1, decided: 'n' }, 26), busy ? null : `${H.pairs_any}<small> / ${H.pairs}</small>`,
        'pairings where IVs change something', 'top200', 'top 200',
        `${H.nonmirror} ${H.nonmirror === 1 ? 'pairing' : 'pairings'} + ${n} ${n === 1 ? 'mirror' : 'mirrors'}. Counted: CAP order or a fast-move damage step within the top 200, ` +
        'either opponent-IV setting; or a fresh-1v1 result one stat decides (all spreads)' +
        (noDmg ? '. Damage steps unavailable: counted without them' : '')) +
      tile(glyph({ cmp: true }, 26), `${H.cmp_nonmirror}<small> / ${H.nonmirror}</small>`,
        'pairings where who wins CAP depends on IVs', 'cmp', 'CAP',
        'top 200 by SP on both sides; mirrors excluded') +
      tile(glyph({ fast: 2 }, 26), noDmg ? 'n/a' : `${fast}`, 'fast-move damage steps inside a top 200', 'step', 'damage step',
        noDmg ? 'damage steps unavailable' : `per attacker, defender and move; ${settingAdj(s)} fixed side; mirrors excluded`, ' htile-keep') +
      tile(glyph({ decided: 'n', loss: true }, 26), r1busy ? null : `<span class="htile-bang">!</span>${H.r1_loses}<small> / ${H.decided}</small>`,
        'IV-decided fresh 1v1s where SP rank 1 loses', 'decided', 'IV-decided',
        r1busy ? '' : `of ${H.simulated} simulated Pokemon x opponent x shield 1v1s, ${H.decided} are decided by one stat; ` +
          'SP rank 1 loses under both settings', ' htile-loss') +
      '</div>';
  }

  // ---- attack ladder (2.3, 3.5) -----------------------------------------
  function focalName(h) { return h.species + (h.shadow ? ' (Shadow)' : ''); }

  /** (model) -> {lo, hi, bin, rows}: per Pokemon i (rows in i order; `order`
   *  = position on the ladder, by top-200 median pre-shadow Attack,
   *  descending, ties in list order) the spread counts per bin of one global
   *  axis, all spreads and top 200 (lowest sp_rank, ties by row, as
   *  cmpPairs), the median, the cmp.pokemon range / references, and the
   *  coin-flip partners (top-200 class "depends"). */
  function ladderRows(model) {
    const cmp = model.cmp, n = cmp.pokemon.length;
    const cores = [], seen = new Set();
    for (const f of model.files) {
      const name = focalName(f.core.header);
      if (!seen.has(name)) { seen.add(name); cores.push(f.core); }
    }
    if (cores.length !== n || cores.some((c, i) => focalName(c.header) !== cmp.pokemon[i].name)) {
      throw new Error('ladderRows: model.files and model.cmp.pokemon disagree');
    }
    let mn = Infinity, mx = -Infinity;
    for (const f of model.files) for (const v of f.core.spreads.raw_atk) { if (v < mn) mn = v; if (v > mx) mx = v; }
    const lo = Math.floor(mn) - 1, hi = Math.ceil(mx) + 1;
    const bin = hi - lo > 80 ? 1.0 : 0.5, nb = Math.ceil((hi - lo) / bin);
    const binOf = v => Math.min(nb - 1, Math.floor((v - lo) / bin));
    const rows = cores.map((c, i) => {
      const x = c.spreads.raw_atk, rank = c.spreads.sp_rank;
      const ord = Array.from(x, (_, k) => k).sort((p, q) => (rank[p] - rank[q]) || (p - q));
      const top = ord.slice(0, cmp.top_n).map(k => x[k]);
      const bins_all = new Array(nb).fill(0), bins_top = new Array(nb).fill(0);
      for (const v of x) bins_all[binOf(v)]++;
      for (const v of top) bins_top[binOf(v)]++;
      const sorted = Float64Array.from(top).sort();
      const P = cmp.pokemon[i];
      const partners = [];
      for (let j = 0; j < n; j++) if (j !== i && cmp.pairs[i * n + j].top.class === 'depends') partners.push(j);
      return { i, order: null, bins_all, bins_top, median_top: sorted[Math.floor(top.length / 2)],
        top_min: P.top_min, top_max: P.top_max, sp_rank_1: P.sp_rank_1, pvpoke_default: P.pvpoke_default, partners };
    });
    rows.slice().sort((a, b) => (b.median_top - a.median_top) || (a.i - b.i)).forEach((r, k) => { r.order = k; });
    return { lo, hi, bin, rows };
  }

  const TRI_W = 10;    // a threshold triangle's width in px (its tip is 9 px from its base)
  /** The ladder's attack-threshold marks for row i: summary findings with
   *  stat 'atk' of i's focal file, at the setting's threshold, merged when
   *  same direction and closer than a triangle's width (so none overlap). */
  function ladderMarks(ctx, i, X, si) {
    if (!ctx.summary) return [];
    const mon = ctx.index.mons[i], s = settingOf(ctx);
    const fs = ctx.summary.findings.filter(f => f.stat === 'atk' && f.focal_index === mon.fi);
    const marks = [];
    for (const f of fs) {
      const x = X(f.thresholds[si]);
      const m = marks.find(q => q.dir === f.direction && Math.abs(q.x - x) <= TRI_W);
      if (m) m.list.push(f); else marks.push({ x, dir: f.direction, list: [f] });
    }
    return marks.map(m => {
      const f0 = m.list[0];
      const titles = m.list.map(f => `${f.focal} wins a fresh 1v1 vs ${f.opponent} (${f.scenarios.join(' ')}) at pre-shadow Attack ` +
        `${f.direction === 1 ? '>=' : '<='} ${displayFixed(f.thresholds[si])} ${settingPhrase(s, f.opponent)}` +
        `${f.cmp && f.cmp !== 'none' ? ' (CAP)' : ''}${f.highlight ? '; ! SP rank 1 loses it' : ''}`);
      const j = monIx(ctx.index.byName, f0.opponent);
      return { x: m.x, dir: m.dir, n: m.list.length, cmp: m.list.some(f => f.cmp && f.cmp !== 'none'),
        loss: m.list.some(f => f.highlight), title: titles.join('\n'),
        pair: j === null ? null : `${i},${j}`, cell: f0.scenarios[0] };
    });
  }

  /** Pokemon stored in a form they do not start the battle in (formChange
   *  trigger 'battle_start', e.g. Minior (Core)): their CAP numbers are not
   *  the start of a battle; '' when there is none. */
  function startFormNote(ctx, tag) {
    const names = ctx.index.mons.filter(m => m.form_change && MRV.formTrigger(ctx.cfg, m.species) === 'battle_start')
      .map(m => m.name);
    if (!names.length) return '';
    return `<${tag} class="start-form">${esc(names.join(', '))}: ${names.length === 1 ? 'starts' : 'start'} the battle in ` +
      `another form; ${names.length === 1 ? 'its' : 'their'} CAP numbers use the stats of the form named.</${tag}>`;
  }

  function svgSprite(mon, x, y, px) {
    const src = Object.prototype.hasOwnProperty.call(MRV.sprites, mon.species) ? MRV.sprites[mon.species] : null;
    let s = `<circle class="lad-disc" cx="${x + px / 2}" cy="${y + px / 2}" r="${px / 2}"/>`;
    s += src ? `<image href="${esc(src)}" x="${x}" y="${y}" width="${px}" height="${px}"/>`
      : `<text class="lad-fb" x="${x + px / 2}" y="${y + px / 2 + 3}" text-anchor="middle">${esc(mon.species.slice(0, 3))}</text>`;
    if (mon.shadow) s += `<rect class="lad-shb" x="${x + px - 9}" y="${y - 1}" width="11" height="11" rx="2"/>` +
      `<text class="lad-shbt" x="${x + px - 3.5}" y="${y + 8}" text-anchor="middle">S</text>`;
    return s;
  }

  /** (ctx, width: container px) -> the attack ladder: heading, legend and
   *  one SVG (rows sorted by top-200 median pre-shadow Attack). Phone layout
   *  below 600 px. With A chosen (view.pair[0]) its band and reference lines
   *  run across all rows and the right column says "A first in". */
  function renderLadder(ctx, width) {
    const { model, index } = ctx;
    const LR = ladderRows(model), n = LR.rows.length, cmp = model.cmp, s = settingOf(ctx), si = s === 'pvpoke' ? 0 : 1;
    const W = Math.max(320, Math.round(width || 1200)), phone = W < 600;
    const L = phone ? 44 : 150, R = phone ? 40 : 130, rowH = phone ? 34 : 32, top = 26, axisH = 22;
    const x0 = L + 8, x1 = W - R - 8, H = top + n * rowH + axisH;
    const X = v => +(x0 + (v - LR.lo) / (LR.hi - LR.lo) * (x1 - x0)).toFixed(2);
    const a = pairOf(ctx)[0];
    const focus = isNum(a) ? a : null;
    const tickStep = phone ? 10 : 5;
    const short = i => index.mons[i].short;
    let g = `<svg class="lad-svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="group" aria-label="Pre-shadow Attack of every spread, one row per Pokemon">`;
    g += '<g class="lad-grid">';
    for (let v = Math.ceil(LR.lo / tickStep) * tickStep; v <= LR.hi; v += tickStep) {
      g += `<line x1="${X(v)}" x2="${X(v)}" y1="${top - 4}" y2="${top + n * rowH}"/>` +
        `<text class="lad-tick" x="${X(v)}" y="${top + n * rowH + 15}" text-anchor="middle">${v}</text>`;
    }
    g += `</g><text class="lad-ax" x="${x0}" y="${top - 10}">pre-shadow Attack -&gt;</text>`;
    const head = focus === null ? (phone ? 'CAP coin flips' : 'coin-flip CAP partners (top 200)')
      : `${short(focus)} wins CAP in`;
    g += `<text class="lad-rh" x="${W - 4}" y="${top - 10}" text-anchor="end">${esc(head)}</text>`;
    if (focus !== null) {
      const P = cmp.pokemon[focus];
      g += `<rect class="lad-band" x="${X(P.top_min)}" y="${top - 4}" width="${Math.max(2, X(P.top_max) - X(P.top_min))}" height="${n * rowH + 4}"/>`;
      if (P.sp_rank_1 !== null) g += `<line class="lad-fr1" x1="${X(P.sp_rank_1)}" x2="${X(P.sp_rank_1)}" y1="${top - 4}" y2="${top + n * rowH}"/>`;
      if (P.pvpoke_default !== null) g += `<line class="lad-fpd" x1="${X(P.pvpoke_default)}" x2="${X(P.pvpoke_default)}" y1="${top - 4}" y2="${top + n * rowH}"/>`;
    }
    const byOrder = LR.rows.slice().sort((p, q) => p.order - q.order);
    for (const r of byOrder) {
      const i = r.i, mon = index.mons[i], P = cmp.pokemon[i];
      const y0 = top + r.order * rowH, base = y0 + rowH - 12, amp = rowH - 15;
      const area = (h) => {
        const m = Math.max.apply(null, h) || 1;
        let p = `M${X(LR.lo)},${base}`;
        h.forEach((c, b) => {
          const yy = +(base - c / m * amp).toFixed(2);
          p += `L${X(LR.lo + b * LR.bin)},${yy}L${X(LR.lo + (b + 1) * LR.bin)},${yy}`;
        });
        return p + `L${X(LR.hi)},${base}Z`;
      };
      const ref = v => (v === null ? 'not in the export' : displayFixed(v));
      const label = `${mon.name}: top 200 pre-shadow Attack ${displayFixed(r.top_min)}-${displayFixed(r.top_max)}; ` +
        `SP rank 1 ${ref(r.sp_rank_1)}; PvPoke default ${ref(r.pvpoke_default)}; ${plural(r.partners.length, 'coin-flip partner')}`;
      g += `<g class="lad-row${focus === i ? ' sel' : ''}" role="button" tabindex="0" data-focus="${i}" aria-label="${esc(label)}">`;
      g += `<rect class="lad-bg" x="0" y="${y0}" width="${W}" height="${rowH}" rx="6"/>`;
      g += `<line class="lad-base" x1="${x0}" x2="${x1}" y1="${base}" y2="${base}"/>`;
      g += `<path class="lad-all" d="${area(r.bins_all)}"/><path class="lad-top" d="${area(r.bins_top)}"/>`;
      if (r.pvpoke_default !== null) g += `<circle class="lad-pd" cx="${X(r.pvpoke_default)}" cy="${base}" r="4"/>`;
      if (r.sp_rank_1 !== null) {
        const xr = X(r.sp_rank_1);
        g += `<rect class="lad-r1" x="${xr - 4}" y="${base - 4}" width="8" height="8" transform="rotate(45 ${xr} ${base})"/>`;
      }
      for (const m of ladderMarks(ctx, i, X, si)) {
        const tip = m.dir === 1 ? m.x + 9 : m.x - 9;
        g += `<polygon class="lad-tri${m.cmp ? ' cmp' : ''}${m.loss ? ' loss' : ''}" data-n="${m.n}"` +
          (m.pair ? ` data-pair="${m.pair}" data-cell="${esc(m.cell)}"` : '') +
          ` points="${m.x},${base + 1} ${m.x},${base + 11} ${tip},${base + 6}"><title>${esc(m.title)}</title></polygon>`;
        if (m.n > 1) g += `<text class="lad-trin" x="${m.dir === 1 ? tip + 2 : tip - 2}" y="${base + 10}" text-anchor="${m.dir === 1 ? 'start' : 'end'}">${m.n}</text>`;
        // the "!" glyph (not hue alone) above a mark where SP rank 1 loses
        if (m.loss) g += `<text class="lad-bang" x="${+((m.x + tip) / 2).toFixed(2)}" y="${base - 1}" text-anchor="middle">!</text>`;
      }
      if (phone) {
        g += svgSprite(mon, 11, y0 + 1, 22);
        g += `<text class="lad-pn" x="22" y="${y0 + rowH - 2}" text-anchor="middle">${esc(short(i).slice(0, 7))}</text>`;
      } else {
        g += svgSprite(mon, 4, y0 + 4, 24);
        g += `<text class="lad-name" x="34" y="${y0 + rowH / 2 + 4}">${esc(short(i))}</text>`;
      }
      // right column
      const rx = W - R + 8;
      let big = '', sub = '';
      if (focus === null) {
        big = r.partners.length ? String(r.partners.length) : '-';
        // at most two names and "+k", fewer when they would not fit (~6 px per character)
        for (let k = Math.min(2, r.partners.length); !phone && k >= 1; k--) {
          sub = r.partners.slice(0, k).map(short).join(', ') + (r.partners.length > k ? ` +${r.partners.length - k}` : '');
          if (sub.length * 6 <= R - 12) break;
        }
      } else {
        const t = cmp.pairs[focus * n + i].top;
        big = t.class === 'always' ? 'always' : t.class === 'never' ? 'never' : `${displayPct(t.pairs_first, t.n_pairs)}%`;
        if (!phone && t.class === 'depends' && t.pairs_tie) sub = `${displayPct(t.pairs_tie, t.n_pairs)}% tie`;
      }
      g += `<text class="lad-rn num" x="${rx}" y="${y0 + (sub ? 13 : rowH / 2 + 4)}">${esc(big)}</text>`;
      if (sub) g += `<text class="lad-rs" x="${rx}" y="${y0 + 26}">${esc(sub)}</text>`;
      g += '</g>';
    }
    g += '</svg>';
    const tri = s === 'pvpoke' ? 'opponent at PvPoke default IVs' : 'opponent at SP rank 1 IVs';
    const legend = '<div class="lad-legend">' +
      '<span><i class="lsw lsw-all"></i>all spreads</span>' +
      '<span><i class="lsw lsw-top"></i>top 200 by SP (each row scaled to itself)</span>' +
      '<span><svg width="12" height="12" aria-hidden="true"><rect class="lad-r1" x="2" y="2" width="8" height="8" transform="rotate(45 6 6)"/></svg>SP rank 1</span>' +
      '<span><svg width="12" height="12" aria-hidden="true"><circle class="lad-pd" cx="6" cy="6" r="4"/></svg>PvPoke default</span>' +
      '<span><svg width="12" height="12" aria-hidden="true"><polygon class="lad-tri cmp" points="2,1 2,11 11,6"/></svg>' +
      `fresh 1v1 won at or above this pre-shadow Attack (pointing left: at or below; filled = CAP tag; '!' = SP rank 1 ` +
      `loses it; a number = that many merged); ${tri}</span>` +
      (focus !== null ? `<span><svg width="20" height="10" aria-hidden="true"><line class="lad-fr1" x1="1" x2="19" y1="5" y2="5"/></svg>${esc(short(focus))} SP rank 1` +
        ` <svg width="20" height="10" aria-hidden="true"><line class="lad-fpd" x1="1" x2="19" y1="5" y2="5"/></svg>PvPoke default; band = its top 200</span>` : '') +
      '<span>Rows sorted by top-200 median pre-shadow Attack</span>' + startFormNote(ctx, 'span') + '</div>';
    // the legend sits under the SVG so the rows come first on a small screen
    return '<section class="lad" aria-labelledby="lad-h"><h2 id="lad-h">Who wins CAP ' + gloss('cmp', 'CAP') + '</h2>' +
      `<div class="lad-scroll">${g}</div>${legend}</section>`;
  }

  // ---- matrix (2.4) -------------------------------------------------------
  function cellLabel(ctx, a, b, f, s) {
    const A = ctx.index.mons[a].name, B = ctx.index.mons[b].name, k = f.fast[s];
    const kc = a === b ? null : ctx.facts.cells[b][a].fast[s];
    let t = `${A} vs ${B}: ${f.cmp ? 'CAP race in the top 200' : 'no CAP race in the top 200'}; ` +
      (k === null || k === undefined ? 'damage steps unavailable; '
        : `${k} fast-move damage step${k === 1 ? '' : 's'} in ${A}'s top 200 (${settingPhrase(s, B)}); ` +
          (kc === null || kc === undefined ? '' : `${kc} in ${B}'s top 200 (${settingPhrase(s, A)}); `));
    if (f.simulated === false) t += `not simulated (${B} is not in ${A}'s opponent pool)`;
    else if (f.decided === null || f.decided === undefined) t += 'IV-decided scenarios not computed yet';
    else t += `IV-decided in ${f.decided} of 9 fresh-1v1 shield scenarios` + (f.r1loss > 0 ? `; SP rank 1 ${A} loses ${f.r1loss} of them` : '');
    return t + '. Opens the pair.';
  }

  /** (ctx) -> the matchup matrix: row = A (the Pokemon whose IVs the cell
   *  is about), column = B. Cells are buttons (data-pair="a,b") in a
   *  roving-tabindex grid; headers open My Pokemon (data-mon). */
  function renderMatrix(ctx) {
    const { index, facts, model } = ctx, n = facts.n, s = settingOf(ctx), mons = index.mons;
    const [pa, pb] = pairOf(ctx);
    const hasA = isNum(pa), hasB = isNum(pb);
    const tab = hasA && hasB ? [pa, pb] : [hasA ? pa : 0, 0];
    let h = `<div class="mx-scroll"><table class="mx" style="--mxn:${n}" role="grid" aria-label="Every pairing: row = A, column = B">` +
      '<thead><tr role="row"><th class="mx-corner" scope="col">row vs column</th>';
    for (let b = 0; b < n; b++) {
      h += `<th class="mx-ch" scope="col"><button type="button" data-mon="${b}" aria-label="${esc(mons[b].name)}: open My Pokemon">` +
        `${spriteHtml(mons[b], 24)}<span class="mx-vn">${esc(mons[b].short)}</span></button></th>`;
    }
    h += '</tr></thead><tbody>';
    for (let a = 0; a < n; a++) {
      h += `<tr role="row"${hasA && a === pa ? ' class="row-a"' : ''}><th class="mx-rh" scope="row">` +
        `<button type="button" data-mon="${a}" aria-label="${esc(mons[a].name)}: open My Pokemon">` +
        `${spriteHtml(mons[a], 24)}<span class="mx-rn">${esc(mons[a].short)}</span></button></th>`;
      for (let b = 0; b < n; b++) {
        const f = facts.cells[a][b];
        const nosim = f.simulated === false;
        const sel = hasA && hasB && a === pa && b === pb, mir = hasA && hasB && a === pb && b === pa && pa !== pb;
        const cls = 'mxc' + (a === b ? ' mir' : '') + (nosim ? ' nosim' : '') + (!nosim && f.r1loss > 0 ? ' r1l' : '') +
          (sel ? ' sel' : '') + (mir ? ' mirsel' : '');
        const marks = nosim ? '<text class="g-ns" x="17" y="21" text-anchor="middle">n/s</text>'
          : cellMarks({ cmp: f.cmp, fast: f.fast[s], fastCol: a === b ? 0 : facts.cells[b][a].fast[s],
            decided: f.decided, loss: f.r1loss > 0 });
        h += `<td role="gridcell"><button type="button" class="${cls}" data-pair="${a},${b}" ` +
          `tabindex="${a === tab[0] && b === tab[1] ? 0 : -1}" aria-pressed="${sel}" aria-label="${esc(cellLabel(ctx, a, b, f, s))}">` +
          `<svg viewBox="0 0 34 34" aria-hidden="true">${marks}</svg></button></td>`;
      }
      h += '</tr>';
    }
    h += '</tbody></table></div>';
    const inMx = new Set(mons.map(m => m.name));
    const out = (model.opponents || []).filter(o => !inMx.has(o));
    h += '<div class="mx-legend">' +
      `<span>${glyph({ cmp: true }, 18)}CAP race (top 200)</span>` +
      `<span>${glyph({ fast: 2 }, 18)}fast-move damage steps in the row's top 200 (${settingAdj(s)} opponent)</span>` +
      `<span>${glyph({ fastCol: 2 }, 18)}the same in the column's top 200</span>` +
      `<span>${glyph({ decided: 'n' }, 18)}IV-decided fresh-1v1 scenarios (row Pokemon's IVs)</span>` +
      `<span>${glyph({ loss: true }, 18)}SP rank 1 loses one of them</span>` +
      '<span><i class="lsw lsw-mir"></i>mirror</span><span><i class="lsw lsw-ns"></i>not simulated</span></div>';
    if (out.length) h += `<p class="mx-out">Not in the matrix (no export file): ${esc(out.join(', '))}. They appear as opponents in the threshold tables.</p>`;
    h += startFormNote(ctx, 'p');
    return '<section class="mxp" aria-labelledby="mx-h"><h2 id="mx-h">Every pairing</h2>' +
      '<p class="mx-hint">Point at a cell to preview the pair. Click to keep it open; click it again to release it.</p>' + h + '</section>';
  }

  /** Roving tabindex move in an n x n grid: key -> the new [row, col]
   *  (arrows move, Home / End go to the row's ends), or null for any other
   *  key. Enter / Space are the button's own click. */
  function gridMove(key, r, c, n) {
    if (key === 'ArrowLeft') return [r, Math.max(0, c - 1)];
    if (key === 'ArrowRight') return [r, Math.min(n - 1, c + 1)];
    if (key === 'ArrowUp') return [Math.max(0, r - 1), c];
    if (key === 'ArrowDown') return [Math.min(n - 1, r + 1), c];
    if (key === 'Home') return [r, 0];
    if (key === 'End') return [r, n - 1];
    return null;
  }

  // ---- selection bar and typeahead (2.5) -------------------------------
  /** (ctx) -> the slim selection bar: slot A, "vs", slot B, swap, clear and
   *  the typeahead input. It never lists the meta. */
  function renderSelectionBar(ctx) {
    const [pa, pb] = pairOf(ctx), mons = ctx.index.mons;
    const slot = (L, i) => (isNum(i)
      ? `<button type="button" class="slot slot-${L}" data-mon="${i}" aria-label="${L}: ${esc(mons[i].name)}, open My Pokemon">` +
        `<span class="slot-l">${L}</span>${spriteHtml(mons[i], 32)}<span class="slot-n">${esc(mons[i].name)}</span></button>`
      : `<span class="slot slot-${L} empty"><span class="slot-l">${L}</span><span class="slot-e">${L === 'B' && isNum(pa) ? 'Pick B in the matrix' : 'pick in the matrix'}</span></span>`);
    const both = isNum(pa) && isNum(pb);
    return `<div class="selbar${both ? ' has-pair' : ''}">` + slot('A', pa) + '<span class="selbar-vs">vs</span>' + slot('B', pb) +
      `<button type="button" class="selbar-x" data-action="swap" aria-label="Swap A and B"${both ? '' : ' disabled'}>&lt;&gt;</button>` +
      `<button type="button" class="selbar-x" data-action="clear" aria-label="Clear the pair"${isNum(pa) || isNum(pb) ? '' : ' disabled'}>x</button>` +
      '<div class="ta"><input type="text" id="ta-input" role="combobox" aria-autocomplete="list" aria-controls="ta-list" ' +
      'aria-expanded="false" autocomplete="off" spellcheck="false" aria-label="Type two Pokemon names" placeholder="Type two names, e.g. qua cle">' +
      '<ul id="ta-list" role="listbox" aria-label="Matches" hidden></ul><p class="ta-msg" aria-live="polite"></p></div></div>';
  }

  /** The typeahead's live listbox for one resolveTypeahead result:
   *  {options: '<li>'s for #ta-list, message: HTML for .ta-msg}. Each
   *  option carries data-pair ("a,b" or "a"). */
  function renderTypeaheadList(res, index) {
    const nm = i => index.mons[i].name;
    if (res.unresolved.length) return { options: '', message: esc(`No Pokemon in this meta matches '${res.unresolved[0]}'`) };
    const opt = (k, pair, text) => `<li role="option" id="ta-opt-${k}" data-pair="${pair}" aria-selected="${k === 0}">${esc(text)}</li>`;
    if (isNum(res.a) && isNum(res.b)) return { options: opt(0, `${res.a},${res.b}`, `${nm(res.a)} vs ${nm(res.b)}`), message: '' };
    if (res.options.length) return { options: res.options.map((i, k) => opt(k, String(i), nm(i))).join(''), message: '' };
    if (isNum(res.a)) return { options: opt(0, String(res.a), nm(res.a)), message: '' };
    return { options: '', message: '' };
  }

  // ---- storylines (2.6) -------------------------------------------------
  const STORY_HEAD = {
    S1: 'Closest CAP race', S3: 'Most IV-decided shield scenarios',
    S4: 'SP rank 1 loses where other spreads win', S5: 'Most even fast-move split', S6: 'Opponent IVs move the line',
  };

  /** One storyline record -> {fig, line} (strings, unescaped). */
  function storyText(ctx, st) {
    const nm = i => ctx.index.mons[i].name, X = nm(st.a), Y = nm(st.b), u = st.nums, s = settingOf(ctx);
    const mv = id => MRV.moveName(id, ctx.cfg.moveNames);
    if (st.kind === 'S1') {
      const p = displayPct(u.p_first, u.n_pairs);
      const v = u.r1 === 'wins' ? `${X} wins CAP` : u.r1 === 'loses' ? `${Y} wins CAP` : u.r1 === 'ties' ? 'exact tie' : 'SP rank 1 not in the export';
      return { fig: `${p}%<small> wins CAP</small>`, line: `${X} wins CAP in ${p}% of top-200 x top-200 pairings with ${Y}` +
        (u.p_tie ? `; exact ties ${displayPct(u.p_tie, u.n_pairs)}%` : '') + `. SP rank 1 vs SP rank 1: ${v}.` };
    }
    if (st.kind === 'S3') {
      const k = u.ka + u.kb;
      return { fig: `${k}<small> of 18</small>`, line: `Fresh 1v1: one stat decides ${k} of the 18 shield scenarios of ${X} vs ${Y} ` +
        `(${u.ka} with ${X}'s IVs, ${u.kb} with ${Y}'s).` };
    }
    if (st.kind === 'S4') {
      const sc = u.k === 1 ? 'scenario' : 'scenarios';
      return { fig: `${u.k}<small> ${sc}</small>`, line: `Fresh 1v1 vs ${Y}: SP rank 1 ${X}${u.ivs ? ` (${u.ivs.join('/')})` : ''} loses ${u.k} ${sc} ` +
        `(${u.scenarios.join(', ')}) that other ${X} spreads win, under both opponent-IV settings.` };
    }
    const e = ctx.model.damage.entries[u.entry], att = nm(e.attacker), def = nm(e.defender);
    if (st.kind === 'S5') {
      const line = e.view === 'bulk'
        ? `${def} takes ${u.d1} instead of ${u.d0} per ${mv(e.move)} from ${att} at Defense >= ${displayFixed(u.min)}: ` +
          `${u.reach} of its top 200 (${settingPhrase(s, att)}).`
        : `${att}'s ${mv(e.move)} does ${u.d1} instead of ${u.d0} per hit to ${def} at effective Attack >= ${displayFixed(u.min)}: ` +
          `${u.reach} of its top 200 (${settingPhrase(s, def)}).`;
      // each count labeled with its damage (a bare "98 / 102" reads as a ratio)
      const verb = e.view === 'bulk' ? 'take' : 'do';
      return { fig: `${u.reach}<small> ${verb} ${u.d1}</small> . ${u.below}<small> ${verb} ${u.d0} (top 200)</small>`, line };
    }
    if (st.kind === 'S6') {
      const line = e.view === 'bulk'
        ? `${def} takes ${u.d} or less per ${mv(e.move)} from ${att} with ${u.rp} of its top 200 vs PvPoke-default ${att} ` +
          `and ${u.rr} vs SP-rank-1-IV ${att}.`
        : `${att} does ${u.d} or more per ${mv(e.move)} to ${def} with ${u.rp} of its top 200 vs PvPoke-default ${def} ` +
          `and ${u.rr} vs SP-rank-1-IV ${def}.`;
      return { fig: `${u.rp} -&gt; ${u.rr}<small> of top 200</small>`, line };
    }
    throw new Error(`unknown storyline kind "${st.kind}"`);
  }

  /** (ctx) -> up to six storyline cards (MR.selectStorylines, in its
   *  order); each opens its pair (and cell). Waits for the report. */
  function renderStorylines(ctx) {
    const head = '<h2 id="st-h">Storylines</h2>';
    if (!ctx.summary) return `<section class="stories" aria-labelledby="st-h" aria-busy="true">${head}<p class="muted">...</p></section>`;
    const list = MR.selectStorylines(ctx.model, ctx.facts, settingOf(ctx)).slice(0, 6);
    const mons = ctx.index.mons;
    const cards = list.map(st => {
      const t = storyText(ctx, st);
      // fig holds fixed markup around numbers only (no names)
      return `<button type="button" class="story" data-story="${st.kind}" data-pair="${st.a},${st.b}"` +
        (st.cell ? ` data-cell="${esc(st.cell)}"` : '') + '>' +
        `<span class="story-k">${STORY_HEAD[st.kind]}</span>` +
        `<span class="story-duo">${spriteHtml(mons[st.a], 40)}${spriteHtml(mons[st.b], 40)}` +
        `<span>${esc(mons[st.a].name)} / ${esc(mons[st.b].name)}</span></span>` +
        `<span class="story-fig num">${t.fig}</span><span class="story-ln">${esc(t.line)}</span></button>`;
    }).join('');
    return `<section class="stories" aria-labelledby="st-h">${head}<div class="story-grid">${cards}</div></section>`;
  }

  MRV.renderMasthead = renderMasthead;
  MRV.renderTiles = renderTiles;
  MRV.ladderRows = ladderRows;
  MRV.renderLadder = renderLadder;
  MRV.renderMatrix = renderMatrix;
  MRV.gridMove = gridMove;
  MRV.renderSelectionBar = renderSelectionBar;
  MRV.renderTypeaheadList = renderTypeaheadList;
  MRV.renderStorylines = renderStorylines;

  if (typeof module !== 'undefined' && module.exports) module.exports = MRV;
})(typeof module !== 'undefined' ? require('./meta_report_engine.js') : window.MetaReport,
  typeof module !== 'undefined' ? require('./meta_report_common.js') : window.MetaReportView);
