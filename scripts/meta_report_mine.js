/* meta_report_mine.js -- "My Pokemon" mode (SPEC.md section 2.11): hero,
 * IV entry, copy cards, compare, stat rulers, per-opponent table. Pure
 * string renderers and parsers added to MRV; nothing here touches
 * `document`.
 *
 * Every number comes from MR.copyLines (one result per copy: the reader's
 * copies A, B, ... then the SP rank 1 and PvPoke-default baselines; cards
 * and hero print its `counts` / `totals` as they are) or from the CORE file
 * and the report with the same definitions (the per-opponent table).
 * MR.copyLines is read at call time, never at load.
 *
 * ctx (SPEC 5.1) plus one optional field the app fills, ctx.mine:
 *   {error: [bad tokens] | null, saved: k, scores: null | 'loading' | {error},
 *    sel: line index | null, zoom: 'top' | 'all', width: ruler px}
 */
(function (MR, MRV) {
  'use strict';
  const { esc, settingPhrase, settingAdj, spriteHtml, moveName, scoreHtml } = MRV;
  const { displayFixed } = MR;

  const MAX_COPIES = 6;
  const IV_ERROR = 'Enter three IVs from 0 to 15, like 2/14/7.';
  const STAT_NAME = { raw_atk: 'pre-shadow Attack', atk: 'effective Attack', def: 'Defense', hp: 'HP' };
  const KIND_LABEL = { cmp: 'CAP', break: 'Breakpoint', bulk: 'Bulkpoint', threshold: 'Fresh 1v1 rule' };
  const BASELINE = { r1: 'SP rank 1', pd: 'PvPoke default' };

  // ---- parsing and set logic (pure) ------------------------------------

  /** 'a/d/h' triples separated by commas; inside a triple '/', ' ', '-'
   *  or '.' (SPEC 2.11). -> {ivs: [[a, d, h]], errors: [token]}. */
  function parseIvList(text) {
    const ivs = [], errors = [];
    for (const raw of String(text).split(',')) {
      const tok = raw.trim();
      if (!tok) continue;
      const parts = tok.split(/[\s/.-]+/);
      const ok = parts.length === 3 && parts.every(p => /^\d{1,2}$/.test(p) && Number(p) <= 15);
      if (ok) ivs.push(parts.map(Number));
      else errors.push(tok);
    }
    return { ivs, errors };
  }

  /** A line's identity across copies (everything but the copy's result). */
  function lineKey(l) {
    return JSON.stringify([l.kind, l.opponent, l.move, l.stat_column, l.direction, l.value, l.from, l.to, l.scenario]);
  }

  /** Lines one copy clears and the other does not (a CAP tie is not a
   *  clear), each in its own list order. */
  function compareCopies(linesA, linesB) {
    const clearsIn = list => new Set(list.filter(l => l.clears === true).map(lineKey));
    const a = clearsIn(linesA), b = clearsIn(linesB);
    return { a_only: linesA.filter(l => l.clears === true && !b.has(lineKey(l))),
      b_only: linesB.filter(l => l.clears === true && !a.has(lineKey(l))) };
  }

  // ---- context helpers -------------------------------------------------

  function mineState(ctx) { return ctx.mine || {}; }
  function ivText(ivs) { return ivs.join('/'); }
  function oppsPhrase(s) { return s === 'pvpoke' ? 'vs PvPoke-default-IV opponents' : 'vs SP-rank-1-IV opponents'; }
  function subject(ctx) {
    const mon = ctx.index.mons[ctx.view.mon];
    return { mon, file: ctx.model.files[mon.fi], core: ctx.model.files[mon.fi].core };
  }
  function oppMon(ctx, l) { return typeof l.opponent === 'number' ? ctx.index.mons[l.opponent] : null; }
  function oppName(ctx, l) { const m = oppMon(ctx, l); return m ? m.name : l.opponent_name; }
  function isStep(l) { return l.kind === 'break' || l.kind === 'bulk'; }
  function isFastStep(l) { return isStep(l) && l.move_kind === 'fast'; }

  /** The cards in order: the reader's copies A, B, ... then SP rank 1 and
   *  PvPoke default (PD only when its IVs differ from SP rank 1's). */
  function copyEntries(ctx) {
    const { core } = subject(ctx);
    const refs = core.header.references;
    const out = (ctx.view.ivs || []).map((ivs, k) => ({ key: String.fromCharCode(65 + k), kind: 'copy', ivs }));
    const r1 = refs.find(r => r.name === 'sp_rank_1'), pd = refs.find(r => r.name === 'pvpoke_default');
    if (r1 && r1.ivs) out.push({ key: 'R1', kind: 'r1', ivs: r1.ivs });
    if (pd && pd.ivs && !(r1 && r1.ivs && ivText(r1.ivs) === ivText(pd.ivs))) out.push({ key: 'PD', kind: 'pd', ivs: pd.ivs });
    return out;
  }
  /** The compare copy: view.cmp when it names another card, else SP rank 1
   *  (or PvPoke default when the active card is SP rank 1). */
  function compareIndex(ctx, entries) {
    const want = entries.findIndex((e, k) => k > 0 && e.key === ctx.view.cmp);
    if (want > 0) return want;
    const k = entries.findIndex((e, j) => j > 0 && e.kind === (entries[0].kind === 'r1' ? 'pd' : 'r1'));
    return k > 0 ? k : -1;
  }

  /** One copy's numbers against one opponent j, with copyLines' own
   *  definitions: its CAP line, its fast-move steps inside the top 200, and
   *  the IV-decided cells (cellClass !== 'none') of the report won in the
   *  setting's baiting mode (exact outcome) / lost by SP rank 1. */
  function perOpponent(ctx, res, j) {
    const { core } = subject(ctx), h = core.header, name = ctx.index.mons[j].name;
    const foc = ctx.model.report.focals[ctx.index.mons[ctx.view.mon].fi];
    const steps = res.lines.filter(l => l.opponent === j && isFastStep(l) && l.in_top);
    const mn = MR.modeName(ctx.view.setting, true, ctx.model.play);
    const mode = h.modes.find(m => m.name === mn).index, oi = h.opponent_names.indexOf(name);
    const cells = foc.cells.filter(c => c.opponent === name && MR.cellClass(c) !== 'none');
    const sc = c => h.scenarios.findIndex(x => x.label === c.scenario);
    return { cmp: res.lines.find(l => l.kind === 'cmp' && l.opponent === j) || null,
      steps_reached: steps.filter(l => l.clears === true).length, steps_n: steps.length,
      decided_won: cells.filter(c => MR.outcomeAt(core, mode, oi, sc(c), res.row) === 2).length,
      decided_n: cells.length, r1_loses: cells.filter(c => MR.cellClass(c) === 'loss').length };
  }

  function lineText(ctx, l) {
    const v = esc(displayFixed(l.value)), o = esc(oppName(ctx, l)), names = ctx.cfg && ctx.cfg.moveNames;
    const mv = l.move ? esc(moveName(l.move, names)) : '';
    const op = l.direction === 1 ? '&gt;=' : '&lt;=';
    if (l.kind === 'cmp') return `wins CAP vs ${o} (pre-shadow Attack &gt; ${v})`;
    if (l.kind === 'bulk') return `takes ${l.to} instead of ${l.from} per ${mv} from ${o} (Defense &gt;= ${v})`;
    if (l.kind === 'break') return `does ${l.to} instead of ${l.from} per ${mv} to ${o} (effective Attack &gt;= ${v})`;
    return `wins vs ${o} ${esc(l.scenario)} at ${STAT_NAME[l.stat_column]} ${op} ${v}` +
      (l.cmp_tag === 'both' || l.cmp_tag === 'one' ? ' (CAP)' : '');
  }
  function glossBtn(key, term) {
    return ` <button type="button" class="gloss" data-action="gloss" data-gloss="${esc(key)}" aria-label="What is ${esc(term)}?">?</button>`;
  }

  // ---- hero, IV entry, chooser ----------------------------------------

  function renderChooser(ctx) {
    const tiles = ctx.index.mons.map(m =>
      `<button type="button" class="mine-tile" data-mon="${m.i}" aria-label="${esc(m.name)}: open My Pokemon">` +
      `${spriteHtml(m, 56)}<span class="mine-tile-nm">${esc(m.short)}</span></button>`).join('');
    return `<section class="mine mine-chooser" aria-labelledby="mine-h"><h2 id="mine-h">Your Pokemon</h2>` +
      `<div class="mine-tiles">${tiles}</div></section>`;
  }

  function movesetText(ctx, file) {
    const names = ctx.cfg && ctx.cfg.moveNames, label = String(file.core.header.moveset.label);
    const cut = label.indexOf('/');
    const fast = moveName(label.slice(0, cut), names);
    const charged = label.slice(cut + 1).split(',').map(x => x.trim()).filter(x => x).map(x => moveName(x, names)).join(', ');
    const k = file.entry && file.entry.moveset;
    return `${fast} | ${charged} (${k ? `moveset m${k}` : 'primary moveset'})`;
  }

  function renderHero(ctx, base) {
    const { mon, file } = subject(ctx), s = ctx.view.setting, T = base ? base.totals : null;
    const n = T ? { steps_n: T.fast.in_top, cmp_top: T.cmp.in_top, cmp_n: T.cmp.lines, decided_n: T.decided,
      r1_loses: T.r1_loses } : null;
    const num = x => (n ? String(x) : '...');
    const noDmg = !ctx.model.damage;      // damage steps unavailable: no step line exists to count
    const cav = mon.form_change ? `<p class="mine-cav">${esc(MRV.formCaveat(mon, ctx.cfg))}</p>` : '';
    return `<section class="mine-hero" aria-labelledby="mine-h">${spriteHtml(mon, 96)}` +
      `<div class="mine-id"><h2 id="mine-h">${esc(mon.name)}</h2>` +
      `<p class="mine-sub">${esc((mon.types || []).join(' / '))}</p><p class="mine-sub">${esc(movesetText(ctx, file))}</p></div>` +
      '<div class="mine-blocks">' +
      `<div class="mine-b"><span class="v num">${noDmg ? 'n/a' : num(n && n.steps_n)}</span><span class="l">fast-move lines inside the top 200${glossBtn('damage-step', 'a damage step')}` +
      `${noDmg ? ' (damage steps unavailable)' : ''}</span></div>` +
      `<div class="mine-b"><span class="v num">${num(n && n.cmp_top)}<small> of ${num(n && n.cmp_n)}</small></span><span class="l">CAP lines inside the top 200${glossBtn('cmp', 'CAP')}</span></div>` +
      `<div class="mine-b"><span class="v num">${num(n && n.decided_n)}</span><span class="l">IV-decided fresh-1v1 scenario${n && n.decided_n === 1 ? '' : 's'}${glossBtn('fresh', 'a fresh 1v1')}</span>` +
      `<span class="l2${n && n.r1_loses ? ' r1l' : ''}">${n && n.r1_loses ? '! ' : ''}SP rank 1 loses ${num(n && n.r1_loses)}</span></div>` +
      `</div><p class="mine-set small">${esc(oppsPhrase(s))}</p>${cav}</section>`;
  }

  function renderIvEntry(ctx) {
    const st = mineState(ctx), have = (ctx.view.ivs || []).length;
    const full = have >= MAX_COPIES;
    const err = st.error && st.error.length ? `${IV_ERROR} Not read: ${esc(st.error.join(', '))}` : '';
    const restore = st.saved > 0 && !have
      ? ` <button type="button" class="mine-btn" data-action="restore-ivs">Restore saved copies (${st.saved})</button>` : '';
    return '<div class="mine-iv"><label for="mine-iv-in"><b>My copies</b> (Atk/Def/HP)</label> ' +
      '<input id="mine-iv-in" type="text" inputmode="decimal" autocomplete="off" placeholder="2/14/7" aria-label="IVs, Attack / Defense / HP"' +
      `${full ? ' disabled' : ''}> <button type="button" class="mine-btn" data-action="add-ivs"${full ? ' disabled' : ''}>Add</button>${restore}` +
      (full ? ` <span class="small muted">${MAX_COPIES} copies: remove one to add another.</span>` : '') +
      `<p class="mine-err" role="status" aria-live="polite">${err}</p></div>`;
  }

  // ---- copy cards -------------------------------------------------------

  function exactBlock(ctx, e, res) {
    const st = mineState(ctx), { mon, core } = subject(ctx), model = ctx.model;
    const si = ctx.view.setting === 'pvpoke' ? 0 : 1;
    const retained = model.scores && model.scores[mon.fi];
    if (retained) {
      const chk = MR.checkSpread(model.report.focals[mon.fi], core, retained, e.ivs);
      const seen = new Set(), items = [];
      for (const r of chk.rows) {
        const k = [r.cell.opponent, r.cell.scenario, r.rec.modes[si]].join('|');
        if (seen.has(k)) continue;
        seen.add(k);
        const sc = r.scores[si];
        const word = sc > MR.WIN_SCORE ? 'win' : sc === MR.WIN_SCORE ? 'tie' : 'loss';
        const nb = r.rec.modes[si].split(':').indexOf('nobait') >= 0 ? ', no baiting' : '';
        items.push(`<li>${esc(r.cell.opponent)} ${esc(r.cell.scenario)}${nb}: ${scoreHtml(sc)} (${word}) . SP rank 1: ${scoreHtml(r.rank1[si])}</li>`);
      }
      return `<details class="mine-exact"><summary>Exact scores (${items.length})</summary>` +
        `<p class="small muted">${esc(oppsPhrase(ctx.view.setting))}</p>` +
        (items.length ? `<ul>${items.join('')}</ul>` : '<p class="small muted">No IV-decided scenarios.</p>') + '</details>';
    }
    if (st.scores === 'loading') return '<p class="small muted" role="status">Loading exact scores...</p>';
    if (st.scores && st.scores.error) return `<p class="small err" role="status">Exact scores unavailable: ${esc(st.scores.error)}</p>`;
    return res.row >= 0 ? `<button type="button" class="mine-btn" data-action="exact-scores" data-copy="${e.key}">Show exact scores</button>` : '';
  }

  /** (ctx, lines: one copyLines result per card, in copyEntries order). */
  function renderCopyCards(ctx, results) {
    const entries = copyEntries(ctx), s = ctx.view.setting;
    const { mon, core } = subject(ctx), N = core.spreads.sp_rank.length;
    const ci = compareIndex(ctx, entries);
    const cards = entries.map((e, k) => {
      const res = results[k];
      const badge = `<b class="mine-badge mb-${e.kind}">${e.key}</b>`;
      const who = `<div class="mine-who">${badge}<span class="mine-ivs num">${esc(ivText(e.ivs))}</span>` +
        (BASELINE[e.kind] ? `<span class="small muted">${BASELINE[e.kind]}</span>` : '') + '</div>';
      const remove = e.kind === 'copy' ? `<button type="button" class="mine-btn" data-action="remove-copy" data-copy="${e.key}" aria-label="Remove copy ${e.key}">Remove</button>` : '';
      if (res.row < 0) {
        return `<article class="mine-card is-missing" data-copy="${e.key}">${who}` +
          `<p>${esc(ivText(e.ivs))}: not in this export (level cap 50 file)</p><div class="mine-acts">${remove}</div></article>`;
      }
      const C = res.counts;
      const n = { cmp_first: C.cmp.first, cmp_tie: C.cmp.tie, cmp_n: C.cmp.of, steps_reached: C.fast.reached,
        steps_n: C.fast.of, decided_won: C.decided.won, decided_n: C.decided.of };
      const st = res.stats;
      const stats = `pre-shadow Attack ${displayFixed(st.raw_atk)} . Defense ${displayFixed(st.def)} . HP ${st.hp}` +
        (mon.shadow ? ` . effective Attack ${displayFixed(st.atk)}` : '');
      const cmpBtn = k > 0 ? `<button type="button" class="mine-btn" data-action="compare" data-copy="${e.key}" aria-pressed="${k === ci}">Compare</button>` : '';
      return `<article class="mine-card${k === 0 ? ' is-active' : ''}${k === ci ? ' is-cmp' : ''}" data-copy="${e.key}">${who}` +
        `<p class="mine-meta num">Level ${res.level} . CP ${res.cp} . SP rank ${res.sp_rank} of ${N}</p>` +
        `<p class="mine-meta num">${esc(stats)}</p><div class="mine-nums">` +
        `<div class="mine-n"><span class="v num">${n.cmp_first}<small> / ${n.cmp_n}</small></span><span class="l">wins CAP</span>` +
        (n.cmp_tie ? `<span class="l">${n.cmp_tie} tie${n.cmp_tie === 1 ? '' : 's'}</span>` : '') + '</div>' +
        (ctx.model.damage ? `<div class="mine-n"><span class="v num">${n.steps_reached}<small> / ${n.steps_n}</small></span><span class="l">fast-move steps reached</span></div>`
          : '<div class="mine-n"><span class="v num">n/a</span><span class="l">fast-move steps (damage steps unavailable)</span></div>') +
        `<div class="mine-n"><span class="v num">${n.decided_won}<small> / ${n.decided_n}</small></span><span class="l">IV-decided scenarios won</span></div>` +
        `</div><p class="mine-set small">${esc(oppsPhrase(s))}, baiting on</p>` +
        `<div class="mine-acts">${cmpBtn}${remove}${exactBlock(ctx, e, res)}</div></article>`;
    }).join('');
    return `<div class="mine-cards" role="list" aria-label="Copies">${cards}</div>`;
  }

  // ---- compare ----------------------------------------------------------

  function renderCompare(ctx, entries, results) {
    const ci = compareIndex(ctx, entries);
    if (ci < 0 || results[0].row < 0 || results[ci].row < 0) return '';
    const A = entries[0], B = entries[ci];
    const d = compareCopies(results[0].lines, results[ci].lines);
    const li = l => `<li><span class="mine-k mk-${l.kind}" aria-hidden="true"></span>${KIND_LABEL[l.kind]}: ${lineText(ctx, l)}</li>`;
    const col = (x, y, list) => {
      const main = list.filter(l => !isStep(l) || isFastStep(l)), charged = list.filter(l => isStep(l) && !isFastStep(l));
      return `<div class="mine-col"><h4>${x.key} ${esc(ivText(x.ivs))} clears, ${y.key} ${esc(ivText(y.ivs))} does not (${list.length})</h4>` +
        (main.length ? `<ul>${main.map(li).join('')}</ul>` : '<p class="small muted">none</p>') +
        (charged.length ? `<details><summary>Charged-move steps (${charged.length})</summary><ul>${charged.map(li).join('')}</ul></details>` : '') +
        '</div>';
    };
    return `<section class="mine-cmp" aria-labelledby="mine-cmp-h"><h3 id="mine-cmp-h">${A.key} vs ${B.key}</h3>` +
      `<p class="small muted">${esc(oppsPhrase(ctx.view.setting))}</p>` +
      `<div class="mine-duel">${col(A, B, d.a_only)}${col(B, A, d.b_only)}</div></section>`;
  }

  // ---- stat rulers -------------------------------------------------------

  function topRows(core, T) {
    const sp = core.spreads.sp_rank, idx = Array.from(sp.keys());
    idx.sort((a, b) => sp[a] - sp[b] || a - b);
    return idx.slice(0, T);
  }
  function rangeOf(arr, rows) {
    let lo = Infinity, hi = -Infinity;
    for (const r of rows) { const x = arr[r]; if (x < lo) lo = x; if (x > hi) hi = x; }
    return [lo, hi];
  }
  function tickStep(span, W) {
    return [0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20].find(t => span / t <= Math.max(4, W / 90)) || 20;
  }
  function headShape(kind) {
    if (kind === 'cmp') return '<rect x="-11" y="-11" width="22" height="22" rx="3" transform="rotate(45)"/>';
    if (kind === 'threshold') return '<rect x="-12" y="-12" width="24" height="24" rx="3"/>';
    return '<circle r="13"/>';
  }
  function stateWord(c) { return c === true ? 'ok' : c === 'tie' ? 'tie' : 'no'; }

  /** One ruler. axis: {col, title, include(line)}. */
  function rulerSvg(ctx, axis, entries, results, zoom, W) {
    const { core } = subject(ctx), arr = core.spreads[axis.col], N = arr.length;
    const act = results[0];
    const all = act.lines.map((l, k) => ({ l, k })).filter(x => axis.include(x.l) && x.l.all_clear > 0 && x.l.all_clear < N);
    const top = topRows(core, ctx.model.cmp ? ctx.model.cmp.top_n : 200);
    const [t0, t1] = rangeOf(arr, top);
    const rows = entries.map((e, k) => results[k]).filter(r => r.row >= 0).map(r => r.row);
    let [lo, hi] = zoom === 'all' ? rangeOf(arr, arr.keys()) : rangeOf(arr, top.concat(rows));
    const pad = Math.max((hi - lo) * 0.06, 0.3);
    lo -= pad; hi += pad;
    const L0 = 16, R0 = 16, X = v => L0 + (v - lo) / (hi - lo) * (W - L0 - R0);
    const inside = all.filter(x => x.l.value >= lo && x.l.value <= hi).sort((a, b) => a.l.value - b.l.value || a.k - b.k);
    const left = all.filter(x => x.l.value < lo).length, right = all.filter(x => x.l.value > hi).length;
    const lanes = [];
    for (const x of inside) {
      x.x = X(x.l.value);
      let ln = 0;
      while (lanes[ln] !== undefined && x.x - lanes[ln] < 28) ln++;
      lanes[ln] = x.x; x.lane = ln;
    }
    const LH = 30, headTop = 34, dens = 34;
    const axisY = headTop + Math.max(1, lanes.length) * LH + 6 + dens;
    const clanes = [];
    const cps = entries.map((e, k) => ({ e, k, v: results[k].row >= 0 ? results[k].stats[axis.col] : null }))
      .filter(c => c.v !== null).sort((a, b) => a.v - b.v || a.k - b.k);
    for (const c of cps) {
      c.x = X(c.v);
      let ln = 0;
      while (clanes[ln] !== undefined && c.x - clanes[ln] < 40) ln++;
      clanes[ln] = c.x; c.lane = ln;
    }
    const badgeTop = axisY + 30;
    const H = badgeTop + Math.max(1, clanes.length) * 30 + 6;
    let g = '';
    // all spreads (density), the top-200 band and rug
    const NB = Math.max(18, Math.min(60, Math.floor(W / 16))), bw = (hi - lo) / NB, cnt = new Array(NB).fill(0);
    for (let r = 0; r < N; r++) { const b = Math.floor((arr[r] - lo) / bw); if (b >= 0 && b < NB) cnt[b]++; }
    const mx = Math.max(1, ...cnt);
    const bx0 = X(Math.max(t0, lo)), bx1 = X(Math.min(t1, hi));
    g += `<rect class="rl-band" x="${bx0.toFixed(1)}" y="${axisY - dens - 4}" width="${Math.max(2, bx1 - bx0).toFixed(1)}" height="${dens + 4}" rx="3"/>`;
    cnt.forEach((c, b) => {
      if (!c) return;
      const h = c / mx * (dens - 10);
      g += `<rect class="rl-dens" x="${(X(lo + b * bw) + 1).toFixed(1)}" y="${(axisY - h).toFixed(1)}" width="${Math.max(1, X(lo + (b + 1) * bw) - X(lo + b * bw) - 2).toFixed(1)}" height="${h.toFixed(1)}"/>`;
    });
    for (const r of top) {
      const v = arr[r];
      if (v >= lo && v <= hi) g += `<line class="rl-rug" x1="${X(v).toFixed(1)}" x2="${X(v).toFixed(1)}" y1="${axisY - 8}" y2="${axisY}"/>`;
    }
    g += `<text class="rl-band-t" x="${(bx0 + 4).toFixed(1)}" y="${axisY - dens + 8}">top 200</text>`;
    // the lines: stem to the axis, head with the opponent's sprite
    for (const x of inside) {
      const l = x.l, y = headTop + x.lane * LH, m = oppMon(ctx, l), sw = stateWord(l.clears);
      const kcls = l.kind === 'cmp' ? 'cmp' : l.kind === 'threshold' ? 'thr' : 'step';
      const label = `${KIND_LABEL[l.kind]}: ${lineText(ctx, l).replace(/&gt;/g, '>').replace(/&lt;/g, '<').replace(/&amp;/g, '&')}`;
      const spr = m && Object.prototype.hasOwnProperty.call(MRV.sprites, m.species)
        ? `<image href="${esc(MRV.sprites[m.species])}" x="-10" y="-10" width="20" height="20"/>`
        : `<text class="rl-fb" y="4">${esc((m ? m.species : oppName(ctx, l)).slice(0, 3))}</text>`;
      g += `<line class="rl-stem st-${sw}" x1="${x.x.toFixed(1)}" x2="${x.x.toFixed(1)}" y1="${y + 13}" y2="${axisY}"/>` +
        `<g class="rl-head rk-${kcls} st-${sw}" transform="translate(${x.x.toFixed(1)},${y})" role="button" tabindex="0"` +
        ` data-action="line" data-line="${x.k}" aria-label="${esc(label)}"><title>${esc(label)}</title>` +
        `<g class="rl-shape">${headShape(l.kind)}</g>${spr}` +
        (m && m.shadow ? '<circle class="rl-shb" cx="9" cy="9" r="5"/><text class="rl-shb-t" x="9" y="12">S</text>' : '') +
        `<rect class="rl-hit" x="-20" y="-20" width="40" height="40"/></g>`;
    }
    // axis, ticks, then the copy badges in their own lane under the labels
    g += `<line class="rl-axis" x1="${L0}" x2="${W - R0}" y1="${axisY}" y2="${axisY}"/>`;
    const step = tickStep(hi - lo, W);
    for (let k = Math.ceil(lo / step); k * step <= hi; k++) {
      const v = k * step;
      g += `<line class="rl-axis" x1="${X(v).toFixed(1)}" x2="${X(v).toFixed(1)}" y1="${axisY}" y2="${axisY + 4}"/>` +
        `<text class="rl-tick" x="${X(v).toFixed(1)}" y="${axisY + 16}">${step < 1 ? v.toFixed(step < 0.25 ? 1 : 2) : v.toFixed(0)}</text>`;
    }
    const more = (k, where) => (W < 560 ? `${k} ${where}` : `${k} more line${k === 1 ? '' : 's'} ${where} the zoom`);
    if (left) g += `<text class="rl-more" x="${L0}" y="12">&lt;- ${more(left, 'below')}</text>`;
    if (right) g += `<text class="rl-more rl-end" x="${W - R0}" y="12">${more(right, 'above')} -&gt;</text>`;
    for (const c of cps) {
      const y = badgeTop + c.lane * 30;
      g += `<g class="rl-copy mb-${c.e.kind}${c.k === 0 ? ' is-active' : ''}"><title>${c.e.key} ${esc(ivText(c.e.ivs))}: ${STAT_NAME[axis.col]} ${displayFixed(c.v)}</title>` +
        `<line x1="${c.x.toFixed(1)}" x2="${c.x.toFixed(1)}" y1="${axisY}" y2="${y - 11}"/>` +
        `<rect x="${(c.x - 17).toFixed(1)}" y="${y - 11}" width="34" height="22" rx="5"/>` +
        `<text x="${c.x.toFixed(1)}" y="${y + 4}">${c.e.key}</text></g>`;
    }
    const cleared = inside.filter(x => x.l.clears === true).length;
    return { svg: `<svg class="rl-svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(axis.title)} ruler">${g}</svg>`,
      n: inside.length, cleared, left, right };
  }

  function readout(ctx, entries, results, k) {
    const l = results[0].lines[k];
    if (!l) return '<span class="muted">Tap a marker for its numbers.</span>';
    const s = ctx.view.setting, mv = l.move ? ' ' + esc(moveName(l.move, ctx.cfg && ctx.cfg.moveNames)) : '';
    const steps = isStep(l) ? ` ${l.from} -&gt; ${l.to}` : '';
    const op = l.kind === 'cmp' ? '&gt;' : l.direction === 1 ? '&gt;=' : '&lt;=';
    const per = entries.map((e, j) => {
      const r = results[j];
      if (r.row < 0) return '';
      const c = r.lines[k] ? r.lines[k].clears : null;
      const delta = Math.abs(r.stats[l.stat_column] - l.value);
      const w = c === true ? `clears by ${displayFixed(delta)}` : c === 'tie' ? 'ties' : `misses by ${displayFixed(delta)}`;
      return `<span class="rl-per"><b class="mine-badge mb-${e.kind}">${e.key}</b> ${w}</span>`;
    }).join(' ');
    return `<b>${KIND_LABEL[l.kind]}: ${esc(oppName(ctx, l))}${mv}${steps}${l.scenario ? ' ' + esc(l.scenario) : ''}</b><br>` +
      `${STAT_NAME[l.stat_column]} ${op} ${esc(displayFixed(l.value))} (${esc(settingPhrase(s, oppName(ctx, l)))})<br>${per}<br>` +
      `<span class="small">${l.top_clear} of top 200 . ${l.all_clear} of ${subject(ctx).core.spreads.sp_rank.length} clear it</span>`;
  }

  /** (ctx, lines: one copyLines result per card, zoom) -> the rulers: a
   *  pre-shadow Attack ruler (CAP + attack rules; for a non-shadow Pokemon
   *  also its breakpoints, effective = pre-shadow), for a shadow Pokemon a
   *  separate effective Attack ruler for the breakpoints, and a Defense
   *  ruler. Damage steps: fast moves only (charged-move steps are listed
   *  under the compare section). */
  function renderRulers(ctx, results, zoom) {
    const entries = copyEntries(ctx), { mon, core } = subject(ctx), st = mineState(ctx);
    if (results[0].row < 0) return '';
    const W = st.width || 960, N = core.spreads.sp_rank.length, step = isFastStep;
    const axes = [{ col: 'raw_atk', title: mon.shadow ? 'Pre-shadow Attack' : 'Attack (pre-shadow = effective for this Pokemon)',
      include: l => l.stat_column === 'raw_atk' || (!mon.shadow && l.stat_column === 'atk' && step(l)) }];
    if (mon.shadow) axes.push({ col: 'atk', title: 'Effective Attack (shadow-boosted)', include: l => l.stat_column === 'atk' && step(l) });
    axes.push({ col: 'def', title: 'Defense', include: l => l.stat_column === 'def' && (step(l) || l.kind === 'threshold') });
    const a0 = entries[0];
    const body = axes.map(ax => {
      const R = rulerSvg(ctx, ax, entries, results, zoom, W);
      return `<div class="rl" data-axis="${ax.col}"><h4 class="rl-h">${esc(ax.title)}</h4>` +
        `<p class="rl-n small muted">${R.cleared} of ${R.n} lines in view cleared by ${a0.key} ${esc(ivText(a0.ivs))}</p>${R.svg}</div>`;
    }).join('');
    const seg = (z, t) => `<button type="button" data-action="zoom" data-zoom="${z}" aria-pressed="${zoom === z}">${t}</button>`;
    return `<section class="mine-rulers" aria-labelledby="mine-rl-h"><h3 id="mine-rl-h">Stat rulers</h3>` +
      `<p class="small muted">${esc(oppsPhrase(ctx.view.setting))}. One marker per line, with the opponent's sprite: ` +
      `diamond = CAP, circle = fast-move damage step, square = fresh 1v1 rule. Solid stem: ${a0.key} clears it; dashed: it does not; dotted: exact tie.</p>` +
      `<div class="mine-seg" role="group" aria-label="Ruler zoom">${seg('top', 'Top 200 + my copies')}${seg('all', `All ${N}`)}</div>` +
      body + `<div class="rl-readout" role="status" aria-live="polite">${readout(ctx, entries, results, st.sel)}</div></section>`;
  }

  // ---- per-opponent table -----------------------------------------------

  function renderTable(ctx, entries, results) {
    const i = ctx.view.mon, s = ctx.view.setting;
    const live = entries.map((e, k) => ({ e, r: results[k] })).filter(x => x.r.row >= 0);
    const word = { true: '1st', tie: 'tie', false: '2nd' };
    const rows = ctx.index.mons.map(o => {
      const j = o.i;
      const per = live.map(x => { const n = perOpponent(ctx, x.r, j); return { e: x.e, n, c: n.cmp }; });
      const cmpLine = per.length && per[0].c;
      const chips = f => per.map(p => `<span class="mine-chip"><b>${p.e.key}</b> ${f(p)}</span>`).join(' ');
      const n0 = per.length ? per[0].n : null;
      const r1 = n0 ? n0.r1_loses : 0;
      return `<tr${r1 ? ' class="r1loss"' : ''}><th scope="row"><button type="button" class="mine-opp" data-pair="${i},${j}" aria-label="Open ${esc(ctx.index.mons[i].name)} vs ${esc(o.name)}">` +
        `${spriteHtml(o, 32)}<span>${esc(o.name)}${j === i ? ' <span class="small muted">(mirror)</span>' : ''}</span></button></th>` +
        `<td>${cmpLine ? chips(p => (p.c ? word[String(p.c.clears)] : '-')) + `<div class="small muted">pre-shadow Attack ${esc(displayFixed(cmpLine.value))}</div>` : '-'}</td>` +
        `<td>${n0 && n0.steps_n ? chips(p => `${p.n.steps_reached}/${p.n.steps_n}`) : '-'}</td>` +
        `<td>${n0 && n0.decided_n ? chips(p => `${p.n.decided_won}/${p.n.decided_n}`) : '-'}</td>` +
        `<td>${r1 ? `<span class="r1l" aria-label="SP rank 1 loses ${r1}">! ${r1}</span>` : ''}</td></tr>`;
    }).join('');
    return `<section class="mine-table" aria-labelledby="mine-tb-h"><h3 id="mine-tb-h">Each meta Pokemon</h3>` +
      `<p class="small muted">${esc(oppsPhrase(s))}. Tap a Pokemon to open the pair.</p>` +
      `<div class="scroll"><table class="t mine-t"><thead><tr><th scope="col">Opponent</th>` +
      `<th scope="col">CAP vs ${esc(settingAdj(s))} opponent</th><th scope="col">Fast-move steps reached</th>` +
      '<th scope="col">IV-decided scenarios won</th><th scope="col">SP rank 1 loses</th></tr></thead>' +
      `<tbody>${rows}</tbody></table></div></section>`;
  }

  // ---- the mode -----------------------------------------------------------

  /** (ctx) -> the whole My Pokemon mode; the chooser without ctx.view.mon. */
  function renderMine(ctx) {
    if (ctx.view.mon === null || ctx.view.mon === undefined) return renderChooser(ctx);
    const entries = copyEntries(ctx), s = ctx.view.setting;
    const results = entries.map(e => MR.copyLines(ctx.model, ctx.view.mon, e.ivs, s));
    const base = results.find(r => r.row >= 0) || null;
    return `<section id="mine" class="mine">${renderHero(ctx, base)}${renderIvEntry(ctx)}` +
      renderCopyCards(ctx, results) + renderCompare(ctx, entries, results) +
      renderRulers(ctx, results, mineState(ctx).zoom === 'all' ? 'all' : 'top') +
      renderTable(ctx, entries, results) + '</section>';
  }

  MRV.renderMine = renderMine;
  MRV.renderCopyCards = renderCopyCards;
  MRV.renderRulers = renderRulers;
  MRV.parseIvList = parseIvList;
  MRV.compareCopies = compareCopies;
  MRV.copyEntries = copyEntries;
  MRV.MAX_COPIES = MAX_COPIES;
  MRV.IV_ERROR = IV_ERROR;

  if (typeof module !== 'undefined' && module.exports) module.exports = MRV;
})(typeof module !== 'undefined' ? require('./meta_report_engine.js') : window.MetaReport,
  typeof module !== 'undefined' ? require('./meta_report_common.js') : window.MetaReportView);
