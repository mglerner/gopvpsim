/* meta_report_pair.js -- the pair card (SPEC.md sections 2.7-2.10): card,
 * CAP chart, damage per hit, shield grid, pair rules.
 * Pure string renderers added to MRV; nothing here touches `document`.
 */
(function (MR, MRV) {
  'use strict';
  const { esc, moveName, settingPhrase, settingAdj } = MRV;

  function trimNum(v) { return String(+v.toFixed(2)); }
  MRV.trimNum = trimNum;

  // ---- the pair card (SPEC.md sections 2.7-2.10) -------------------------
  // Pair indices a / b index model.cmp.pokemon (= model.damage.pokemon =
  // ctx.index.mons); a robust row's thresholds / modes index 0 is the pvpoke
  // setting, 1 the rank1 setting. The engine's pair functions (quotableLines,
  // pairDamage, pairCells, topOnWinSide) are read from MR at call time.
  const SI = { pvpoke: 0, rank1: 1 };
  const otherSetting = s => (s === 'pvpoke' ? 'rank1' : 'pvpoke');
  const STAT_NAME = { atk: 'pre-shadow Attack', def: 'Defense', hp: 'HP' };
  const OP = { 1: '>=', '-1': '<=' };
  const plural = (k, w) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const pct = (k, n) => `${MR.displayPct(k, n)}%`;
  const fix = v => MR.displayFixed(v);
  const leagueName = l => l.charAt(0).toUpperCase() + l.slice(1);
  function viewSetting(ctx) { return (ctx.view && ctx.view.setting) || 'pvpoke'; }
  function monAt(ctx, i) { return ctx.index.mons[i]; }
  function coreAt(ctx, i) { return ctx.model.files[monAt(ctx, i).fi].core; }
  /** 'a/d/h' of a reference spread ('sp_rank_1' | 'pvpoke_default') of Pokemon i, or null. */
  function refIvs(ctx, i, name) {
    const r = coreAt(ctx, i).header.references.find(x => x.name === name);
    return r && r.ivs ? r.ivs.join('/') : null;
  }
  /** The "?" gloss button (keys: WP5's GLOSSARY). */
  function gq(key, term) {
    return `<button type="button" class="pc-gq" data-action="gloss" data-gloss="${esc(key)}" aria-label="Define ${esc(term)}">?</button>`;
  }
  /** Pokemon i's dive moveset ('Peck / Dive, Surf') and its moveset as an
   *  opponent (PvPoke's default; null when unknown), in display names. */
  function diveMoveset(ctx, i) { return MRV.movesetName(monAt(ctx, i).moveset_label, ctx.cfg.moveNames); }
  function oppMoveset(ctx, i) {
    const d = ctx.model.damage, ms = d && d.pokemon[i] ? d.pokemon[i].opponent_moveset : null;
    return ms ? MRV.oppMovesetLabel(ms, ctx.cfg.moveNames) : null;
  }
  function scenParts(scen) { const m = /^(\d)v(\d)$/.exec(scen); return [+m[1], +m[2]]; }
  const mirrorScen = scen => scenParts(scen).reverse().join('v');
  function outcomeWord(v) { return v === null || v === undefined ? null : v > MR.WIN_SCORE ? 'win' : v === MR.WIN_SCORE ? 'tie' : 'loss'; }

  // ---- 1-3: header, caveat, quotable line --------------------------------
  function renderHeader(ctx, a, b) {
    const side = (i, slot, extra) => {
      const m = monAt(ctx, i);
      return `<div class="pc-side pc-${slot}"><span class="pc-bar" aria-hidden="true"></span>${MRV.spriteHtml(m, 92)}` +
        `<div class="pc-who"><span class="pc-slot">${slot.toUpperCase()}</span>` +
        `<span class="pc-nm">${esc(m.name)}${extra}</span><span class="pc-ty">${esc((m.types || []).join(' / '))}</span></div></div>`;
    };
    return `<div class="pc-top">${side(a, 'a', '')}<div class="pc-vs"><span aria-hidden="true">vs</span>` +
      '<button type="button" class="pc-btn" data-action="swap" aria-label="Swap A and B">swap</button></div>' +
      `${side(b, 'b', a === b ? ' (other copy)' : '')}</div>`;
  }

  function renderCaveat(ctx, a, b) {
    const sides = a === b ? [a] : [a, b];
    const out = sides.filter(i => monAt(ctx, i).form_change).map(i => esc(MRV.formCaveat(monAt(ctx, i), ctx.cfg)));
    return out.length ? `<p class="pc-caveat">${out.join(' ')}</p>` : '';
  }

  const VERDICT = (x, y, v) => (v === 'wins' ? `${x} wins CAP` : v === 'loses' ? `${y} wins CAP` : v === 'ties' ? 'exact tie' : 'not in the export');

  /** One quotableLines record as text (SPEC 2.7 item 3). nums by kind:
   *  cmp {x, y, p_first, p_tie, n_pairs, r1}; cmp_mirror {p_first, p_tie,
   *  n_pairs}; cmp_settled {x, y, lo, hi, lo2, hi2}; step {entry, k, reach,
   *  below, d0, d1, min}; rule {f, o, scenario (f's shields first), stat,
   *  direction, t, t2 (the other setting's), cmp, r1_loses, baits}. */
  function quoteText(ctx, q, s) {
    const nm = i => monAt(ctx, i).name, n = q.nums, T = ctx.model.cmp.top_n;
    const tt = `top-${T} x top-${T} pairings`;
    if (q.kind === 'cmp') {
      return `Charged-move tie: ${nm(n.x)} wins CAP in ${pct(n.p_first, n.n_pairs)} of ${tt}` +
        (n.p_tie ? ` (exact ties ${pct(n.p_tie, n.n_pairs)})` : '') +
        `; SP rank 1 vs SP rank 1: ${VERDICT(nm(n.x), nm(n.y), n.r1)}.`;
    }
    if (q.kind === 'cmp_mirror') {
      return `Mirror: either copy wins CAP in ${pct(n.p_first, n.n_pairs)} of ${tt}, exact ties ${pct(n.p_tie, n.n_pairs)}.`;
    }
    if (q.kind === 'cmp_settled') {
      return `${nm(n.x)} wins CAP in every top-${T} x top-${T} pairing (pre-shadow Attack ` +
        `${fix(n.lo)}-${fix(n.hi)} vs ${fix(n.lo2)}-${fix(n.hi2)}).`;
    }
    if (q.kind === 'step') {
      const e = ctx.model.damage.entries[n.entry], mv = moveName(e.move, ctx.cfg.moveNames);
      const att = nm(e.attacker), def = nm(e.defender), TV = n.reach + n.below;
      if (e.view === 'bulk') {
        return `${def} takes ${n.d1} instead of ${n.d0} per ${mv} from ${att} at Defense >= ${fix(n.min)}: ` +
          `${n.reach} of its top ${TV} (${settingPhrase(s, att)}).`;
      }
      return `${att}'s ${mv} does ${n.d1} instead of ${n.d0} per hit to ${def} at effective Attack >= ${fix(n.min)}: ` +
        `${n.reach} of its top ${TV} (${settingPhrase(s, def)}).`;
    }
    if (q.kind === 'rule') {
      const F = nm(n.f), O = nm(n.o), [x, y] = scenParts(n.scenario), o = otherSetting(s);
      return `Fresh 1v1, ${F} ${plural(x, 'shield')}, ${O} ${y}: ${F} wins at ${STAT_NAME[n.stat]} ${OP[n.direction]} ` +
        `${fix(n.t)} ${settingPhrase(s, O)} (${fix(n.t2)} ${settingPhrase(o, O)})` +
        (n.cmp === 'both' ? `, the first Attack above ${O}'s (CAP)` : '') +
        (n.r1_loses ? `; SP rank 1 ${F} loses it` : '') + '.';
    }
    throw new Error(`unknown quotable line kind "${q.kind}"`);
  }

  /** The named meta's title, or "Custom meta"; null when ctx has no query. */
  function metaTitle(ctx) {
    const q = ctx.query;
    if (!q) return null;
    const m = q.meta ? (ctx.cfg.metas || []).find(x => x.id === q.meta) : null;
    return m ? m.title : 'Custom meta';
  }

  function renderQuote(ctx, a, b, s) {
    const lines = MR.quotableLines(ctx.model, ctx.facts, a, b, s).map(q => quoteText(ctx, q, s));
    if (!lines.length) return '';
    const title = metaTitle(ctx), lg = `${leagueName(ctx.model.league)} League`;
    const clip = `${lines.join(' ')} (${title === null ? '' : title + ', '}${lg}; simulated; pogodives meta report)`;
    return '<div class="pc-say"><div class="pc-k">From the numbers</div>' +
      lines.map((t, k) => `<p class="${k ? 'pc-also' : 'pc-line'}">${esc(t)}</p>`).join('') +
      `<div class="pc-copyrow"><span class="pc-copied" aria-live="polite"></span>` +
      `<button type="button" class="pc-btn" data-action="copy-line" data-quote="${esc(clip)}">Copy</button></div></div>`;
  }

  // ---- 4: who throws first ------------------------------------------------
  function renderCmpBlock(ctx, a, b, hist) {
    const cmp = ctx.model.cmp, n = cmp.pokemon.length, A = cmp.pokemon[a], B = cmp.pokemon[b];
    const p = cmp.pairs[a * n + b], q = cmp.pairs[b * n + a], t = p.top;
    const nA = monAt(ctx, a).name, nB = monAt(ctx, b).name, N = t.n_pairs;
    const big = (cls, k, cap) => `<div class="pc-big pc-${cls}"><span class="pc-p">${MR.displayPct(k, N)}<small>%</small></span>` +
      `<span class="pc-c">${esc(cap)}</span></div>`;
    let h = `<section class="pc-blk" aria-labelledby="pc-cmp-h"><h3 id="pc-cmp-h">Who wins CAP ${gq('cmp', 'charged attack priority')}</h3>` +
      `<p class="pc-lede">If both throw a charged move on the same turn. Shares are over top-${cmp.top_n} x top-${cmp.top_n} pairings. ` +
      `${gq('top200', 'top 200')}</p>`;
    h += `<div class="pc-shares">${big('a', t.pairs_first, `${nA} wins CAP`)}${big('t', t.pairs_tie, 'exact tie')}` +
      `${big('b', q.top.pairs_first, `${nB} wins CAP`)}</div>`;
    const segs = [['a', t.pairs_first, `A ${pct(t.pairs_first, N)}`, `${nA} wins CAP`],
      ['t', t.pairs_tie, `tie ${pct(t.pairs_tie, N)}`, 'exact tie'],
      ['b', q.top.pairs_first, `B ${pct(q.top.pairs_first, N)}`, `${nB} wins CAP`]];
    const narrow = [];
    h += `<div class="pc-tug" role="img" aria-label="${esc(`${nA} wins CAP ${pct(t.pairs_first, N)}, exact tie ${pct(t.pairs_tie, N)}, ` +
      `${nB} wins CAP ${pct(q.top.pairs_first, N)}`)}">` + segs.map(([cls, k, label, long]) => {
      if (!k) return '';
      const wide = 100 * k >= 14 * N;
      if (!wide) narrow.push(`${long} ${pct(k, N)}`);
      return `<div class="pc-${cls}" style="flex:${k} 1 0">${wide ? esc(label) : ''}</div>`;
    }).join('') + '</div>';
    if (narrow.length) h += `<p class="pc-tugkey">${esc(narrow.join(' . '))}</p>`;
    const vs = (x, y) => `(${x === null ? 'n/a' : fix(x)} vs ${y === null ? 'n/a' : fix(y)})`;
    const all = `${pct(p.pairs_first, p.n_pairs)} / ${pct(q.pairs_first, q.n_pairs)}` +
      (p.pairs_tie ? ` / tie ${pct(p.pairs_tie, p.n_pairs)}` : '');
    h += '<div class="pc-chips">' +
      `<span class="pc-chip">SP rank 1 vs SP rank 1: <b>${esc(VERDICT(nA, nB, p.rank1_vs_rank1))}</b> ${vs(A.sp_rank_1, B.sp_rank_1)}</span>` +
      `<span class="pc-chip">PvPoke default vs default: <b>${esc(VERDICT(nA, nB, p.default_vs_default))}</b> ${vs(A.pvpoke_default, B.pvpoke_default)}</span>` +
      `<span class="pc-chip">All ${A.n} x ${B.n}: <b>${all}</b></span>${gq('refs', 'SP rank 1 and PvPoke default')}</div>`;
    return h + renderCmpChart(ctx, a, b, hist) + '</section>';
  }

  // ---- 2.8: the overlapping histogram -------------------------------------
  const CHART = {         // two layouts; CSS shows one (wide above 600 px)
    w: { W: 640, L: 40, R: 12, ph: 150, maxTicks: 8, band: 'top-200 overlap: IVs decide' },
    n: { W: 360, L: 30, R: 8, ph: 130, maxTicks: 5, band: 'overlap' },
  };
  const textW = s => 6.5 * s.length;  // 11 px semibold text, rough width in user units

  /** One chart layout as SVG. Every bar grows up from the axis at y = AX. */
  function chartSvg(ctx, a, b, hist, v) {
    const g = CHART[v], cmp = ctx.model.cmp, n = cmp.pokemon.length;
    const p = cmp.pairs[a * n + b], A = cmp.pokemon[a], B = cmp.pokemon[b], bn = p.bins, mirror = a === b;
    const nA = monAt(ctx, a).name, nB = monAt(ctx, b).name, T = cmp.top_n;
    const L = g.L, pw = g.W - g.L - g.R, TOP = 66, AX = TOP + g.ph, H = AX + 100;
    const x0 = bn.start * bn.width, span = bn.n * bn.width, bw = pw / bn.n;
    const X = val => Math.min(Math.max(L + (val - x0) / span * pw, L), L + pw);
    const all = hist === 'all';
    const va = all ? bn.a : bn.a_top, vb = all ? bn.b : bn.b_top;
    let ymax = 1;
    for (let i = 0; i < bn.n; i++) ymax = Math.max(ymax, va[i], mirror ? 0 : vb[i]);
    const r2 = x => Math.round(x * 100) / 100;
    const Y = c => r2(AX - c / ymax * g.ph);
    const rect = (i, lo, hi, cls, fill) => {
      if (!(hi > lo)) return '';
      const y = Y(hi), bot = Y(lo);
      return `<rect class="${cls}" x="${r2(L + i * bw + 0.25)}" y="${y}" width="${r2(Math.max(bw - 0.5, 0.5))}" ` +
        `height="${r2(bot - y)}"${fill ? ` fill="url(#${fill})"` : ''}/>`;
    };
    const hd = `pc-hd-${v}`, hl = `pc-hl-${v}`;
    let bars = '';
    for (let i = 0; i < bn.n; i++) {
      bars += rect(i, 0, bn.a_top[i], 'pc-ba') + (all ? rect(i, bn.a_top[i], bn.a[i], 'pc-bal') : '');
    }
    if (!mirror) {
      for (let i = 0; i < bn.n; i++) {
        bars += rect(i, 0, bn.b_top[i], 'pc-bb', hd) + (all ? rect(i, bn.b_top[i], bn.b[i], 'pc-bbl', hl) : '') +
          rect(i, 0, vb[i], 'pc-be');
      }
    }
    // the overlap of the two top-200 ranges, a band right under the axis
    const lo = Math.max(A.top_min, B.top_min), hi = Math.min(A.top_max, B.top_max);
    let band;
    if (hi >= lo) {
      const bx = X(lo), bwid = Math.max(X(hi) - bx, 2), cx = bx + bwid / 2, half = textW(g.band) / 2;
      band = `<rect class="pc-ovl" x="${r2(bx)}" y="${AX + 2}" width="${r2(bwid)}" height="7"/>` +
        `<text class="pc-ovlt" x="${r2(Math.min(Math.max(cx, L + half), L + pw - half))}" y="${AX + 36}" text-anchor="middle">${esc(g.band)}</text>`;
    } else {    // in the gap between the two top-200 ranges, clear of the tick labels' ends
      const t = `no top-${T} overlap`, half = textW(t) / 2, gx = (X(hi) + X(lo)) / 2;
      band = `<text class="pc-ovlt" x="${r2(Math.min(Math.max(gx, L + half), L + pw - half))}" y="${AX + 36}" text-anchor="middle">${esc(t)}</text>`;
    }
    // x ticks: a multiple of the bin width
    const step = [1, 2, 4, 5, 10, 20, 40, 80].find(m => bn.n / m <= g.maxTicks) * bn.width;
    let ticks = '';
    for (let t = Math.ceil(x0 / step - 1e-9) * step; t <= x0 + span + 1e-9; t += step) {
      const x = r2(X(t));
      ticks += `<line class="pc-ax" x1="${x}" x2="${x}" y1="${AX + 10}" y2="${AX + 14}"/>` +
        `<text x="${x}" y="${AX + 24}" text-anchor="middle">${trimNum(t)}</text>`;
    }
    // reference markers: A's heads and labels above the plot, B's below the axis labels
    const markers = (M, name, cls, up) => {
      const ms = [['sp_rank_1', 'SP rank 1', 'r1'], ['pvpoke_default', 'default', 'pd']]
        .filter(([k]) => M[k] !== null).map(([k, word, kind]) => ({ x: X(M[k]), label: `${name} ${word} ${fix(M[k])}`, kind }));
      const lanes = [[], []];
      let out = '';
      ms.sort((m1, m2) => m1.x - m2.x).forEach(m => {
        const w = textW(m.label);
        const right = m.x + 6 + w <= L + pw;
        const span1 = right ? [m.x + 6, m.x + 6 + w] : [m.x - 6 - w, m.x - 6];
        const lane = lanes[0].some(o => Math.abs(o.x - m.x) < 40 || (span1[0] < o.span[1] + 6 && o.span[0] < span1[1] + 6)) ? 1 : 0;
        lanes[lane].push({ x: m.x, span: span1 });
        // heads in their own row; B's labels start below B's heads (a label never crosses a head)
        const hy = up ? 36 : AX + 44, ly = up ? (lane ? 12 : 25) : AX + (lane ? 79 : 66);
        const x = r2(m.x);
        out += `<line class="pc-mk ${cls} pc-mk-${m.kind}" x1="${x}" x2="${x}" y1="${up ? hy : TOP}" y2="${AX}"/>`;
        out += m.kind === 'r1'
          ? `<path class="pc-mh ${cls}" d="M${r2(m.x - 5)},${up ? hy - 7 : hy + 7}L${r2(m.x + 5)},${up ? hy - 7 : hy + 7}L${x},${hy}Z"/>`
          : `<circle class="pc-mr ${cls}" cx="${x}" cy="${up ? hy - 4 : hy + 4}" r="3.5"/>`;
        out += `<text class="pc-ml" x="${r2(right ? m.x + 6 : m.x - 6)}" y="${ly}" text-anchor="${right ? 'start' : 'end'}">${esc(m.label)}</text>`;
      });
      return out;
    };
    const marks = markers(A, nA, 'pc-ma', true) + (mirror ? '' : markers(B, nB, 'pc-mb', false));
    // direct labels above each side's tallest bar (in the row above the
    // plot, so no bar covers them), each with its swatch. A's marker lines
    // cross that row: a label moves sideways off them, and B's label off A's
    // (one lane higher when there is no room).
    const amx = ['sp_rank_1', 'pvpoke_default'].filter(k => A[k] !== null).map(k => X(A[k]));
    const tallest = arr => arr.reduce((best, c, i) => (c > arr[best] ? i : best), 0);
    const place = (i, w, taken) => {
      const want = L + (i + 0.5) * bw - w / 2, clamp = x => Math.min(Math.max(x, L), L + pw - w);
      const clear = x => amx.every(m => m < x - 3 || m > x + w + 3) && !(taken && x < taken[1] + 6 && taken[0] < x + w + 6);
      const cands = [clamp(want)];
      for (const m of amx) cands.push(clamp(m + 4), clamp(m - 4 - w));
      if (taken) cands.push(clamp(taken[1] + 8), clamp(taken[0] - 8 - w));
      const ok = cands.filter(clear).sort((p, q) => Math.abs(p - want) - Math.abs(q - want));
      return ok.length ? ok[0] : null;
    };
    const direct = (x, text, sw, lane) => {
      const y = TOP - 6 - 13 * lane;
      return `<g class="pc-dl"><rect class="${sw}" x="${r2(x)}" y="${r2(y - 9)}" width="10" height="10"${sw === 'pc-bb' ? ` fill="url(#${hd})"` : ''}/>` +
        `<text x="${r2(x + 14)}" y="${r2(y)}">${esc(text)}</text></g>`;
    };
    const ia = tallest(va), ib = tallest(vb), tA = mirror ? `${nA} (both copies)` : nA;
    const wA = textW(tA) + 16, xA = place(ia, wA, null);
    const xA0 = xA === null ? Math.min(Math.max(L + (ia + 0.5) * bw - wA / 2, L), L + pw - wA) : xA;
    let labels = direct(xA0, tA, 'pc-ba', 0);
    if (!mirror) {
      const wB = textW(nB) + 16, xB = place(ib, wB, [xA0, xA0 + wA]);
      labels += xB !== null ? direct(xB, nB, 'pc-bb', 0) : direct(place(ib, wB, null) ?? Math.min(Math.max(L + (ib + 0.5) * bw - wB / 2, L), L + pw - wB), nB, 'pc-bb', 1);
    }
    // tap targets: one full-height column per bin; the columns tile the plot
    let hits = '';
    for (let i = 0; i < bn.n; i++) {
      const txt = cmpBinReadout(ctx, a, b, i);
      hits += `<rect class="pc-hit" data-bin="${i}" data-readout="${esc(txt)}" x="${r2(L + i * bw)}" y="${TOP - 4}" ` +
        `width="${r2(bw)}" height="${g.ph + 8}"><title>${esc(txt)}</title></rect>`;
    }
    const defs = `<defs><pattern id="${hd}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
      `<rect class="pc-hatch" width="2.5" height="5"/></pattern>` +
      `<pattern id="${hl}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
      '<rect class="pc-hatch" width="1" height="5"/></pattern></defs>';
    const pop = all ? `all ${A.n} spreads` : `top ${T} by SP`;
    const aria = mirror ? `Histogram of pre-shadow Attack, ${nA}, ${pop}.`
      : `Histogram of pre-shadow Attack, ${pop}: ${nA} filled, ${nB} hatched, on one axis.`;
    return `<svg class="pc-chart pc-chart-${v}" viewBox="0 0 ${g.W} ${H}" role="img" aria-label="${esc(aria)}" data-axis-y="${AX}">` + defs +
      bars + band + `<line class="pc-ax" x1="${L}" x2="${L + pw}" y1="${AX}" y2="${AX}"/>` +
      `<text x="${L - 4}" y="${TOP + 4}" text-anchor="end">${ymax}</text><text x="${L - 4}" y="${AX}" text-anchor="end">0</text>` +
      ticks + marks + labels +
      `<text x="${L}" y="${H - 4}">spreads per ${trimNum(bn.width)} of Attack</text>` +
      `<text class="pc-axt" x="${L + pw}" y="${H - 4}" text-anchor="end">pre-shadow Attack</text>` + hits + '</svg>';
  }

  /** The readout for bin k (tap a column): its range and both sides' counts. */
  function cmpBinReadout(ctx, a, b, k) {
    const cmp = ctx.model.cmp, n = cmp.pokemon.length, p = cmp.pairs[a * n + b], bn = p.bins;
    const A = cmp.pokemon[a], B = cmp.pokemon[b], lo = (bn.start + k) * bn.width;
    const side = (nm, M, top, all) => `${nm} ${top} of top ${cmp.top_n} (${all} of ${M.n})`;
    return `${trimNum(lo)}-${trimNum(lo + bn.width)}: ${side(monAt(ctx, a).name, A, bn.a_top[k], bn.a[k])}` +
      (a === b ? '' : `, ${side(monAt(ctx, b).name, B, bn.b_top[k], bn.b[k])}`);
  }

  /** (ctx, a, b, hist: 'top' | 'all') -> the population toggle, the chart
   *  (wide and narrow layouts) and the readout line (SPEC 2.8). */
  function renderCmpChart(ctx, a, b, hist) {
    if (hist !== 'top' && hist !== 'all') throw new Error(`hist must be "top" or "all", got "${hist}"`);
    const cmp = ctx.model.cmp, A = cmp.pokemon[a], B = cmp.pokemon[b];
    const btn = (k, label) => `<button type="button" role="radio" aria-checked="${hist === k}" data-hist="${k}">${label}</button>`;
    const allLabel = A.n === B.n ? `All ${A.n}` : 'All spreads';
    return '<div class="pc-hist"><div class="pc-histbar">' +
      `<div class="pc-seg" role="radiogroup" aria-label="Spreads in the chart">${btn('top', `Top ${cmp.top_n}`)}${btn('all', allLabel)}</div>` +
      (hist === 'all' ? `<span class="pc-key">Strong: top ${cmp.top_n} by SP. Light: the other spreads.</span>` : '') + '</div>' +
      chartSvg(ctx, a, b, hist, 'w') + chartSvg(ctx, a, b, hist, 'n') +
      '<p class="pc-readout" aria-live="polite">Tap a column for its counts.</p></div>';
  }

  // ---- 2.9: damage per hit -------------------------------------------------
  /** One view (break / bulk) of a move card. */
  function renderDamageView(ctx, vw, side) {
    const e = ctx.model.damage.entries[vw.entry], dm = ctx.model.damage.pokemon;
    const att = monAt(ctx, e.attacker).name, def = monAt(ctx, e.defender).name;
    const brk = vw.view === 'break', varied = brk ? e.attacker : e.defender, fixedName = brk ? def : att;
    const statLabel = brk ? 'effective Attack' + (dm[e.attacker].shadow ? ' (shadow-boosted)' : '') : 'Defense';
    // the break view uses the attacker's dive moveset, the bulk view its moveset as an opponent
    const ms = brk ? `${att}'s dive moveset ${diveMoveset(ctx, e.attacker)}`
      : `${att}'s moveset as an opponent ${oppMoveset(ctx, e.attacker) || ''}`.trim();
    const who = `<p class="pc-who2">${esc(brk ? att : def)}'s IVs vary (${esc(settingPhrase(vw.setting, fixedName))}; ${esc(ms)})</p>`;
    const segs = vw.segments.filter(sg => sg.n_top > 0);
    const T = segs.reduce((t, sg) => t + sg.n_top, 0);
    if (!vw.split) {
      return `<div class="pc-view">${who}<p class="pc-flat">All ${T} top-${ctx.model.cmp.top_n} spreads: <b>${segs[0].d}</b> per hit ` +
        `${brk ? 'dealt' : 'taken'}.</p>${refLine(ctx, vw, varied)}</div>`;
    }
    const key = [];
    const bar = `<div class="pc-steps pc-x${side}" role="img" aria-label="${esc(segs.map(sg => `${sg.d} damage: ${sg.n_top} of ${T}`).join('; '))}">` +
      segs.map((sg, j) => {
        const label = `${sg.d} dmg . ${sg.n_top}`;
        const inside = 100 * sg.n_top >= 20 * T;
        if (!inside) key.push(label);
        return `<div class="pc-s${Math.min(j, 2)}" style="flex:${sg.n_top} 1 0">${inside ? esc(label) : ''}</div>`;
      }).join('') + '</div>' + (key.length ? `<p class="pc-segkey">${esc(key.join(' . '))}</p>` : '');
    const o = vw.other;
    // the steps with top spreads on both sides
    const steps = vw.steps.filter(st => st.reach > 0 && st.reach < T).map(st => {
      const what = brk ? `does ${st.d_to} instead of ${st.d_from} at ${statLabel} >= ${fix(st.min)}`
        : `takes ${st.d_to} instead of ${st.d_from} at Defense >= ${fix(st.min)}`;
      const alt = st.other ? `${settingPhrase(o, fixedName)}: ${fix(st.other.min)}, ${st.other.reach}/${T}`
        : `${settingPhrase(o, fixedName)}: no step from ${st.d_from} to ${st.d_to}`;
      return `<p class="pc-step">${esc(what)}: <b>${st.reach}</b> of top ${T} <span class="pc-alt">(${esc(alt)})</span></p>`;
    }).join('');
    return `<div class="pc-view">${who}${bar}${steps}${refLine(ctx, vw, varied)}</div>`;
  }
  function refLine(ctx, vw, varied) {
    const one = (label, ivName, d) => {
      const ivs = refIvs(ctx, varied, ivName);
      return `${label}${ivs ? ` (${ivs})` : ''}: ${d === null ? 'not in the export' : d}`;
    };
    return `<p class="pc-ref">${esc(one('SP rank 1', 'sp_rank_1', vw.sp_rank_1))} . ` +
      `${esc(one('PvPoke default', 'pvpoke_default', vw.pvpoke_default))}</p>`;
  }
  /** A move's damage-entry status (form change), from its first view. */
  const moveStatus = (ctx, mc) => ctx.model.damage.entries[mc.views[0].entry].form_change_status;

  function renderMoveCard(ctx, mc, side) {
    const e = ctx.model.damage.entries[mc.views[0].entry];
    const meta = mc.kind === 'fast' ? `fast . ${plural(e.turns, 'turn')} . ${e.type}` : `charged . ${e.type}`;
    // 'starting_form' numbers hold until a form change (the card's caveat
    // says so); 'not_dealt_at_start' ones are not the damage dealt at all
    const views = mc.views.slice().sort((p, q) => (p.view === 'break' ? 0 : 1) - (q.view === 'break' ? 0 : 1));
    const body = e.form_change_status === 'not_dealt_at_start'
      ? '<p class="pc-fc">Not shown: with a form change in this pairing, the stored stats do not give this damage at the start of a battle.</p>'
      : views.map(vw => renderDamageView(ctx, vw, side)).join('');
    return `<div class="pc-mv"><div class="pc-mvn"><b>${esc(moveName(mc.move, ctx.cfg.moveNames))}</b><span>${esc(meta)}</span></div>${body}</div>`;
  }
  /** The top-200 damage range of a charged move, one per view (break first),
   *  each naming whose IVs vary: the views are different populations. */
  function rangeText(ctx, mc) {
    if (moveStatus(ctx, mc) === 'not_dealt_at_start') return 'not shown';
    const views = mc.views.slice().sort((p, q) => (p.view === 'break' ? 0 : 1) - (q.view === 'break' ? 0 : 1));
    return views.map(vw => {
      const e = ctx.model.damage.entries[vw.entry], ds = vw.segments.filter(sg => sg.n_top > 0).map(sg => sg.d);
      const lo = Math.min.apply(null, ds), hi = Math.max.apply(null, ds);
      const who = monAt(ctx, vw.view === 'break' ? e.attacker : e.defender).name;
      return (lo === hi ? `${lo}` : `${lo}-${hi}`) + ` per hit (${who}'s IVs vary)`;
    }).join(', ');
  }
  function renderDamageColumn(ctx, cards, x, y, side) {
    const head = `<h4><span class="pc-bar" aria-hidden="true"></span>${esc(monAt(ctx, x).name)} hits ${esc(monAt(ctx, y).name)}</h4>`;
    if (!cards.length) return `<div class="pc-dcol pc-${side}">${head}<p class="pc-none">No damage data for this direction.</p></div>`;
    const fast = cards.filter(c => c.kind === 'fast'), ch = cards.filter(c => c.kind !== 'fast');
    let h = fast.map(c => renderMoveCard(ctx, c, side)).join('');
    if (ch.length) {
      h += `<details class="pc-chg"><summary>${esc(ch.map(c => `${moveName(c.move, ctx.cfg.moveNames)} ${rangeText(ctx, c)}`).join(' . '))} (tap)</summary>` +
        ch.map(c => renderMoveCard(ctx, c, side)).join('') + '</details>';
    }
    return `<div class="pc-dcol pc-${side}">${head}${h}</div>`;
  }

  /** (ctx, a, b) -> damage per hit, both directions (SPEC 2.9). */
  function renderDamage(ctx, a, b) {
    let h = '<section class="pc-blk" aria-labelledby="pc-dmg-h"><h3 id="pc-dmg-h">Damage per hit ' + gq('step', 'damage step') + '</h3>' +
      '<p class="pc-lede">Per-hit damage from stats at the start of battle (no buffs or debuffs); not a simulated battle.</p>';
    if (!ctx.model.damage) {
      return h + `<p class="pc-none">${esc(ctx.model.damageError ? `Damage steps unavailable: ${ctx.model.damageError}` : 'Damage steps unavailable.')}</p></section>`;
    }
    const pd = MR.pairDamage(ctx.model, a, b, viewSetting(ctx));
    h += '<div class="pc-dcols">' + renderDamageColumn(ctx, pd.ab, a, b, 'a') +
      (a === b ? '' : renderDamageColumn(ctx, pd.ba, b, a, 'b')) + '</div>';
    return h + '</section>';
  }

  // ---- 2.10: shield scenarios ----------------------------------------------
  const BASE_WORD = { A: n => `${n.a} wins`, B: n => `${n.b} wins`, tie: () => 'tie', seat: () => 'depends on seat' };
  const BASE_SHORT = { A: 'A', B: 'B', tie: '=', seat: '~' };

  /** SP rank 1's result in a robust row, [pvpoke, rank1] -> 'loss' when both lose. */
  function rowLoses(cell, rec) {
    return rec.modes.every(m => outcomeWord(cell.modes[m].ref_scores.sp_rank_1) === 'loss');
  }

  function renderRuleCard(ctx, f, o, row, s) {
    const { cell, rec, baits } = row, si = SI[s], os = otherSetting(s), F = monAt(ctx, f).name, O = monAt(ctx, o).name;
    const loses = rowLoses(cell, rec);
    const md = cell.modes[rec.modes[si]];
    const ref = (label, k, ivName) => {
      const v = md.ref_scores[k], ivs = refIvs(ctx, f, ivName);
      return `${label}${ivs ? ` (${ivs})` : ''}: ${v === null || v === undefined ? 'not in the export' : `${v} (${outcomeWord(v)})`}`;
    };
    const bait = baits === null ? 'with or without baiting' : baits ? `${F} baits` : `${F} does not bait`;
    const cmpT = rec.stat === 'atk' && rec.cmp && rec.cmp !== 'none'
      ? `<span class="pc-tg pc-cmp">${rec.cmp === 'both' ? 'CAP' : 'CAP, one setting'}</span>` : '';
    const top = MR.topOnWinSide(coreAt(ctx, f), rec, si);
    return `<div class="pc-rule${loses ? ' pc-r1loss' : ''}">` +
      `<p class="pc-rt">${esc(`${F} wins at ${STAT_NAME[rec.stat]} ${OP[rec.direction]} ${fix(rec.thresholds[si])} ${settingPhrase(s, O)}`)} ` +
      `<span class="pc-alt">(${esc(`${fix(rec.thresholds[SI[os]])} ${settingPhrase(os, O)}`)})</span></p>` +
      `<p class="pc-rs">${esc(`Sorts ${rec.correct[si]} of ${rec.n} spreads correctly (${pct(rec.correct[si], rec.n)}; best single-stat split)`)}</p>` +
      `<p class="pc-rs">${esc(`Top ${ctx.model.cmp.top_n} on the winning side: ${top} of ${ctx.model.cmp.top_n}`)}</p>` +
      `<p class="pc-rs">${esc(ref('SP rank 1', 'sp_rank_1', 'sp_rank_1'))} . ${esc(ref('PvPoke default', 'pvpoke_default', 'pvpoke_default'))}</p>` +
      `<div class="pc-tags">${cmpT}<span class="pc-tg">${esc(bait)}</span>` +
      (loses ? `<span class="pc-tg pc-loss"><b aria-hidden="true">!</b> SP rank 1 ${esc(F)} loses</span>` : '') + '</div></div>';
  }

  /** (ctx, a, b, cell: 'xvy' | null) -> the 3 x 3 shield grid + rule cards (SPEC 2.10). */
  function renderShieldGrid(ctx, a, b, cell) {
    const nA = monAt(ctx, a).name, nB = monAt(ctx, b).name, s = viewSetting(ctx);
    let h = '<section class="pc-blk" aria-labelledby="pc-sh-h"><h3 id="pc-sh-h">Shield scenarios ' +
      `<span class="pc-pill">Fresh 1v1</span> ${gq('fresh', 'fresh 1v1')}</h3>` +
      '<p class="pc-lede">Simulated from full HP and zero energy with these shields. After switches, chip damage or banked ' +
      'energy the game on screen is a different state.</p>';
    if (!ctx.model.report) return h + '<p class="pc-none" aria-busy="true">Waiting for the simulations...</p></section>';
    const cells = MR.pairCells(ctx.model, a, b, s);
    const byScen = new Map(cells.map(c => [c.scen, c]));
    const bOpp = (coreAt(ctx, a).header.opponents || []).find(o => o.name === nB && o.variant === null);
    const bMs = bOpp && bOpp.moveset ? MRV.oppMovesetLabel(bOpp.moveset, ctx.cfg.moveNames) : null;
    const seat = cells.some(c => c.seat_checked)
      ? `"depends on seat" when ${nB}'s own simulations (the same matchup) disagree`
      : `${nB}'s own simulations are a different matchup here and are not compared`;
    h += `<p class="pc-lede">${esc(`Rows: ${nA}'s shields. Columns: ${nB}'s shields. Each cell: PvPoke-default ${nA} ` +
      `(${diveMoveset(ctx, a)}) ${settingPhrase(s, nB)}${bMs ? ` (${bMs})` : ''}; ${seat}.`)} Outlined: one stat decides ` +
      `it; the chip says whose IVs. "!": that side's SP rank 1 loses where other spreads win. ${gq('decided', 'IV-decided')}</p>`;
    const names = { a: nA, b: nB };
    let g = `<table class="pc-sgrid"><thead><tr><th scope="col"><span class="sr-only">${esc(nA)}'s shields by ${esc(nB)}'s shields</span></th>` +
      [0, 1, 2].map(j => `<th scope="col">${esc(nB)} ${j}</th>`).join('') + '</tr></thead><tbody>';
    for (let i = 0; i < 3; i++) {
      g += `<tr><th scope="row">${esc(nA)} ${i}</th>`;
      for (let j = 0; j < 3; j++) {
        const scen = `${i}v${j}`, c = byScen.get(scen);
        // a cell A's file did not simulate is never drawn as a loss
        const aLoss = c.simulated && c.a_class === 'loss', bLoss = c.simulated && c.b_class === 'loss';
        const dec = c.a_rows.length || c.b_rows.length;
        const cls = ['pc-scell', c.simulated ? '' : 'pc-nosim', dec ? 'pc-dec' : '', aLoss || bLoss ? 'pc-r1l' : '', cell === scen ? 'pc-sel' : '']
          .filter(x => x).join(' ');
        let word, short, spr = '';
        if (!c.simulated) { word = 'not simulated'; short = 'n/s'; }
        else if (c.baseline === null) { word = 'no score'; short = '-'; }
        else {
          word = BASE_WORD[c.baseline](names); short = BASE_SHORT[c.baseline];
          if (c.baseline === 'A' || c.baseline === 'B') spr = MRV.spriteHtml(monAt(ctx, c.baseline === 'A' ? a : b), 30);
        }
        const chips = (c.a_rows.length ? `<i class="pc-ca">${aLoss ? '<b>!</b> ' : ''}A's IVs</i>` : '') +
          (c.b_rows.length ? `<i class="pc-cb">${bLoss ? '<b>!</b> ' : ''}B's IVs</i>` : '');
        const label = `${nA} ${plural(i, 'shield')}, ${nB} ${plural(j, 'shield')}: ${word}` +
          (c.a_rows.length ? `; ${nA}'s IVs decide it` : '') + (c.b_rows.length ? `; ${nB}'s IVs decide it` : '') +
          (aLoss ? `; SP rank 1 ${nA} loses` : '') + (bLoss ? `; SP rank 1 ${nB} loses` : '');
        g += `<td><button type="button" class="${cls}" data-pair="${a},${b}" data-cell="${scen}" aria-pressed="${cell === scen}" ` +
          `aria-label="${esc(label)}"><span class="pc-sfull">${spr}<span class="pc-w">${esc(word)}</span></span>` +
          `<span class="pc-sshort" aria-hidden="true">${esc(short)}</span><span class="pc-ivs">${chips}</span></button></td>`;
      }
      g += '</tr>';
    }
    g += '</tbody></table>';
    let det;
    if (!cell) {
      det = '<p class="pc-none">Tap a cell for its rules.</p>';
    } else {
      const c = byScen.get(cell), [i, j] = scenParts(cell);
      det = `<h4>${esc(`${nA} ${plural(i, 'shield')} . ${nB} ${plural(j, 'shield')}`)} ${gq('threshold', 'threshold')}</h4>`;
      if (!c.simulated) det += `<p class="pc-none">Not simulated: ${esc(nB)} is not in ${esc(nA)}'s opponent pool.</p>`;
      else if (!c.a_rows.length && !c.b_rows.length) det += '<p class="pc-none">No single-stat rule for either side in this scenario.</p>';
      det += c.a_rows.map(r => renderRuleCard(ctx, a, b, r, s)).join('') + c.b_rows.map(r => renderRuleCard(ctx, b, a, r, s)).join('');
    }
    return h + `<div class="pc-shwrap">${g}<div class="pc-sdetail">${det}</div></div></section>`;
  }

  // ---- 7: this pair's threshold rows ---------------------------------------
  function renderPairRules(ctx, a, b) {
    const h = `<section class="pc-blk" aria-labelledby="pc-rules-h"><h3 id="pc-rules-h">IV rules for this pair ${gq('threshold', 'threshold')}</h3>`;
    if (!ctx.summary) return h + '<p class="pc-none" aria-busy="true">Waiting for the simulations...</p></section>';
    const s = viewSetting(ctx), si = SI[s], os = otherSetting(s), mA = monAt(ctx, a), mB = monAt(ctx, b);
    const rows = ctx.summary.findings.filter(f => (f.focal_index === mA.fi && f.opponent === mB.name) ||
      (a !== b && f.focal_index === mB.fi && f.opponent === mA.name));
    if (!rows.length) return h + '<p class="pc-none">No robust single-stat rule for either side.</p></section>';
    const R1 = { win: 'wins', loss: 'loses', tie: 'ties' };
    const kinds = [{ title: 'Attack thresholds', stats: ['atk'] }, { title: 'Defense / HP thresholds', stats: ['def', 'hp'] }];
    const body = kinds.map(k => {
      const list = rows.filter(f => k.stats.indexOf(f.stat) >= 0);
      if (!list.length) return '';
      const tr = list.map(f => {
        const isA = f.focal_index === mA.fi, F = isA ? mA.name : mB.name, O = isA ? mB.name : mA.name;
        const scen = isA ? f.scenarios[0] : mirrorScen(f.scenarios[0]);
        const r1 = f.rank1 === 'depends' ? `${R1[f.rank1_outcomes[0]]} ${settingPhrase('pvpoke', O)}, ${R1[f.rank1_outcomes[1]]} ${settingPhrase('rank1', O)}`
          : f.rank1 === 'na' ? 'not in the export' : R1[f.rank1];
        // a real button (keyboard and screen readers) opens the row's scenario, as the detail tables do
        return `<tr class="${f.highlight ? 'r1loss' : ''}">` +
          `<td><button type="button" class="rowlink" data-pair="${a},${b}" data-cell="${scen}">${esc(F)} (${isA ? 'A' : 'B'})</button></td>` +
          `<td>${esc(`${STAT_NAME[f.stat]} ${OP[f.direction]} ${fix(f.thresholds[si])}`)} <span class="pc-alt">(${esc(`${fix(f.thresholds[SI[os]])} ${settingPhrase(os, O)}`)})</span></td>` +
          `<td>${esc(`${O}: ${f.scenarios.join(' ')}`)}</td><td class="num">${esc(MRV.pctRange(f.win_lo, f.win_hi))}</td>` +
          `<td>${f.highlight ? '<b aria-hidden="true">!</b> ' : ''}${esc(r1)}</td><td>${MRV.cmpTag(f.cmp)}</td></tr>`;
      }).join('');
      return `<h4>${esc(k.title)} (${list.length})</h4><div class="scroll pc-tscroll"><table class="t finds pc-thr">` +
        `<thead><tr><th>Pokemon</th><th>Threshold (${esc(settingAdj(s))} opponent first)</th><th>Wins vs (shields, row Pokemon first)</th>` +
        `<th>Spreads that win ${gq('winshare', 'spreads that win')}</th><th>SP rank 1</th><th></th></tr></thead><tbody>` + tr +
        '</tbody></table></div>';
    }).join('');
    return h + body + '</section>';
  }

  // ---- 8: footer and the card ----------------------------------------------
  function renderFooter(ctx, a, b) {
    const st = ctx.model.report ? ctx.model.report.stamps : null;
    const msLabel = i => {
      const ms = coreAt(ctx, i).header.moveset;
      return ms.index === 0 ? 'primary' : `m${ms.index}`;
    };
    const la = msLabel(a), lb = msLabel(b);
    const ms = la === lb ? `Each Pokemon uses its dive's ${la} moveset` :
      `${monAt(ctx, a).name} uses its dive's ${la} moveset and ${monAt(ctx, b).name} its dive's ${lb} moveset`;
    return `<p class="pc-foot">Simulated with gopvpsim${st ? ` (engine ${esc(st.engine_hash)}, gamemaster ${esc(st.gamemaster_hash)})` : ''}. ` +
      `${esc(leagueName(ctx.model.league))} League, level cap 50, no best buddy. ${esc(ms)}; as an opponent it uses PvPoke's ` +
      'default moveset. No 3v3, switching or energy carry-over is simulated. Shares count IV spreads, not what players run.</p>';
  }

  /** (ctx) -> the pair card for ctx.view.pair (SPEC 2.7); '' without two Pokemon. */
  function renderPairCard(ctx) {
    const pr = ctx.view.pair;
    if (!pr || pr[0] === null || pr[1] === null || pr[0] === undefined || pr[1] === undefined) return '';
    const a = pr[0], b = pr[1], s = viewSetting(ctx), hist = ctx.view.hist === 'top' ? 'top' : 'all';
    const title = `${monAt(ctx, a).name} vs ${monAt(ctx, b).name}`;
    return `<section id="pair" class="pc" aria-live="polite" aria-labelledby="pair-h"><h2 id="pair-h" class="sr-only">${esc(title)}</h2>` +
      renderHeader(ctx, a, b) + renderCaveat(ctx, a, b) + renderQuote(ctx, a, b, s) + renderCmpBlock(ctx, a, b, hist) +
      renderDamage(ctx, a, b) + renderShieldGrid(ctx, a, b, ctx.view.cell || null) + renderPairRules(ctx, a, b) +
      renderFooter(ctx, a, b) + '</section>';
  }

  MRV.renderPairCard = renderPairCard;
  MRV.renderCmpChart = renderCmpChart;
  MRV.renderDamage = renderDamage;
  MRV.renderShieldGrid = renderShieldGrid;
  MRV.cmpBinReadout = cmpBinReadout;

  if (typeof module !== 'undefined' && module.exports) module.exports = MRV;
})(typeof module !== 'undefined' ? require('./meta_report_engine.js') : window.MetaReport,
  typeof module !== 'undefined' ? require('./meta_report_common.js') : window.MetaReportView);
